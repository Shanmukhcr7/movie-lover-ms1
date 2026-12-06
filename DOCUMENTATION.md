# Movie Lover News Microservice (`news-microservice`) — Architecture & Workflow Documentation

## 1. What This Microservice Is

`news-microservice` (repository: `movie-lover-ms1`) is an autonomous Python content-publishing pipeline built for **Movie Lovers (`movielovers.in`)**. It runs **two scheduled automations**:

1. **Automated News Publisher** (Startup + 9:00 AM, 3:00 PM, 9:00 PM IST):
   - Pulls the latest headlines from **14 curated Indian and global RSS news feeds**.
   - Fetches **live Google Trends** from both the **past 4 hours** and **past 24 hours** (across configured regions such as `IN` and `US`), finds the **common hot topics** active in both windows, and pulls trending news links from Google Trends RSS.
   - Filters out articles already published in **Firebase Firestore**, ranks candidates by Google Trends momentum, uses **NVIDIA NIM** (`nvidia/nemotron-3.5-bolt-e4b`) to pick the **top 3 distinct stories**, scrapes and rewrites them into SEO-formatted semantic HTML, classifies them into 12 categories, uploads cover images to **Cloudflare R2**, and publishes to `artifacts/default-app-id/news`.
2. **Automated Movie Database Backfill & Midnight Sync** (Startup + 12:00 AM midnight IST daily):
   - Fetches past and upcoming movies across all major film industries (**Tollywood**, **Bollywood**, **Kollywood**, **Sandalwood**, **Mollywood**, **Hollywood**, plus **Pan India** tagging) from `MOVIE_BACKFILL_FROM` (`2025-01-01` by default) through upcoming releases.
   - Uses **TMDB API** when `TMDB_API_KEY` is configured, and **Wikipedia + IMDb Suggest + NVIDIA NIM AI enrichment** as an automatic zero-key fallback.
   - Inserts missing movies into `artifacts/default-app-id/movies`, syncs missing cast members into `artifacts/default-app-id/celebrities`, uploads posters and actor photos to Cloudflare R2, and updates existing movie records when new metadata (OTT platforms, trailers, box office, poster, cast, description) becomes available.

---

## 2. Full End-to-End Flowchart

```mermaid
flowchart TD
    Start(["Container / Process Start: python -m app.main"]) --> Init["Initialize Firebase Admin, R2 S3 Client, OpenAI NVIDIA Client"]
    Init --> Sched["start_scheduler() - APScheduler (Asia/Kolkata)"]
    Sched -->|"Immediate Startup Run + Cron 9:00, 15:00, 21:00 IST"| RunJob["run_job()"]

    RunJob --> FetchRSS["RSSFetcher.fetch_feeds() — Fetch up to 5 entries from 14 RSS sites"]
    RunJob --> CheckTrends{"ENABLE_GOOGLE_TRENDS?"}

    CheckTrends -->|"Yes"| FetchTrends["GoogleTrendsClient.get_trending_snapshot()"]
    FetchTrends --> Win4h["Fetch Past 4h Trends (ds:0) for TRENDS_GEOS (IN, US)"]
    FetchTrends --> Win24h["Fetch Past 24h Trends (ds:0) for TRENDS_GEOS (IN, US)"]
    FetchTrends --> TrendRSS["Fetch Google Trends RSS (ht:news_item English articles)"]

    Win4h --> Intersect["Compute Common Hot Topics (4h and 24h intersection)"]
    Win24h --> Intersect
    Intersect --> Merge["Merge RSS + Trend RSS Articles (dedupe by URL)"]
    TrendRSS --> Merge
    FetchRSS --> Merge
    CheckTrends -->|"No"| DedupLoop

    Merge --> DedupLoop["DuplicateChecker.is_duplicate() — Query Firestore sourceUrl and title"]
    DedupLoop --> HasNew{"Any new articles?"}
    HasNew -->|"No"| EndEmpty(["Finish Cycle"])
    HasNew -->|"Yes"| ScoreTrends["score_articles_against_trends() — Rank 4h+24h common matches first"]

    ScoreTrends --> SelectTop["AIWriter.select_top_articles() — Top 50 candidates + Trends context"]
    SelectTop -->|"Valid JSON indices (up to 2 attempts)"| Top3["Top 3 Distinct Articles"]
    SelectTop -->|"Both attempts fail"| FallbackTop3["Fallback: First 3 sorted candidates"]
    FallbackTop3 --> Top3

    Top3 --> LoopStart["For each selected article (2s sleep between items)"]
    LoopStart --> Process["process_single_article()"]

    Process --> Parse["ArticleParser.parse() — newspaper3k with BS4 fallback"]
    Parse -->|"text <= 100 chars"| SkipParse(["Skip Article"])
    Parse -->|"Success"| Rewrite["AIWriter.rewrite_article() — seo_title, summary, HTML, keywords"]

    Rewrite -->|"Fails after 2 attempts"| SkipAI(["Skip Article"])
    Rewrite -->|"Success"| Disclaimer["Append HTML Source Attribution Disclaimer"]
    Disclaimer --> Classify["CategoryClassifier.classify() — 1 of 12 categories (fallback World)"]
    Classify --> UploadImg{"original_image exists?"}
    UploadImg -->|"Yes"| R2["R2Uploader.upload_image() — Upload to R2 (fallback original URL)"]
    UploadImg -->|"No"| Slug
    R2 --> Slug["SlugGenerator.generate(seo_title)"]
    Slug --> SaveDB["FirebaseClient.insert_news_document()<br/>Insert into artifacts/default-app-id/news"]
    SaveDB --> NextItem{"More in Top 3?"}
    SkipParse --> NextItem
    SkipAI --> NextItem
    NextItem -->|"Yes"| LoopStart
    NextItem -->|"No"| Done(["Finished News Fetching Cycle"])
```

