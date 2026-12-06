import time
from app.config import Config
from app.utils import logger
from app.rss_fetcher import rss_fetcher
from app.duplicate_checker import duplicate_checker
from app.article_parser import article_parser
from app.ai_writer import ai_writer
from app.category_classifier import category_classifier
from app.r2_uploader import r2_uploader
from app.firebase_client import firebase_client
from app.slug_generator import slug_generator
from app.google_trends import google_trends

def process_single_article(article_meta: dict) -> bool:
    source = article_meta["source"]
    title = article_meta["title"]
    url = article_meta["link"]
    
    logger.info(f"Processing: {title} from {source}")

    # 1. Duplicate check
    norm_title = duplicate_checker.normalize_string(title)
    if duplicate_checker.is_duplicate(url, norm_title):
        logger.info(f"Skipping duplicate: {title}")
        return False
        
    # 2. Extract content
    parsed = article_parser.parse(url)
    if not parsed["success"]:
        logger.warning(f"Skipping {title} - failed to extract content")
        return False
        
    original_text = parsed["text"]
    original_image = parsed["top_image"]
    author = ", ".join(parsed["authors"]) if parsed["authors"] else source
    
    # 3. AI Rewrite & Classify
    rewrite_result = ai_writer.rewrite_article(
        title,
        original_text,
        trending_keywords=article_meta.get("trend_matches"),
    )
    if not rewrite_result["success"]:
        logger.warning(f"Skipping {title} - AI rewrite failed")
        return False
        
    ai_data = rewrite_result["data"]
    seo_title = ai_data.get("seo_title", title)
    summary = ai_data.get("summary", "")
    content = ai_data.get("content", original_text)
    
    # Append Copyright / Original Source Credit
    content += (
        f'<hr /><p><strong>Disclaimer:</strong> <em>This article was originally published by {source}. '
        f'Read the original article <a href="{url}" target="_blank" rel="noopener noreferrer">here</a>.</em></p>'
    )

    keywords = ai_data.get("keywords", [])
    
    category = category_classifier.classify(content)
    
    # 4. Upload Image
    final_image_url = r2_uploader.upload_image(original_image, category) if original_image else ""
    
    # 5. Generate Slug
    slug = slug_generator.generate(seo_title)
    
    # 6. Save to Firestore
    doc_data = {
        "title": seo_title,
        "author": author,
        "imageUrl": final_image_url,
        "originalImage": original_image,
        "videoUrl": None,
        "category": category,
        "summary": summary,
        "content": content,
        "type": "news",
        "source": source,
        "sourceUrl": url,
        "seoSlug": slug,
        "keywords": keywords,
        "trendingTopics": article_meta.get("trend_matches", []),
        "automated": True,
        "publishedAutomatically": True,
        "isPromotion": False,
        "isWeeklyMagazine": False,
        "views": 0,
        # createdAt and updatedAt are handled by firebase_client
    }
    
    return bool(firebase_client.insert_news_document(doc_data))

def run_job():
    logger.info("Starting news fetching cycle...")
    articles = rss_fetcher.fetch_feeds()
    logger.info(f"Found {len(articles)} total articles from RSS feeds.")

    trends_snapshot = None
    trends_context = ""
    if Config.ENABLE_GOOGLE_TRENDS:
        trends_snapshot = google_trends.get_trending_snapshot()
        trends_context = google_trends.format_prompt_context(trends_snapshot)

        existing_links = {a.get("link") for a in articles if a.get("link")}
        added_from_trends = 0
        for t_art in trends_snapshot.get("rss_articles", []):
            if t_art.get("link") and t_art["link"] not in existing_links:
                articles.append(t_art)
                existing_links.add(t_art["link"])
                added_from_trends += 1
        if added_from_trends:
            logger.info(f"Added {added_from_trends} candidate articles from Google Trends RSS.")

    # 1. Filter out duplicates first
    new_articles = []
    for article in articles:
        norm_title = duplicate_checker.normalize_string(article["title"])
        if not duplicate_checker.is_duplicate(article["link"], norm_title):
            new_articles.append(article)
            
    logger.info(f"Found {len(new_articles)} new, non-duplicate articles.")
    
    if not new_articles:
        logger.info("No new articles to process. Finishing cycle.")
        return

    if trends_snapshot:
        new_articles = google_trends.score_articles_against_trends(new_articles, trends_snapshot)
        matched_count = sum(1 for a in new_articles if a.get("trend_score", 0) > 0)
        logger.info(f"Google Trends matched {matched_count} candidate articles.")
        
    # 2. Use AI to select ranked candidate stories (up to 8) so we still publish 3 if any source blocks scraping
    target_publish_count = 3
    selection_limit = min(8, len(new_articles))
    logger.info("Using AI to select the top 3 news stories...")
    top_indices = ai_writer.select_top_articles(new_articles, limit=selection_limit, trends_context=trends_context)
    top_articles = [new_articles[i] for i in top_indices]
    
    logger.info(f"Selected top {len(top_articles)} candidate articles (publishing up to {target_publish_count}).")
    
    # 3. Process the selected articles until target_publish_count succeed
    published_count = 0
    for article in top_articles:
        if published_count >= target_publish_count:
            break
        try:
            if process_single_article(article):
                published_count += 1
            # Sleep slightly to avoid rate limiting
            time.sleep(2)
        except Exception as e:
            logger.error(f"Unhandled error processing article {article.get('title')}: {e}")
            
    logger.info("Finished news fetching cycle.")

if __name__ == "__main__":
    from app.scheduler import start_scheduler
    start_scheduler()
