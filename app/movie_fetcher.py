from datetime import datetime, timedelta, timezone
import re
from bs4 import BeautifulSoup
import requests
from app.ai_writer import ai_writer
from app.config import Config
from app.utils import logger


LANGUAGE_NAME_MAP = {
    "te": "Telugu",
    "hi": "Hindi",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "en": "English",
}


def _normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def _parse_date_to_utc(date_str: str) -> datetime | None:
    if not date_str:
        return None
    cleaned = re.sub(r"\[.*?\]", "", date_str).strip()
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%B %d, %Y", "%d %b %Y", "%b %d, %Y"):
        try:
            dt = datetime.strptime(cleaned, fmt)
            return dt.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _format_usd_box_office(revenue: int | float) -> str:
    if not revenue or revenue <= 0:
        return ""
    if revenue >= 1_000_000_000:
        return f"${revenue / 1_000_000_000:.2f}B"
    if revenue >= 1_000_000:
        return f"${revenue / 1_000_000:.1f}M"
    return f"${int(revenue):,}"


def _extract_genres_from_text(text: str) -> str:
    known = [
        "Action", "Adventure", "Animation", "Biography", "Comedy", "Crime",
        "Documentary", "Drama", "Family", "Fantasy", "Historical", "Horror",
        "Mystery", "Romance", "Romantic", "Sci-Fi", "Science Fiction", "Sports",
        "Superhero", "Thriller",
    ]
    low = (text or "").lower()
    found = []
    for g in known:
        if re.search(rf"\b{re.escape(g.lower())}\b", low):
            label = "Romance" if g == "Romantic" else g
            if label not in found:
                found.append(label)
        if len(found) >= 3:
            break
    return ", ".join(found)