---

## 3. Component Interaction Workflow (Sequence Diagram)

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler / Main
    participant RSS as RSS & Google Trends
    participant FS as Firebase Firestore
    participant SRC as News Source Webpage
    participant AI as NVIDIA NIM API
    participant R2 as Cloudflare R2

    S->>RSS: Fetch 14 RSS feeds (requests + feedparser)
    S->>RSS: Fetch Google Trends 4h & 24h (IN, US) + Trends RSS
    RSS-->>S: Candidate articles + common 4h/24h hot topics
    S->>FS: Check duplicates (sourceUrl & title)
    FS-->>S: Non-duplicate candidate list
    S->>S: Score & rank candidates against Google Trends
    S->>AI: select_top_articles(top 50 + trends_context)
    AI-->>S: selected_indices (3 distinct stories)

    loop Each of Top 3 Articles
        S->>SRC: Download & extract full text + top_image
        SRC-->>S: Original text, image URL, authors
        S->>AI: rewrite_article(title, text, trending_keywords)
        AI-->>S: JSON (seo_title, summary, HTML content, keywords)
        S->>AI: classify(content)
        AI-->>S: Category (e.g. Politics, Technology, Cricket)
        S->>SRC: Download original image
        S->>R2: Upload image -> public CDN URL
        S->>FS: Insert news document with server timestamps
    end
```

---

## 4. Detailed Step-by-Step Workflow

### Step 1: Scheduling (`app/scheduler.py` & `app/main.py`)
- Entrypoint is `python -m app.main`, which calls `start_scheduler()`.
- Runs `run_job()` **immediately on startup**, then schedules recurring runs via `APScheduler` `CronTrigger` at **09:00, 15:00, and 21:00 IST (`Asia/Kolkata`)**.

### Step 2: RSS Aggregation (`app/rss_fetcher.py`)
- Iterates through all 14 feeds configured in `Config.NEWS_SITES_RSS` (`India Today`, `Times of India`, `NDTV`, `The Hindu`, `Indian Express`, `Hindustan Times`, `BBC`, `CNN`, `Al Jazeera`, `NYTimes`, `TechCrunch`, `The Verge`, `Wired`, `Ars Technica`).
- Fetches XML using `requests.get()` with a desktop browser `User-Agent` and a 15-second timeout, parses with `feedparser.parse(response.content)`, and takes up to `MAX_ARTICLES_PER_SOURCE` (default `5`) entries per feed.

### Step 3: Google Trends 4h + 24h Analysis (`app/google_trends.py`)
- Controlled by `ENABLE_GOOGLE_TRENDS` (`true` by default) across `TRENDS_GEOS` (`IN,US` by default).
- **4-hour & 24-hour snapshots:** Queries `https://trends.google.com/trending?geo={geo}&hours=4` and `hours=24`, parsing the embedded `ds:0` JSON payload (`title`, `volume`, `growth`, `related` queries).
- **Common Hot Topics:** Computes the intersection (`4h ∩ 24h`) of topics trending across both time windows and scores them by combined 4h volume (2x weight), 24h volume, growth %, and multi-region overlap.
- **Google Trends RSS News:** Extracts English `<ht:news_item>` links from `https://trends.google.com/trending/rss?geo={geo}` (skipping regional-script titles and photo-licensing domains) and merges unseen URLs into the candidate pool.
- **Scoring & Ranking:** `score_articles_against_trends()` checks each non-duplicate article title against common `4h+24h` topics, `4h` rising topics, and `24h` high-volume topics, annotating `trend_score`, `trend_matches`, and `trend_windows` and sorting candidates by score descending.

