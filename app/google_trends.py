import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
import requests
from app.config import Config
from app.utils import logger


STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
    "he", "in", "is", "it", "its", "live", "news", "of", "on", "or", "says",
    "she", "that", "the", "to", "today", "update", "updates", "vs", "was",
    "were", "will", "with", "who", "what", "when", "where", "why", "how",
}

EXCLUDED_TREND_NEWS_DOMAINS = (
    "reutersconnect.com",
    "msn.com",
    "espn.com/nba/game",
    "espn.com/nfl/game",
    "espn.com/mlb/game",
)


def _is_mostly_english(text: str) -> bool:
    if not text:
        return False
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return (ascii_chars / len(text)) >= 0.9


def _tokenize_significant(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {t for t in tokens if len(t) >= 3 and t not in STOPWORDS}


class GoogleTrendsClient:
    REQUEST_HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }

    def fetch_window_trends(self, geo: str, hours: int) -> list[dict]:
        """
        Fetches trending topics for a specific region (`geo`) and time window (`hours`: 4 or 24)
        from Google Trends' embedded `ds:0` dataset.
        """
        url = f"https://trends.google.com/trending?geo={geo}&hours={hours}"
        try:
            response = requests.get(url, headers=self.REQUEST_HEADERS, timeout=15)
            response.raise_for_status()

            match = re.search(
                r"AF_initDataCallback\(\{key:\s*'ds:0'.*?data:(\[.*?\]),\s*sideChannel",
                response.text,
                re.S,
            )
            if not match:
                logger.warning(f"Google Trends ds:0 payload not found for geo={geo}, hours={hours}")
                return []

            data = json.loads(match.group(1))
            raw_items = data[1] if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list) else []

            topics = []
            for item in raw_items:
                if not isinstance(item, list) or not item:
                    continue
                title = str(item[0] or "").strip()
                if not title:
                    continue
                volume = item[6] if len(item) > 6 and isinstance(item[6], (int, float)) else 0
                growth = item[8] if len(item) > 8 and isinstance(item[8], (int, float)) else 0
                related_raw = item[9] if len(item) > 9 and isinstance(item[9], list) else []
                related = [str(r).strip() for r in related_raw if r]

                topics.append({
                    "title": title,
                    "geo": geo,
                    "hours": hours,
                    "volume": int(volume),
                    "growth": int(growth),
                    "related": related,
                })

            logger.info(f"Fetched {len(topics)} Google Trends topics for {geo} (past {hours}h).")
            return topics
        except Exception as e:
            logger.warning(f"Failed to fetch Google Trends ({geo}, {hours}h): {e}")
            return []

    def fetch_rss_news_items(self, geo: str, max_items: int = 10) -> list[dict]:
        """
        Fetches trending topic news articles from Google Trends RSS feed (`ht:news_item`).
        """
        url = f"https://trends.google.com/trending/rss?geo={geo}"
        articles = []
        seen_links = set()

        try:
            response = requests.get(url, headers=self.REQUEST_HEADERS, timeout=15)
            response.raise_for_status()

            root = ET.fromstring(response.content)
            ns = {"ht": "https://trends.google.com/trending/rss"}

            for item in root.findall("./channel/item"):
                trend_title = (item.findtext("title") or "").strip()
                approx_traffic = (item.findtext("ht:approx_traffic", namespaces=ns) or "").strip()
                pub_date = (item.findtext("pubDate") or "").strip()

                for news_el in item.findall("ht:news_item", namespaces=ns):
                    news_title = (news_el.findtext("ht:news_item_title", namespaces=ns) or "").strip()
                    news_url = (news_el.findtext("ht:news_item_url", namespaces=ns) or "").strip()
                    news_source = (news_el.findtext("ht:news_item_source", namespaces=ns) or "Google Trends").strip()

                    if not news_title or not news_url or news_url in seen_links:
                        continue
                    if any(dom in news_url.lower() for dom in EXCLUDED_TREND_NEWS_DOMAINS):
                        continue
                    if not _is_mostly_english(news_title):
                        continue

                    seen_links.add(news_url)
                    articles.append({
                        "source": news_source,
                        "title": news_title,
                        "link": news_url,
                        "published": pub_date,
                        "from_google_trends": True,
                        "trend_origin_topic": trend_title,
                        "trend_origin_traffic": approx_traffic,
                        "trend_origin_geo": geo,
                    })
                    if len(articles) >= max_items:
                        return articles
                    break  # Take at most 1 English news article per trending topic

            return articles
        except Exception as e:
            logger.warning(f"Failed to fetch Google Trends RSS for {geo}: {e}")
            return []

    def fetch_hot_4h_topic_articles(
        self,
        snapshot: dict,
        max_topics: int = 8,
        articles_per_topic: int = 2,
    ) -> list[dict]:
        """
        Scrapes fresh news article links for the top hot topics from the past 4 hours
        (prioritizing topics that are also common across the past 24 hours).
        """
        if not snapshot:
            return []

        ordered_topics = []
        seen_topic_keys = set()

        for t in snapshot.get("common_hot_topics", []):
            title = t.get("title", "").strip()
            if title and _is_mostly_english(title) and title.lower() not in seen_topic_keys:
                seen_topic_keys.add(title.lower())
                ordered_topics.append({
                    "title": title,
                    "windows": ["4h", "24h"],
                    "volume": t.get("volume_4h", 0),
                    "geos": t.get("geos", []),
                })

        for t in snapshot.get("hot_4h_topics", []):
            title = t.get("title", "").strip()
            if title and _is_mostly_english(title) and title.lower() not in seen_topic_keys:
                seen_topic_keys.add(title.lower())
                ordered_topics.append({
                    "title": title,
                    "windows": ["4h"],
                    "volume": t.get("volume", 0),
                    "geos": t.get("geos", []),
                })

        articles = []
        seen_links = set()

        for topic in ordered_topics[:max_topics]:
            query_str = urllib.parse.quote(topic["title"])
            rss_url = f"https://www.bing.com/news/search?q={query_str}&format=rss"
            try:
                resp = requests.get(rss_url, headers=self.REQUEST_HEADERS, timeout=10)
                if not resp.ok:
                    continue
                root = ET.fromstring(resp.content)
                picked_for_topic = 0

                for item in root.findall("./channel/item"):
                    raw_link = (item.findtext("link") or "").strip()
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(raw_link).query)
                    real_url = (qs.get("url", [raw_link])[0] or "").strip()
                    news_title = (item.findtext("title") or "").strip()
                    pub_date = (item.findtext("pubDate") or "").strip()
                    source_name = (
                        item.findtext("{http://www.bing.com/schemas/news}Source")
                        or urllib.parse.urlparse(real_url).netloc.replace("www.", "")
                        or "Google Trends 4h"
                    )

                    if not news_title or not real_url or real_url in seen_links:
                        continue
                    if any(dom in real_url.lower() for dom in EXCLUDED_TREND_NEWS_DOMAINS):
                        continue
                    if not _is_mostly_english(news_title):
                        continue

                    seen_links.add(real_url)
                    articles.append({
                        "source": source_name,
                        "title": news_title,
                        "link": real_url,
                        "published": pub_date,
                        "from_google_trends": True,
                        "from_hot_4h_trends": True,
                        "trend_origin_topic": topic["title"],
                        "trend_origin_windows": topic["windows"],
                        "trend_origin_volume": topic["volume"],
                    })
                    picked_for_topic += 1
                    if picked_for_topic >= articles_per_topic:
                        break
            except Exception as e:
                logger.warning(f"Failed scraping 4h trend news for '{topic['title']}': {e}")

        logger.info(f"Scraped {len(articles)} news articles for top {min(max_topics, len(ordered_topics))} past-4h Google Trends topics.")
        return articles

    def get_trending_snapshot(self) -> dict:
        """
        Fetches past 4h and past 24h Google Trends across configured regions,
        identifies common hot topics (present in both 4h and 24h), and collects RSS news items.
        """
        topics_4h = []
        topics_24h = []
        rss_articles = []

        for geo in Config.TRENDS_GEOS:
            topics_4h.extend(self.fetch_window_trends(geo, 4))
            topics_24h.extend(self.fetch_window_trends(geo, 24))
            rss_articles.extend(
                self.fetch_rss_news_items(geo, max_items=Config.MAX_TRENDS_ARTICLES_PER_GEO)
            )

        by_key_4h: dict[str, dict] = {}
        for t in topics_4h:
            key = t["title"].lower()
            existing = by_key_4h.get(key)
            if not existing:
                by_key_4h[key] = {
                    "title": t["title"],
                    "volume_4h": t["volume"],
                    "growth_4h": t["growth"],
                    "geos": {t["geo"]},
                    "related": list(t["related"]),
                }
            else:
                existing["volume_4h"] += t["volume"]
                existing["growth_4h"] = max(existing["growth_4h"], t["growth"])
                existing["geos"].add(t["geo"])
                for r in t["related"]:
                    if r not in existing["related"]:
                        existing["related"].append(r)

        by_key_24h: dict[str, dict] = {}
        for t in topics_24h:
            key = t["title"].lower()
            existing = by_key_24h.get(key)
            if not existing:
                by_key_24h[key] = {
                    "title": t["title"],
                    "volume_24h": t["volume"],
                    "growth_24h": t["growth"],
                    "geos": {t["geo"]},
                    "related": list(t["related"]),
                }
            else:
                existing["volume_24h"] += t["volume"]
                existing["growth_24h"] = max(existing["growth_24h"], t["growth"])
                existing["geos"].add(t["geo"])
                for r in t["related"]:
                    if r not in existing["related"]:
                        existing["related"].append(r)

        common_keys = set(by_key_4h.keys()) & set(by_key_24h.keys())
        common_hot_topics = []
        for key in common_keys:
            t4 = by_key_4h[key]
            t24 = by_key_24h[key]
            combined_geos = sorted(t4["geos"] | t24["geos"])
            merged_related = list(dict.fromkeys(t4["related"] + t24["related"]))
            common_hot_topics.append({
                "title": t4["title"],
                "volume_4h": t4["volume_4h"],
                "volume_24h": t24["volume_24h"],
                "growth_4h": t4["growth_4h"],
                "growth_24h": t24["growth_24h"],
                "geos": combined_geos,
                "related": merged_related,
                "score": (t4["volume_4h"] * 2) + t24["volume_24h"] + (len(combined_geos) * 10000),
            })

        common_hot_topics.sort(key=lambda x: (x["score"], x["growth_4h"]), reverse=True)

        hot_4h_topics = sorted(
            [
                {
                    "title": v["title"],
                    "volume": v["volume_4h"],
                    "growth": v["growth_4h"],
                    "geos": sorted(v["geos"]),
                    "related": v["related"],
                }
                for v in by_key_4h.values()
            ],
            key=lambda x: (x["volume"], x["growth"]),
            reverse=True,
        )

        hot_24h_topics = sorted(
            [
                {
                    "title": v["title"],
                    "volume": v["volume_24h"],
                    "growth": v["growth_24h"],
                    "geos": sorted(v["geos"]),
                    "related": v["related"],
                }
                for v in by_key_24h.values()
            ],
            key=lambda x: (x["volume"], x["growth"]),
            reverse=True,
        )

        logger.info(
            f"Google Trends snapshot: {len(hot_4h_topics)} (4h), "
            f"{len(hot_24h_topics)} (24h), {len(common_hot_topics)} common hot topics, "
            f"{len(rss_articles)} trend news items."
        )

        return {
            "common_hot_topics": common_hot_topics,
            "hot_4h_topics": hot_4h_topics,
            "hot_24h_topics": hot_24h_topics,
            "rss_articles": rss_articles,
        }

    @staticmethod
    def _build_searchable_trends(snapshot: dict) -> list[dict]:
        """Builds a deduplicated weighted list of trends for article matching."""
        searchable: dict[str, dict] = {}

        for t in snapshot.get("common_hot_topics", []):
            key = t["title"].lower()
            searchable[key] = {
                "title": t["title"],
                "phrases": [t["title"]] + t.get("related", [])[:5],
                "weight": 300 + min(t["volume_4h"] + t["volume_24h"], 1_000_000) / 1000.0,
                "windows": ["4h", "24h"],
                "volume": t["volume_4h"] + t["volume_24h"],
            }

        for t in snapshot.get("hot_4h_topics", []):
            key = t["title"].lower()
            if key not in searchable:
                searchable[key] = {
                    "title": t["title"],
                    "phrases": [t["title"]] + t.get("related", [])[:4],
                    "weight": 150 + min(t["volume"], 500_000) / 1000.0,
                    "windows": ["4h"],
                    "volume": t["volume"],
                }

        for t in snapshot.get("hot_24h_topics", []):
            key = t["title"].lower()
            if key not in searchable:
                searchable[key] = {
                    "title": t["title"],
                    "phrases": [t["title"]] + t.get("related", [])[:4],
                    "weight": 100 + min(t["volume"], 500_000) / 1000.0,
                    "windows": ["24h"],
                    "volume": t["volume"],
                }

        # Precompute tokens once per trend
        entries = []
        for entry in searchable.values():
            phrase_specs = []
            for p in entry["phrases"]:
                p_low = p.lower().strip()
                if not p_low or not _is_mostly_english(p_low):
                    continue
                sig_tokens = _tokenize_significant(p_low)
                if not sig_tokens:
                    continue
                phrase_specs.append((p_low, sig_tokens))
            if phrase_specs:
                entry["phrase_specs"] = phrase_specs
                entries.append(entry)
        return entries

    def score_articles_against_trends(self, articles: list[dict], snapshot: dict) -> list[dict]:
        """
        Annotates and sorts articles by how strongly they match Google Trends
        (prioritizing common 4h+24h topics, then 4h and 24h topics).
        """
        if not articles or not snapshot:
            return articles

        trend_entries = self._build_searchable_trends(snapshot)

        for article in articles:
            title_low = (article.get("title") or "").lower()
            title_tokens = _tokenize_significant(title_low)
            total_score = 0.0
            matched_topics = []
            matched_windows = set()

            # Boost articles pulled directly from Google Trends (especially 4h hot topics)
            if article.get("from_hot_4h_trends"):
                total_score += 200.0 + min(article.get("trend_origin_volume", 0), 500_000) / 1000.0
                origin_topic = article.get("trend_origin_topic")
                if origin_topic and _is_mostly_english(origin_topic):
                    matched_topics.append(origin_topic)
                matched_windows.update(article.get("trend_origin_windows") or ["4h"])
            elif article.get("from_google_trends"):
                total_score += 80.0
                origin_topic = article.get("trend_origin_topic")
                if origin_topic and _is_mostly_english(origin_topic):
                    matched_topics.append(origin_topic)

            for entry in trend_entries:
                matched = False
                for phrase_low, sig_tokens in entry["phrase_specs"]:
                    if len(sig_tokens) == 1:
                        tok = next(iter(sig_tokens))
                        if len(tok) >= 5 and tok in title_tokens:
                            matched = True
                            break
                    else:
                        if re.search(rf"\b{re.escape(phrase_low)}\b", title_low):
                            matched = True
                            break
                        if len(sig_tokens & title_tokens) >= 2:
                            matched = True
                            break

                if matched:
                    total_score += entry["weight"]
                    if entry["title"] not in matched_topics:
                        matched_topics.append(entry["title"])
                    matched_windows.update(entry["windows"])

            article["trend_score"] = round(total_score, 1)
            article["trend_matches"] = matched_topics[:5]
            article["trend_windows"] = sorted(matched_windows)

        # Sort by trend_score descending while preserving feed order for ties
        return sorted(articles, key=lambda a: a.get("trend_score", 0.0), reverse=True)

    @staticmethod
    def format_prompt_context(snapshot: dict, max_common: int = 20, max_window: int = 12) -> str:
        """Formats 4h, 24h, and common Google Trends topics for the AI editor prompt."""
        if not snapshot:
            return ""

        lines = []
        common = [t for t in snapshot.get("common_hot_topics", []) if _is_mostly_english(t["title"])]
        hot_4h = [t for t in snapshot.get("hot_4h_topics", []) if _is_mostly_english(t["title"])]
        hot_24h = [t for t in snapshot.get("hot_24h_topics", []) if _is_mostly_english(t["title"])]

        if common:
            lines.append("COMMON HOT TOPICS (Trending in BOTH Past 4h AND Past 24h):")
            for t in common[:max_common]:
                geos = "/".join(t["geos"])
                lines.append(
                    f"- {t['title']} ({geos}, 4h vol={t['volume_4h']}+, 24h vol={t['volume_24h']}+)"
                )

        if hot_4h:
            lines.append("\nTOP RISING TOPICS (Past 4 Hours):")
            for t in hot_4h[:max_window]:
                geos = "/".join(t["geos"])
                lines.append(f"- {t['title']} ({geos}, vol={t['volume']}+, growth={t['growth']}%)")

        if hot_24h:
            lines.append("\nTOP HIGH-VOLUME TOPICS (Past 24 Hours):")
            for t in hot_24h[:max_window]:
                geos = "/".join(t["geos"])
                lines.append(f"- {t['title']} ({geos}, vol={t['volume']}+)")

        return "\n".join(lines)


google_trends = GoogleTrendsClient()