class MovieFetcher:
    REQUEST_HEADERS = {
        "User-Agent": "MovieReporterBot/1.0 (https://movielovers.in)"
    }
    TMDB_BASES = (
        "https://api.tmdb.org/3",
        "https://api.themoviedb.org/3",
    )
    TMDB_IMG_BASE = "https://image.tmdb.org/t/p/w780"
    TMDB_PROFILE_BASE = "https://image.tmdb.org/t/p/w300"

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(self.REQUEST_HEADERS)
        self._person_image_cache: dict[str, str] = {}
        self._preferred_tmdb_base: str | None = None

    def fetch_movies(self, existing_movies: dict | None = None) -> list[dict]:
        """
        Discovers and enriches past + upcoming movies across all configured industries.
        Uses TMDB API if `TMDB_API_KEY` is configured, and Wikipedia + IMDb Suggest as fallback.
        """
        existing_by_title = (existing_movies or {}).get("by_title", {})
        existing_by_tmdb = (existing_movies or {}).get("by_tmdb", {})

        if Config.TMDB_API_KEY:
            logger.info("Using TMDB API as primary movie data source (with Wikipedia fallback).")
            tmdb_movies = self._fetch_from_tmdb(existing_by_title, existing_by_tmdb)
            if tmdb_movies:
                return tmdb_movies
            logger.warning("TMDB returned 0 movies; falling back to Wikipedia + IMDb Suggest pipeline.")

        logger.info("Using Wikipedia + IMDb Suggest movie pipeline.")
        return self._fetch_from_wikipedia(existing_by_title)

    # ------------------------------------------------------------------
    # TMDB Primary Pipeline
    # ------------------------------------------------------------------
    def _tmdb_get(self, path: str, params: dict | None = None) -> dict:
        query = {"api_key": Config.TMDB_API_KEY, **(params or {})}
        bases = (
            [self._preferred_tmdb_base] + [b for b in self.TMDB_BASES if b != self._preferred_tmdb_base]
            if self._preferred_tmdb_base
            else list(self.TMDB_BASES)
        )
        last_err = None
        for base in bases:
            for _attempt in range(2):
                try:
                    resp = self.session.get(
                        f"{base}{path}",
                        params=query,
                        headers={"Accept": "application/json"},
                        timeout=15,
                    )
                    if resp.status_code == 401:
                        raise PermissionError("TMDB API key unauthorized (401)")
                    resp.raise_for_status()
                    self._preferred_tmdb_base = base
                    return resp.json()
                except PermissionError:
                    raise
                except Exception as e:
                    last_err = e
        raise last_err

    def _fetch_from_tmdb(self, existing_by_title: dict, existing_by_tmdb: dict) -> list[dict]:
        now = datetime.now(timezone.utc)
        start_date = Config.MOVIE_BACKFILL_FROM
        end_date = (now + timedelta(days=Config.MOVIE_SYNC_UPCOMING_DAYS)).strftime("%Y-%m-%d")

        collected = []
        seen_tmdb_ids = set()

        for industry, meta in Config.MOVIE_INDUSTRIES.items():
            lang = meta["tmdb_lang"]
            per_industry_target = Config.MOVIE_MAX_PER_INDUSTRY_PER_RUN
            candidates = []

            # Fetch up to 3 pages of popular releases from backfill date through upcoming
            for page in range(1, 4):
                try:
                    data = self._tmdb_get(
                        "/discover/movie",
                        {
                            "with_original_language": lang,
                            "primary_release_date.gte": start_date,
                            "primary_release_date.lte": end_date,
                            "sort_by": "popularity.desc",
                            "page": page,
                        },
                    )
                    results = data.get("results", [])
                    if not results:
                        break
                    candidates.extend(results)
                except PermissionError as e:
                    logger.warning(f"TMDB authentication failed: {e}")
                    return []
                except Exception as e:
                    logger.warning(f"TMDB discover failed for {industry} page {page}: {e}")
                    break

            # Also pull upcoming/latest sorted by release_date.desc so brand-new announcements aren't missed
            try:
                recent_data = self._tmdb_get(
                    "/discover/movie",
                    {
                        "with_original_language": lang,
                        "primary_release_date.gte": (now - timedelta(days=30)).strftime("%Y-%m-%d"),
                        "primary_release_date.lte": end_date,
                        "sort_by": "release_date.desc",
                        "page": 1,
                    },
                )
                candidates.extend(recent_data.get("results", []))
            except Exception as e:
                logger.warning(f"TMDB recent discover failed for {industry}: {e}")

            # Dedupe and prioritize: missing movies first, then existing movies missing fields
            prioritized = []
            local_seen = set()
            for item in candidates:
                tid = str(item.get("id", ""))
                if not tid or tid in local_seen or tid in seen_tmdb_ids:
                    continue
                local_seen.add(tid)

                title = (item.get("title") or item.get("original_title") or "").strip()
                if not title:
                    continue
                norm = _normalize_title_key(title)
                existing = existing_by_tmdb.get(tid) or existing_by_title.get(norm)
                needs_update = self._needs_enrichment(existing)
                priority = 0 if existing is None else (1 if needs_update else 2)
                if priority == 2:
                    continue
                prioritized.append((priority, item))

            prioritized.sort(key=lambda x: x[0])
            selected = [it for _, it in prioritized[:per_industry_target]]

            for item in selected:
                tid = str(item["id"])
                seen_tmdb_ids.add(tid)
                movie_obj = self._build_tmdb_movie_record(item["id"], industry, lang)
                if movie_obj:
                    collected.append(movie_obj)

        return collected

    def _build_tmdb_movie_record(self, tmdb_id: int, industry: str, orig_lang: str) -> dict | None:
        try:
            detail = self._tmdb_get(
                f"/movie/{tmdb_id}",
                {"append_to_response": "videos,credits,watch/providers"},
            )
        except Exception as e:
            logger.warning(f"TMDB detail failed for id={tmdb_id}: {e}")
            return None

        title = (detail.get("title") or detail.get("original_title") or "").strip()
        rel_dt = _parse_date_to_utc(detail.get("release_date", ""))
        if not title or not rel_dt:
            return None

        genres = ", ".join(g["name"] for g in detail.get("genres", []) if g.get("name")) or "Drama"
        description = (detail.get("overview") or "").strip()
        poster_path = detail.get("poster_path")
        poster_url = f"{self.TMDB_IMG_BASE}{poster_path}" if poster_path else ""

        # Trailers & language trailers
        videos = detail.get("videos", {}).get("results", [])
        yt_videos = [v for v in videos if v.get("site") == "YouTube" and v.get("key")]
        yt_trailers = [v for v in yt_videos if v.get("type") in ("Trailer", "Teaser")]
        yt_trailers.sort(key=lambda v: (v.get("type") == "Trailer", bool(v.get("official"))), reverse=True)

        trailer_url = f"https://www.youtube.com/watch?v={yt_trailers[0]['key']}" if yt_trailers else ""
        language_trailers = []
        seen_trailer_langs = set()
        for v in yt_trailers:
            v_lang = LANGUAGE_NAME_MAP.get(v.get("iso_639_1", ""), "")
            if v_lang and v_lang not in seen_trailer_langs:
                seen_trailer_langs.add(v_lang)
                language_trailers.append({
                    "language": v_lang,
                    "url": f"https://www.youtube.com/watch?v={v['key']}",
                })

        # OTT providers (check India first, then US)
        wp_results = detail.get("watch/providers", {}).get("results", {})
        ott_platforms = []
        ott_links = []
        seen_ott = set()
        for region in ("IN", "US"):
            region_data = wp_results.get(region) or {}
            provider_link = region_data.get("link") or ""
            for bucket in ("flatrate", "free", "ads", "rent", "buy"):
                for prov in region_data.get(bucket, []):
                    raw_name = (prov.get("provider_name") or "").strip().lower()
                    mapped = Config.OTT_PROVIDER_ALIASES.get(raw_name)
                    if mapped and mapped not in seen_ott:
                        seen_ott.add(mapped)
                        ott_platforms.append(mapped)
                        ott_links.append({"name": mapped, "url": provider_link})

        # Box office
        revenue = detail.get("revenue") or 0
        box_office = _format_usd_box_office(revenue)
        if not box_office:
            wiki_extra = self._lookup_wiki_and_imdb(title, rel_dt.year)
            if wiki_extra.get("box_office"):
                box_office = wiki_extra["box_office"]
            if not description and wiki_extra.get("description"):
                description = wiki_extra["description"]
            if not poster_url and wiki_extra.get("poster"):
                poster_url = wiki_extra["poster"]

        industries_list = [industry]
        spoken = {s.get("iso_639_1") for s in detail.get("spoken_languages", [])}
        if industry != "Hollywood" and (len(spoken) >= 3 or len(language_trailers) >= 2):
            industries_list.append("Pan India")

        # Cast
        raw_cast = detail.get("credits", {}).get("cast", [])[:6]
        cast = []
        for member in raw_cast:
            name = (member.get("name") or "").strip()
            if not name:
                continue
            prof = member.get("profile_path")
            cast.append({
                "name": name,
                "role": (member.get("character") or "Actor").strip() or "Actor",
                "image_url": f"{self.TMDB_PROFILE_BASE}{prof}" if prof else "",
            })

        popularity = float(detail.get("popularity") or 0.0)
        is_top_box_office = bool(box_office) and (revenue >= 40_000_000 or "crore" in box_office.lower() or "cr" in box_office.lower())

        return {
            "title": title,
            "genre": genres,
            "industry": industries_list,
            "releaseDate": rel_dt,
            "description": description,
            "poster_url": poster_url,
            "trailerUrl": trailer_url,
            "languageTrailers": language_trailers,
            "boxOffice": box_office,
            "ottPlatforms": ott_platforms,
            "ottLinks": ott_links,
            "ottPublished": bool(ott_platforms),
            "isTopBoxOffice": is_top_box_office,
            "isPopular": popularity >= 20.0,
            "cast": cast,
            "tmdbId": str(tmdb_id),
            "sourceUrl": f"https://www.themoviedb.org/movie/{tmdb_id}",
        }

    # ------------------------------------------------------------------
    # Wikipedia + IMDb Suggest Fallback Pipeline
    # ------------------------------------------------------------------
    def _fetch_from_wikipedia(self, existing_by_title: dict) -> list[dict]:
        try:
            start_year = int(Config.MOVIE_BACKFILL_FROM[:4])
        except ValueError:
            start_year = datetime.now(timezone.utc).year - 1
        current_year = datetime.now(timezone.utc).year
        years = list(range(current_year, start_year - 1, -1))
        min_dt = _parse_date_to_utc(Config.MOVIE_BACKFILL_FROM) or datetime(start_year, 1, 1, tzinfo=timezone.utc)

        collected = []
        seen_titles = set()

        for industry, meta in Config.MOVIE_INDUSTRIES.items():
            wiki_lang = meta["wiki_lang"]
            per_industry_target = Config.MOVIE_MAX_PER_INDUSTRY_PER_RUN
            rows = []

            for yr in years:
                page_title = f"List_of_{wiki_lang}_films_of_{yr}"
                rows.extend(self._parse_wikipedia_film_list(page_title, yr))

            prioritized = []
            for row in rows:
                title = row["title"]
                norm = _normalize_title_key(title)
                if not norm or norm in seen_titles:
                    continue
                existing = existing_by_title.get(norm)
                needs_update = self._needs_enrichment(existing)
                priority = 0 if existing is None else (1 if needs_update else 2)
                if priority == 2:
                    continue
                prioritized.append((priority, row))

            prioritized.sort(key=lambda x: x[0])
            picked_count = 0

            for _, row in prioritized:
                if picked_count >= per_industry_target:
                    break
                norm = _normalize_title_key(row["title"])
                seen_titles.add(norm)

                enriched = self._lookup_wiki_and_imdb(
                    row["title"],
                    row["year"],
                    wiki_page=row.get("wiki_page"),
                )
                rel_dt = enriched.get("release_date") or datetime(row["year"], 1, 1, tzinfo=timezone.utc)
                if rel_dt < min_dt:
                    continue

                description = enriched.get("description") or ""
                genre = enriched.get("genre") or _extract_genres_from_text(description)
                box_office = row.get("box_office") or enriched.get("box_office") or ""

                is_pan_india = False
                if not genre or not description:
                    ai_meta = ai_writer.enrich_movie_metadata(
                        row["title"], industry, description, genre
                    )
                    genre = genre or ai_meta["genre"]
                    is_pan_india = ai_meta["is_pan_india"]
                    description = description or ai_meta["description"]
                elif industry != "Hollywood" and "pan-india" in description.lower():
                    is_pan_india = True

                industries_list = [industry]
                if is_pan_india and "Pan India" not in industries_list:
                    industries_list.append("Pan India")

                cast_list = []
                for actor_name in enriched.get("cast", [])[:6]:
                    actor_img = self._lookup_wiki_person_image(actor_name)
                    cast_list.append({
                        "name": actor_name,
                        "role": "Actor",
                        "image_url": actor_img,
                    })

                collected.append({
                    "title": row["title"],
                    "genre": genre or "Drama",
                    "industry": industries_list,
                    "releaseDate": rel_dt,
                    "description": description,
                    "poster_url": enriched.get("poster") or "",
                    "trailerUrl": "",
                    "languageTrailers": [],
                    "boxOffice": box_office,
                    "ottPlatforms": [],
                    "ottLinks": [],
                    "ottPublished": False,
                    "isTopBoxOffice": bool(box_office),
                    "isPopular": bool(box_office) or row["year"] >= current_year,
                    "cast": cast_list,
                    "tmdbId": None,
                    "sourceUrl": (
                        f"https://en.wikipedia.org/wiki/{requests.utils.quote(row['wiki_page'])}"
                        if row.get("wiki_page")
                        else ""
                    ),
                })
                picked_count += 1

        return collected

    def _parse_wikipedia_film_list(self, page_title: str, year: int) -> list[dict]:
        films = []
        try:
            resp = self.session.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "parse", "page": page_title, "prop": "text", "format": "json"},
                timeout=15,
            )
            resp.raise_for_status()
            payload = resp.json()
            if "parse" not in payload:
                return films

            soup = BeautifulSoup(payload["parse"]["text"]["*"], "html.parser")
            for table in soup.select("table.wikitable"):
                headers = [th.get_text(" ", strip=True).lower() for th in table.select("tr th")]
                if not any("title" in h for h in headers):
                    continue

                for row in table.select("tr")[1:]:
                    cells = row.find_all(["td", "th"])
                    if len(cells) < 2:
                        continue

                    title_cell = next(
                        (
                            c for c in cells
                            if c.find("i") or (c.find("a") and not c.get_text(strip=True).isdigit())
                        ),
                        None,
                    )
                    if not title_cell:
                        continue

                    raw_title = re.sub(r"[†‡*\[].*", "", title_cell.get_text(" ", strip=True)).strip()
                    if not raw_title or len(raw_title) < 2:
                        continue

                    link_el = title_cell.find("a")
                    wiki_page = None
                    if link_el and link_el.has_attr("title"):
                        cand_title = link_el["title"]
                        if not cand_title.startswith("Edit section") and "page does not exist" not in cand_title:
                            wiki_page = cand_title

                    # Detect box office column text if present in row
                    box_office = ""
                    for c in cells:
                        ctext = c.get_text(" ", strip=True)
                        if re.search(r"(₹|\$)\s*\d", ctext):
                            box_office = re.sub(r"\[.*?\]", "", ctext).strip()
                            break

                    films.append({
                        "title": raw_title,
                        "wiki_page": wiki_page,
                        "year": year,
                        "box_office": box_office,
                    })
        except Exception as e:
            logger.warning(f"Failed parsing Wikipedia list '{page_title}': {e}")
        return films

    def _lookup_wiki_and_imdb(self, title: str, year: int, wiki_page: str | None = None) -> dict:
        info = {
            "description": "",
            "poster": "",
            "release_date": None,
            "genre": "",
            "cast": [],
            "box_office": "",
        }

        if wiki_page:
            try:
                rs = self.session.get(
                    f"https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(wiki_page)}",
                    timeout=10,
                )
                if rs.ok:
                    sdata = rs.json()
                    info["description"] = (sdata.get("extract") or "").strip()
                    info["poster"] = (sdata.get("originalimage") or sdata.get("thumbnail") or {}).get("source", "")
            except Exception:
                pass

            try:
                rp = self.session.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={"action": "parse", "page": wiki_page, "prop": "text", "section": 0, "format": "json"},
                    timeout=10,
                )
                if rp.ok and "parse" in rp.json():
                    soup = BeautifulSoup(rp.json()["parse"]["text"]["*"], "html.parser")
                    box = soup.select_one("table.infobox")
                    if box:
                        for tr in box.select("tr"):
                            th = tr.find("th")
                            td = tr.find("td")
                            if not th or not td:
                                continue
                            k = th.get_text(" ", strip=True).lower()
                            if "starring" in k:
                                names = [li.get_text(" ", strip=True) for li in td.select("li")]
                                if not names:
                                    names = [a.get_text(" ", strip=True) for a in td.select("a") if a.get_text(strip=True)]
                                info["cast"] = [re.sub(r"\[.*?\]", "", n).strip() for n in names if n][:8]
                            elif "release date" in k:
                                txt = td.get_text(" ", strip=True)
                                m = re.search(r"(\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]+\s+\d{4}|[A-Za-z]+\s+\d{1,2},\s+\d{4})", txt)
                                if m:
                                    info["release_date"] = _parse_date_to_utc(m.group(1))
                            elif "box office" in k:
                                info["box_office"] = re.sub(r"\[.*?\]", "", td.get_text(" ", strip=True)).strip()
            except Exception:
                pass

        # IMDb Suggest fallback for missing poster or cast
        if not info["poster"] or not info["cast"]:
            try:
                slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
                if slug:
                    ri = self.session.get(
                        f"https://v3.sg.media-imdb.com/suggestion/{slug[0]}/{requests.utils.quote(title)}.json",
                        timeout=10,
                    )
                    if ri.ok:
                        for item in ri.json().get("d", []):
                            if item.get("qid") in ("movie", "tvMovie"):
                                if year and item.get("y") and abs(int(item["y"]) - int(year)) > 1:
                                    continue
                                if not info["poster"] and item.get("i", {}).get("imageUrl"):
                                    info["poster"] = item["i"]["imageUrl"]
                                if not info["cast"] and item.get("s"):
                                    info["cast"] = [x.strip() for x in item["s"].split(",") if x.strip()][:6]
                                break
            except Exception:
                pass

        return info

    def _lookup_wiki_person_image(self, name: str) -> str:
        key = name.strip().lower()
        if key in self._person_image_cache:
            return self._person_image_cache[key]
        img = ""
        try:
            rs = self.session.get(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(name)}",
                timeout=8,
            )
            if rs.ok:
                data = rs.json()
                img = (data.get("thumbnail") or data.get("originalimage") or {}).get("source", "")
        except Exception:
            pass
        self._person_image_cache[key] = img
        return img

    @staticmethod
    def _needs_enrichment(existing: dict | None) -> bool:
        if not existing:
            return False
        missing_core = any([
            not existing.get("posterUrl"),
            not existing.get("description"),
            not existing.get("genre"),
            not existing.get("cast"),
            not existing.get("boxOffice"),
        ])
        if Config.TMDB_API_KEY:
            return missing_core or not existing.get("trailerUrl") or not existing.get("ottPlatforms")
        return missing_core


movie_fetcher = MovieFetcher()
