import json
from openai import OpenAI
from app.config import Config
from app.utils import logger

class AIWriter:
    def __init__(self):
        self.client = OpenAI(
            base_url=Config.NVIDIA_API_BASE,
            api_key=Config.NVIDIA_API_KEY
        )
        self.model = Config.MODEL_NAME

    def rewrite_article(self, original_title: str, original_text: str, trending_keywords: list | None = None) -> dict:
        """
        Rewrites the article, generates a summary, an SEO title, and keywords.
        Expects a JSON response from the model.
        """
        system_prompt = (
            "You are a professional news editor. Your task is to rewrite the provided news article to be highly engaging, "
            "objective, and grammatically perfect. Avoid plagiarism by fully rewriting the content. Do not hallucinate or add fake information. "
            "Return the output as a strictly valid JSON object with the following keys:\n"
            "- \"seo_title\": A clickworthy, highly SEO-optimized title (max 60 characters).\n"
            "- \"summary\": A concise summary of the article (1-2 sentences).\n"
            "- \"content\": The full, rewritten article formatted in clean semantic HTML (use <h2>, <h3>, <p>, <strong>, <ul>, and <li> tags; do NOT mix Markdown syntax like **bold** or ###).\n"
            "- \"keywords\": A list of 3-5 relevant keywords.\n"
            "CRITICAL: You must ensure all quotes inside string values are properly escaped (e.g. \\\") so the JSON is completely valid. "
            "Do not include Markdown blocks like ```json in your response. Just the raw JSON object."
        )

        trends_hint = ""
        if trending_keywords:
            trends_hint = f"\nTrending Google Search Topics (use naturally for SEO only if factual and relevant): {', '.join(trending_keywords)}"

        user_prompt = f"Original Title: {original_title}{trends_hint}\n\nOriginal Text:\n{original_text[:4000]}" # Limit text to avoid token limits

        for attempt in range(2):
            try:
                completion = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt}
                    ],
                    temperature=0.2,
                    top_p=0.7,
                    max_tokens=1500,
                    response_format={"type": "json_object"},
                    stream=False
                )
                
                response_content = (completion.choices[0].message.content or "").strip()

                # Clean up the response if it contains markdown formatting
                if response_content.startswith("```json"):
                    response_content = response_content[7:]
                elif response_content.startswith("```"):
                    response_content = response_content[3:]
                if response_content.endswith("```"):
                    response_content = response_content[:-3]
                response_content = response_content.strip()
                    
                result = json.loads(response_content)
                return {
                    "success": True,
                    "data": result
                }
                
            except json.JSONDecodeError as e:
                logger.warning(f"Failed to parse JSON from AI response on attempt {attempt + 1}: {e}")
                logger.debug(f"Raw AI response: {response_content}")
                if attempt == 1:
                    return {"success": False, "error": "Invalid JSON response"}
            except Exception as e:
                logger.error(f"AI rewriting failed: {e}")
                return {"success": False, "error": str(e)}

    def select_top_articles(self, articles: list, limit: int = 3, trends_context: str = "") -> list:
        """
        Uses AI to select the top `limit` most important/breaking news articles from a list.
        Expects a list of dictionaries with 'title' and 'source'.
        Returns the indices of the selected articles.
        """
        if len(articles) <= limit:
            return list(range(len(articles)))

        candidates = articles[:50]
        articles_text = ""
        for i, article in enumerate(candidates):
            trend_badge = ""
            if article.get("trend_matches"):
                windows = "+".join(article.get("trend_windows") or []) or "rss"
                trend_badge = f" [TRENDS MATCH ({windows}): {', '.join(article['trend_matches'][:2])}]"
            elif article.get("from_google_trends"):
                trend_badge = f" [GOOGLE TRENDS NEWS: {article.get('trend_origin_topic', '')}]"
            articles_text += f"[{i}] {article['title']} (Source: {article['source']}){trend_badge}\n"

        system_prompt = (
            "You are a senior news editor. Your job is to select the most important, trending, and breaking news stories from a list of articles. "
            "Strongly prioritize stories that match live Google Trends — especially COMMON HOT TOPICS trending across both the past 4 hours and 24 hours, as well as high-volume 4h/24h topics. "
            f"Select exactly {limit} distinct articles covering different news events (do not pick multiple articles about the same story). "
            "Return your selection as a strictly valid JSON object with a single key 'selected_indices' "
            "which contains an array of the integer indices of your chosen articles. "
            "Do not include Markdown blocks like ```json in your response. Just the raw JSON object."
        )

        trends_block = f"\n\nLive Google Trends Context (4h & 24h):\n{trends_context}\n" if trends_context else ""
        user_prompt = (
            f"Please select the top {limit} most important and trending news articles from the following list:{trends_block}\n"
            f"Candidate Articles:\n{articles_text}"
        )

        for attempt in range(2):
            try:
                completion = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt}
                    ],
                    temperature=0.1,
                    max_tokens=200,
                    response_format={"type": "json_object"},
                    stream=False
                )
                
                response_content = (completion.choices[0].message.content or "").strip()
                if response_content.startswith("```json"):
                    response_content = response_content[7:]
                elif response_content.startswith("```"):
                    response_content = response_content[3:]
                if response_content.endswith("```"):
                    response_content = response_content[:-3]
                response_content = response_content.strip()
                    
                result = json.loads(response_content)
                indices = result.get("selected_indices", [])
                
                if isinstance(indices, list) and len(indices) > 0:
                    valid_indices = [idx for idx in indices if isinstance(idx, int) and 0 <= idx < len(candidates)]
                    if valid_indices:
                        return valid_indices[:limit]
                
                raise ValueError("AI returned invalid indices structure")
                
            except Exception as e:
                logger.warning(f"Failed to parse AI top selection on attempt {attempt + 1}: {e}")
                
        # Fallback if AI fails: just take the first `limit`
        logger.error("AI top selection failed. Falling back to first few articles.")
        return list(range(min(limit, len(articles))))

    def enrich_movie_metadata(
        self,
        title: str,
        primary_industry: str,
        raw_description: str = "",
        existing_genre: str = "",
    ) -> dict:
        """
        Normalizes movie genre, Pan India flag, and concise synopsis when structured APIs
        (like Wikipedia fallback) omit genre tags.
        """
        if not Config.NVIDIA_API_KEY:
            return {
                "genre": existing_genre or "Drama",
                "is_pan_india": False,
                "description": raw_description,
            }

        system_prompt = (
            "You are a film database curator. Based ONLY on the provided movie title, industry, and synopsis, "
            "return a strictly valid JSON object with:\n"
            '- "genre": Comma-separated 1 to 3 genres (e.g. "Action, Drama, Thriller").\n'
            '- "is_pan_india": Boolean true ONLY if it is an Indian film widely known as a multi-language Pan-India theatrical release; otherwise false.\n'
            '- "description": Clean 2-4 sentence synopsis based strictly on the provided text without hallucinating.\n'
            "Do not include Markdown blocks like ```json."
        )
        user_prompt = (
            f"Title: {title}\n"
            f"Primary Industry: {primary_industry}\n"
            f"Existing Genre: {existing_genre or 'Unknown'}\n"
            f"Synopsis:\n{(raw_description or '')[:2000]}"
        )

        try:
            completion = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.1,
                max_tokens=400,
                response_format={"type": "json_object"},
                stream=False,
            )
            response_content = (completion.choices[0].message.content or "").strip()
            if response_content.startswith("```json"):
                response_content = response_content[7:]
            elif response_content.startswith("```"):
                response_content = response_content[3:]
            if response_content.endswith("```"):
                response_content = response_content[:-3]
            parsed = json.loads(response_content.strip())
            return {
                "genre": (existing_genre or parsed.get("genre") or "Drama").strip(),
                "is_pan_india": bool(parsed.get("is_pan_india", False)),
                "description": (raw_description or parsed.get("description") or "").strip(),
            }
        except Exception as e:
            logger.warning(f"Movie metadata AI enrichment failed for '{title}': {e}")
            return {
                "genre": existing_genre or "Drama",
                "is_pan_india": False,
                "description": raw_description,
            }

ai_writer = AIWriter()
