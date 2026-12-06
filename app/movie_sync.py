from app.config import Config
from app.firebase_client import firebase_client
from app.movie_fetcher import movie_fetcher
from app.r2_uploader import r2_uploader
from app.utils import logger


def _merge_ott_links(existing_links: list, new_platforms: list, new_links: list) -> list:
    by_name = {}
    for link in existing_links or []:
        if isinstance(link, dict) and link.get("name"):
            by_name[link["name"]] = {"name": link["name"], "url": link.get("url") or ""}
    for link in new_links or []:
        if isinstance(link, dict) and link.get("name"):
            name = link["name"]
            if name not in by_name or (not by_name[name].get("url") and link.get("url")):
                by_name[name] = {"name": name, "url": link.get("url") or ""}
    for plat in new_platforms or []:
        if plat not in by_name:
            by_name[plat] = {"name": plat, "url": ""}
    return list(by_name.values())


class MovieSyncService:
    def _sync_cast(self, raw_cast: list[dict], celebrities_index: dict) -> list[dict]:
        synced = []
        for person in raw_cast or []:
            name = (person.get("name") or "").strip()
            if not name:
                continue
            role = (person.get("role") or "Actor").strip() or "Actor"
            norm = firebase_client._normalize_key(name)
            existing = celebrities_index.get(norm)

            if existing:
                synced.append({
                    "id": existing["id"],
                    "name": existing.get("name") or name,
                    "role": role,
                    "imageUrl": existing.get("imageUrl") or existing.get("image") or person.get("image_url") or "",
                })
                continue

            raw_img = person.get("image_url") or ""
            final_img = r2_uploader.upload_image(raw_img, "cast", folder_prefix="celebrities") if raw_img else ""
            celeb_doc = {
                "name": name,
                "role": "Actor",
                "description": "",
                "imageUrl": final_img,
                "automated": True,
            }
            celeb_id = firebase_client.insert_celebrity_document(celeb_doc)
            if celeb_id:
                celebrities_index[norm] = {"id": celeb_id, **celeb_doc}
                synced.append({
                    "id": celeb_id,
                    "name": name,
                    "role": role,
                    "imageUrl": final_img,
                })
        return synced

    def run(self):
        if not Config.ENABLE_MOVIE_SYNC:
            logger.info("Movie sync disabled via ENABLE_MOVIE_SYNC=false.")
            return

        logger.info("Starting movie database sync cycle...")
        movies_index = firebase_client.get_all_movies_index()
        celebrities_index = firebase_client.get_all_celebrities_index()

        candidates = movie_fetcher.fetch_movies(existing_movies=movies_index)
        logger.info(f"Fetched {len(candidates)} movie candidates for insert/update check.")

        inserted_count = 0
        updated_count = 0

        for movie in candidates:
            title = movie["title"]
            norm = firebase_client._normalize_key(title)
            tmdb_id = movie.get("tmdbId")

            existing = None
            if tmdb_id:
                existing = movies_index["by_tmdb"].get(str(tmdb_id))
            if not existing:
                existing = movies_index["by_title"].get(norm)

            primary_industry = (movie.get("industry") or ["Hollywood"])[0]

            if not existing:
                raw_poster = movie.get("poster_url") or ""
                poster_url = (
                    r2_uploader.upload_image(raw_poster, primary_industry, folder_prefix="movies")
                    if raw_poster
                    else ""
                )
                cast_docs = self._sync_cast(movie.get("cast", []), celebrities_index)

                doc_data = {
                    "title": title,
                    "genre": movie.get("genre") or "Drama",
                    "industry": movie.get("industry") or [primary_industry],
                    "releaseDate": movie["releaseDate"],
                    "description": movie.get("description") or "",
                    "posterUrl": poster_url,
                    "trailerUrl": movie.get("trailerUrl") or "",
                    "languageTrailers": movie.get("languageTrailers") or [],
                    "boxOffice": movie.get("boxOffice") or "",
                    "ottPlatforms": movie.get("ottPlatforms") or [],
                    "ottLinks": movie.get("ottLinks") or [],
                    "cast": cast_docs,
                    "scheduledPublish": None,
                    "isTopBoxOffice": bool(movie.get("isTopBoxOffice", False)),
                    "isPopular": bool(movie.get("isPopular", False)),
                    "ottPublished": bool(movie.get("ottPublished", False)),
                    "automated": True,
                    "tmdbId": tmdb_id,
                    "sourceUrl": movie.get("sourceUrl") or "",
                }
                new_id = firebase_client.insert_movie_document(doc_data)
                if new_id:
                    inserted_count += 1
                    entry = {"id": new_id, **doc_data}
                    movies_index["by_title"][norm] = entry
                    if tmdb_id:
                        movies_index["by_tmdb"][str(tmdb_id)] = entry
                continue

            # Existing movie: enrich missing fields or refresh dynamic metadata (OTT, box office, trailer)
            updates = {}

            if not existing.get("posterUrl") and movie.get("poster_url"):
                updates["posterUrl"] = r2_uploader.upload_image(
                    movie["poster_url"], primary_industry, folder_prefix="movies"
                )
            if not existing.get("description") and movie.get("description"):
                updates["description"] = movie["description"]
            if not existing.get("genre") and movie.get("genre"):
                updates["genre"] = movie["genre"]
            if not existing.get("trailerUrl") and movie.get("trailerUrl"):
                updates["trailerUrl"] = movie["trailerUrl"]
            if not existing.get("languageTrailers") and movie.get("languageTrailers"):
                updates["languageTrailers"] = movie["languageTrailers"]
            if not existing.get("tmdbId") and tmdb_id:
                updates["tmdbId"] = tmdb_id
            if not existing.get("cast") and movie.get("cast"):
                synced_cast = self._sync_cast(movie["cast"], celebrities_index)
                if synced_cast:
                    updates["cast"] = synced_cast

            if movie.get("boxOffice") and movie["boxOffice"] != existing.get("boxOffice"):
                updates["boxOffice"] = movie["boxOffice"]
                if movie.get("isTopBoxOffice"):
                    updates["isTopBoxOffice"] = True

            existing_ott = existing.get("ottPlatforms") or []
            new_ott = movie.get("ottPlatforms") or []
            merged_ott = list(dict.fromkeys(list(existing_ott) + list(new_ott)))
            if merged_ott != list(existing_ott) and merged_ott:
                updates["ottPlatforms"] = merged_ott
                updates["ottPublished"] = True
                updates["ottLinks"] = _merge_ott_links(
                    existing.get("ottLinks") or [],
                    merged_ott,
                    movie.get("ottLinks") or [],
                )

            if movie.get("isPopular") and not existing.get("isPopular"):
                updates["isPopular"] = True

            if updates:
                if firebase_client.update_movie_document(existing["id"], updates):
                    updated_count += 1

        logger.info(
            f"Finished movie database sync cycle: {inserted_count} inserted, {updated_count} updated."
        )


movie_sync_service = MovieSyncService()


def run_movie_sync():
    movie_sync_service.run()
