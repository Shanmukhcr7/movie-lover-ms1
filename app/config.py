import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY")
    NVIDIA_API_BASE = "https://integrate.api.nvidia.com/v1"
    DEFAULT_MODEL_NAME = "nvidia/nemotron-3.5-bolt-e4b"
    RETIRED_MODELS = {
        "meta/llama-3.1-70b-instruct",
        "meta/llama-3.3-70b-instruct",
    }
    _env_model = (os.getenv("MODEL_NAME") or "").strip()
    MODEL_NAME = (
        DEFAULT_MODEL_NAME
        if not _env_model or _env_model in RETIRED_MODELS
        else _env_model
    )

    R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID")
    R2_ACCESS_KEY = os.getenv("R2_ACCESS_KEY")
    R2_SECRET_KEY = os.getenv("R2_SECRET_KEY")
    R2_BUCKET_NAME = os.getenv("R2_BUCKET_NAME")
    R2_PUBLIC_URL = os.getenv("R2_PUBLIC_URL")
    R2_ENDPOINT = os.getenv("R2_ENDPOINT")

    FIREBASE_SERVICE_ACCOUNT = os.getenv("FIREBASE_SERVICE_ACCOUNT", "service-account.json")
    FIREBASE_SERVICE_ACCOUNT_JSON = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")
    FIREBASE_SERVICE_ACCOUNT_BASE64 = os.getenv("FIREBASE_SERVICE_ACCOUNT_BASE64")

    FETCH_INTERVAL_MINUTES = int(os.getenv("FETCH_INTERVAL_MINUTES", "60"))
    MAX_ARTICLES_PER_SOURCE = int(os.getenv("MAX_ARTICLES_PER_SOURCE", "5"))
    NEWS_POSTS_PER_CYCLE = int(os.getenv("NEWS_POSTS_PER_CYCLE", "4"))
    ENABLE_GOOGLE_TRENDS = os.getenv("ENABLE_GOOGLE_TRENDS", "true").lower() == "true"
    TRENDS_GEOS = [g.strip().upper() for g in os.getenv("TRENDS_GEOS", "IN,US").split(",") if g.strip()]
    MAX_TRENDS_ARTICLES_PER_GEO = int(os.getenv("MAX_TRENDS_ARTICLES_PER_GEO", "10"))
    TRENDS_HOT_4H_POSTS_PER_CYCLE = int(os.getenv("TRENDS_HOT_4H_POSTS_PER_CYCLE", "2"))
    TRENDS_HOT_4H_TOPICS_TO_SCRAPE = int(os.getenv("TRENDS_HOT_4H_TOPICS_TO_SCRAPE", "8"))

    # Movie Automation Settings
    ENABLE_MOVIE_SYNC = os.getenv("ENABLE_MOVIE_SYNC", "true").lower() == "true"
    MOVIE_SYNC_ON_STARTUP = os.getenv("MOVIE_SYNC_ON_STARTUP", "true").lower() == "true"
    TMDB_API_KEY = os.getenv("TMDB_API_KEY", "").strip()
    MOVIE_BACKFILL_FROM = os.getenv("MOVIE_BACKFILL_FROM", "2025-01-01")
    MOVIE_SYNC_UPCOMING_DAYS = int(os.getenv("MOVIE_SYNC_UPCOMING_DAYS", "120"))
    MOVIE_MAX_PER_INDUSTRY_PER_RUN = int(os.getenv("MOVIE_MAX_PER_INDUSTRY_PER_RUN", "10"))

    MOVIE_INDUSTRIES = {
        "Tollywood": {"tmdb_lang": "te", "wiki_lang": "Telugu"},
        "Bollywood": {"tmdb_lang": "hi", "wiki_lang": "Hindi"},
        "Kollywood": {"tmdb_lang": "ta", "wiki_lang": "Tamil"},
        "Sandalwood": {"tmdb_lang": "kn", "wiki_lang": "Kannada"},
        "Mollywood": {"tmdb_lang": "ml", "wiki_lang": "Malayalam"},
        "Hollywood": {"tmdb_lang": "en", "wiki_lang": "American"},
    }

    OTT_PROVIDER_ALIASES = {
        "netflix": "Netflix",
        "amazon prime video": "Amazon Prime",
        "amazon video": "Amazon Prime",
        "amazon prime": "Amazon Prime",
        "disney plus": "Disney+ Hotstar",
        "disney+ hotstar": "Disney+ Hotstar",
        "hotstar": "Disney+ Hotstar",
        "jiohotstar": "Disney+ Hotstar",
        "zee5": "Zee5",
        "sonyliv": "SonyLIV",
        "sony liv": "SonyLIV",
        "aha": "Aha",
        "jiocinema": "JioCinema",
        "jio cinema": "JioCinema",
        "sun nxt": "SunNXT",
        "sunnxt": "SunNXT",
        "youtube": "YouTube",
        "youtube movies": "YouTube",
    }

    NEWS_SITES_RSS = {
        "India Today": "https://www.indiatoday.in/rss/home",
        "Times of India": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
        "NDTV": "https://feeds.feedburner.com/ndtvnews-top-stories",
        "The Hindu": "https://www.thehindu.com/news/national/feeder/default.rss",
        "Indian Express": "https://indianexpress.com/feed/",
        "Hindustan Times": "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml",
        "BBC": "http://feeds.bbci.co.uk/news/rss.xml",
        "CNN": "http://rss.cnn.com/rss/edition.rss",
        "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
        "NYTimes": "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml",
        "TechCrunch": "https://techcrunch.com/feed/",
        "The Verge": "https://www.theverge.com/rss/index.xml",
        "Wired": "https://www.wired.com/feed/rss",
        "Ars Technica": "http://feeds.arstechnica.com/arstechnica/index"
    }

    CATEGORIES = [
        "Politics", "Technology", "Sports", "Finance", 
        "Entertainment", "World", "Science", "Business", 
        "Cricket", "Hollywood", "Bollywood", "Tollywood"
    ]