### Step 4: Duplicate Filtering (`app/duplicate_checker.py`)
- Queries Firestore collection `artifacts/default-app-id/news`:
  1. Checks `where('sourceUrl', '==', source_url)`.
  2. Checks `where('title', '==', title)`.
- If Firestore is unreachable or errors occur during lookup, it safely skips the item (`return True`) to avoid publishing duplicates.

### Step 5: AI Story Selection (`app/ai_writer.py` — `select_top_articles`)
- Sends up to the top **50** trend-ranked candidates (with `[TRENDS MATCH ...]` badges) plus the formatted **Common (4h & 24h)**, **Past 4h**, and **Past 24h** Google Trends context to NVIDIA NIM (`Config.MODEL_NAME`, default `nvidia/nemotron-3.5-bolt-e4b`).
- Requests strict JSON (`{"selected_indices": [...]}`) for **3 distinct news events** (no duplicate coverage of the same story).
- Retries once on parse failure; falls back to the first 3 trend-sorted articles if both attempts fail.

### Step 6: Extraction, Rewriting & Classification
For each of the 3 chosen articles (`process_single_article()` in `app/main.py`):
1. **Article Extraction (`app/article_parser.py`):** Uses `newspaper3k` first; if extracted text is `<= 100` chars or throws an error, falls back to `requests.get` + `BeautifulSoup4` (`<p>` extraction + `og:image` meta tag).
2. **AI Rewriting (`app/ai_writer.py` — `rewrite_article`):** Rewrites up to 4,000 characters of source text into strict JSON containing:
   - `seo_title` (<= 60 chars)
   - `summary` (1–2 sentences)
   - `content` (clean semantic HTML: `<h2>`, `<h3>`, `<p>`, `<strong>`, `<ul>`, `<li>`)
   - `keywords` (3–5 SEO keywords, hinted with matched Google Trends topics)
3. **Attribution (`app/main.py`):** Appends an HTML `<hr />` and source disclaimer linking back to the original article URL.
4. **Category Classification (`app/category_classifier.py`):** Classifies content into one of `Config.CATEGORIES`:
   `Politics`, `Technology`, `Sports`, `Finance`, `Entertainment`, `World`, `Science`, `Business`, `Cricket`, `Hollywood`, `Bollywood`, `Tollywood` (defaults to `World` on error/mismatch).

### Step 7: Media Upload, Slug & Publishing
1. **Image Hosting (`app/r2_uploader.py`):** Downloads the extracted `original_image` and streams it via `boto3` S3 API to Cloudflare R2 at `news/YYYY-MM/<category>/<uuid>.<ext>`. Falls back to the original image URL if R2 upload fails or R2 credentials are unset.
2. **Slug Generation (`app/slug_generator.py`):** Converts `seo_title` into a lowercase hyphenated URL slug (with `article-<8-hex>` fallback).
3. **Firestore Insert (`app/firebase_client.py`):** Writes the final document to `artifacts/default-app-id/news` with server timestamps (`createdAt`, `updatedAt`).

---

## 5. Repository File Map

