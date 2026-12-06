import json
import requests
from bs4 import BeautifulSoup
from newspaper import Article, Config as NewspaperConfig
from app.utils import logger

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

class ArticleParser:
    @staticmethod
    def parse(url: str) -> dict:
        """
        Parses an article using newspaper3k, with a BS4 fallback.
        Returns a dict containing text, top_image, authors, and publish_date.
        """
        result = {
            "text": "",
            "top_image": "",
            "authors": [],
            "publish_date": None,
            "success": False
        }
        
        try:
            # Attempt newspaper3k first with browser User-Agent
            np_config = NewspaperConfig()
            np_config.browser_user_agent = BROWSER_UA
            np_config.request_timeout = 12
            article = Article(url, config=np_config, keep_article_html=False)
            article.download()
            article.parse()
            
            if len(article.text.strip()) > 100:
                result["text"] = article.text.strip()
                result["top_image"] = article.top_image
                result["authors"] = article.authors
                result["publish_date"] = article.publish_date
                result["success"] = True
                return result
            else:
                logger.warning(f"newspaper3k extracted very little text for {url}. Falling back to BS4.")
        except Exception as e:
            logger.warning(f"newspaper3k failed for {url}: {e}. Falling back to BS4.")

        # Fallback to BeautifulSoup
        try:
            headers = {
                "User-Agent": BROWSER_UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.google.com/",
            }
            response = requests.get(url, headers=headers, timeout=12)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.content, 'html.parser')

            # Extract JSON-LD articleBody if available before stripping scripts
            ld_text = ""
            for script_el in soup.find_all("script", type="application/ld+json"):
                try:
                    raw_json = script_el.string or ""
                    data = json.loads(raw_json)
                    items = data if isinstance(data, list) else [data]
                    for item in items:
                        if isinstance(item, dict) and item.get("articleBody"):
                            ld_text = str(item["articleBody"]).strip()
                            break
                    if ld_text:
                        break
                except Exception:
                    continue
            
            # Remove scripts and styles
            for script in soup(["script", "style", "noscript", "header", "footer", "nav"]):
                script.decompose()
                
            # Try to find article body
            paragraphs = soup.find_all('p')
            text = '\n'.join([p.get_text(strip=True) for p in paragraphs if len(p.get_text(strip=True)) > 20])
            if len(ld_text) > len(text):
                text = ld_text
            
            if len(text) > 100:
                result["text"] = text
                
                # Attempt to find an og:image
                og_image = soup.find('meta', property='og:image')
                if og_image and og_image.get('content'):
                    result["top_image"] = og_image['content']
                
                result["success"] = True
            else:
                logger.warning(f"BS4 also failed to extract meaningful text for {url}.")
                
        except Exception as e:
            logger.error(f"BS4 parsing failed for {url}: {e}")
            
        return result

article_parser = ArticleParser()