| File | Responsibility |
| :--- | :--- |
| [app/main.py](app/main.py) | Orchestrates `run_job()` and `process_single_article()` |
| [app/scheduler.py](app/scheduler.py) | Runs startup jobs + cron schedules (News: `9,15,21` IST; Movie sync: `00:00` midnight IST) |
| [app/movie_fetcher.py](app/movie_fetcher.py) | Discovers & enriches past/upcoming movies across 6 industries + Pan India (TMDB primary, Wikipedia + IMDb Suggest fallback) |
| [app/movie_sync.py](app/movie_sync.py) | Inserts missing movies, syncs cast into `celebrities`, uploads posters to R2, and updates existing movie metadata |
| [app/config.py](app/config.py) | Loads env vars, RSS sources, Google Trends settings, categories, and retired-model fallback |
| [app/rss_fetcher.py](app/rss_fetcher.py) | Downloads & parses RSS XML with browser `User-Agent` and 15s timeout |
| [app/google_trends.py](app/google_trends.py) | Fetches 4h & 24h Google Trends, computes common hot topics, pulls Trends RSS news, scores articles |
| [app/duplicate_checker.py](app/duplicate_checker.py) | Checks Firestore for existing `sourceUrl` or `title` |
| [app/article_parser.py](app/article_parser.py) | Extracts article body, `top_image`, and authors (`newspaper3k` + `BS4` fallback) |
| [app/ai_writer.py](app/ai_writer.py) | NVIDIA NIM OpenAI-compatible client for top-3 selection and HTML SEO rewriting |
| [app/category_classifier.py](app/category_classifier.py) | Classifies rewritten article into one of 12 categories |
| [app/r2_uploader.py](app/r2_uploader.py) | Downloads article image and uploads it to Cloudflare R2 |
| [app/slug_generator.py](app/slug_generator.py) | Generates URL-safe SEO slugs |
| [app/firebase_client.py](app/firebase_client.py) | Initializes Firebase Admin (file, JSON string, or base64) and writes to Firestore |
| [app/utils.py](app/utils.py) | Configures `news-microservice` stream logger |
| [Dockerfile](Dockerfile) & [docker-compose.yml](docker-compose.yml) | Python 3.11 container setup and service definition (`news-microservice`) |

---

## 6. Movie Automation Flowchart & Schema

```mermaid
flowchart TD
    StartMovie(["Midnight Cron 00:00 IST or Startup Sync"]) --> LoadDB["Load Existing Movies & Celebrities Index from Firestore"]
    LoadDB --> HasTMDB{"TMDB_API_KEY set?"}
    HasTMDB -->|"Yes"| TMDB["TMDB Discover + Movie Details across 6 Industries (MOVIE_BACKFILL_FROM .. +120d)"]
    HasTMDB -->|"No"| Wiki["Wikipedia Film Lists + Infobox + IMDb Suggest + AI Genre Enrichment"]
    TMDB --> LoopMovies["For Each Candidate Movie"]
    Wiki --> LoopMovies
    LoopMovies --> Exists{"Exists in Firestore (tmdbId or title)?"}
    Exists -->|"No (New Movie)"| UploadPoster["Upload Poster to Cloudflare R2 (movies/YYYY-MM/industry/)"]
    UploadPoster --> SyncCast["Match or Create Cast in artifacts/default-app-id/celebrities"]
    SyncCast --> InsertMovie["Insert Complete Movie Document into artifacts/default-app-id/movies"]
    Exists -->|"Yes (Existing Movie)"| CheckMissing{"Missing or Updated Fields (OTT, Box Office, Trailer, Poster, Cast)?"}
    CheckMissing -->|"Yes"| UpdateMovie["Update Missing/Changed Fields in Firestore"]
    CheckMissing -->|"No"| SkipMovie(["Skip Unchanged Movie"])
```

### Movie Document Schema (`artifacts/default-app-id/movies`)

```json
{
  "title": "Peddi",
  "genre": "Action, Drama, Sports",
  "industry": ["Tollywood"],
  "releaseDate": "<Firestore Timestamp>",
  "description": "Synopsis...",
  "posterUrl": "https://<R2_PUBLIC_URL>/movies/2026-12/tollywood/<uuid>.jpg",
  "trailerUrl": "https://www.youtube.com/watch?v=...",
  "languageTrailers": [{ "language": "Telugu", "url": "https://www.youtube.com/watch?v=..." }],
  "boxOffice": "₹330–336.85 crore",
  "ottPlatforms": ["Netflix"],
  "ottLinks": [{ "name": "Netflix", "url": "https://..." }],
  "cast": [{ "id": "<celebId>", "name": "Ram Charan", "role": "Actor", "imageUrl": "https://..." }],
  "scheduledPublish": null,
  "isTopBoxOffice": true,
  "isPopular": true,
  "ottPublished": true,
  "automated": true,
  "tmdbId": "123456",
  "sourceUrl": "https://...",
  "createdAt": "<Firestore SERVER_TIMESTAMP>",
  "updatedAt": "<Firestore SERVER_TIMESTAMP>"
}
```

---

## 7. Firestore News Output Document Schema

Documents are inserted into `artifacts/default-app-id/news`:

```json
{
  "title": "SEO-optimized headline (<= 60 chars)",
  "author": "Extracted author(s) or source name",
  "imageUrl": "https://<R2_PUBLIC_URL>/news/2026-12/politics/<uuid>.jpg",
  "originalImage": "https://source-site.com/image.jpg",
  "videoUrl": null,
  "category": "Politics",
  "summary": "1-2 sentence article summary.",
  "content": "<h2>...</h2><p>...</p><hr /><p><strong>Disclaimer:</strong> ...</p>",
  "type": "news",
  "source": "Al Jazeera",
  "sourceUrl": "https://...",
  "seoSlug": "seo-optimized-headline",
  "keywords": ["keyword1", "keyword2", "keyword3"],
  "trendingTopics": ["matched google trend 1"],
  "automated": true,
  "publishedAutomatically": true,
  "isPromotion": false,
  "isWeeklyMagazine": false,
  "views": 0,
  "createdAt": "<Firestore SERVER_TIMESTAMP>",
  "updatedAt": "<Firestore SERVER_TIMESTAMP>"
}
```

---

## 8. Environment Variables (`app/config.py`)

| Variable | Required | Default | Description |
| :--- | :--- | :--- | :--- |
| `NVIDIA_API_KEY` | Yes | — | API key for `https://integrate.api.nvidia.com/v1` |
| `MODEL_NAME` | No | `nvidia/nemotron-3.5-bolt-e4b` | NVIDIA NIM model ID (auto-falls back if set to retired `meta/llama-3.1-70b-instruct` or `meta/llama-3.3-70b-instruct`) |
| `FIREBASE_SERVICE_ACCOUNT` | One of 3 | `service-account.json` | Path to Firebase service account JSON |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | One of 3 | — | Raw JSON string of Firebase service account |
| `FIREBASE_SERVICE_ACCOUNT_BASE64` | One of 3 | — | Base64-encoded Firebase service account JSON |
| `R2_ACCOUNT_ID` | No | — | Cloudflare R2 account ID |
| `R2_ACCESS_KEY` | No | — | Cloudflare R2 S3 access key |
| `R2_SECRET_KEY` | No | — | Cloudflare R2 S3 secret key |
| `R2_BUCKET_NAME` | No | — | R2 bucket name |
| `R2_PUBLIC_URL` | No | — | Public R2 CDN base URL |
| `R2_ENDPOINT` | No | — | R2 S3 endpoint URL |
| `MAX_ARTICLES_PER_SOURCE` | No | `5` | Max RSS entries fetched per source |
| `NEWS_POSTS_PER_CYCLE` | No | `4` | Total articles published per news cycle (`9:00, 15:00, 21:00` IST) |
| `ENABLE_GOOGLE_TRENDS` | No | `true` | Enable/disable 4h & 24h Google Trends scoring, RSS, and 4h scraping |
| `TRENDS_GEOS` | No | `IN,US` | Comma-separated Google Trends country codes |
| `MAX_TRENDS_ARTICLES_PER_GEO` | No | `10` | Max English news articles pulled per geo from Google Trends RSS |
| `TRENDS_HOT_4H_POSTS_PER_CYCLE` | No | `2` | Dedicated past-4h Google Trends hot-topic posts guaranteed per cycle |
| `TRENDS_HOT_4H_TOPICS_TO_SCRAPE` | No | `8` | Top past-4h hot topics scraped via news search each cycle |
| `FETCH_INTERVAL_MINUTES` | No | `60` | Legacy config variable (scheduler uses cron `9,15,21` IST) |
| `ENABLE_MOVIE_SYNC` | No | `true` | Enable/disable midnight movie backfill & sync job |
| `MOVIE_SYNC_ON_STARTUP` | No | `true` | Also run movie sync once on startup in addition to 00:00 IST |
| `TMDB_API_KEY` | No (Recommended) | — | TMDB v3 API key (enables full trailers, OTT providers, and cast headshots; falls back to Wikipedia + IMDb Suggest if unset) |
| `MOVIE_BACKFILL_FROM` | No | `2025-01-01` | Earliest release date (`YYYY-MM-DD`) for past movie backfill |
| `MOVIE_SYNC_UPCOMING_DAYS` | No | `120` | Future days window for upcoming movie releases |
| `MOVIE_MAX_PER_INDUSTRY_PER_RUN` | No | `10` | Max new/updated movies processed per industry per sync cycle |
