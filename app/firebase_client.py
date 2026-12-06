import firebase_admin
from firebase_admin import credentials, firestore
from app.config import Config
from app.utils import logger

class FirebaseClient:
    def __init__(self):
        self.db = None
        self._initialize()

    def _initialize(self):
        if not firebase_admin._apps:
            try:
                if Config.FIREBASE_SERVICE_ACCOUNT_BASE64:
                    import json
                    import base64
                    decoded_bytes = base64.b64decode(Config.FIREBASE_SERVICE_ACCOUNT_BASE64)
                    cred_dict = json.loads(decoded_bytes.decode('utf-8'))
                    cred = credentials.Certificate(cred_dict)
                elif Config.FIREBASE_SERVICE_ACCOUNT_JSON:
                    import json
                    cred_dict = json.loads(Config.FIREBASE_SERVICE_ACCOUNT_JSON)
                    cred = credentials.Certificate(cred_dict)
                else:
                    cred = credentials.Certificate(Config.FIREBASE_SERVICE_ACCOUNT)
                firebase_admin.initialize_app(cred)
                logger.info("Firebase Admin initialized successfully.")
            except Exception as e:
                logger.error(f"Failed to initialize Firebase Admin: {e}")
        
        try:
            self.db = firestore.client()
        except Exception as e:
            logger.error(f"Failed to initialize Firestore client: {e}")

    def insert_news_document(self, data: dict):
        if not self.db:
            logger.error("Firestore client is not initialized.")
            return False
        
        try:
            # Update data with server timestamp
            data["createdAt"] = firestore.SERVER_TIMESTAMP
            data["updatedAt"] = firestore.SERVER_TIMESTAMP
            
            collection_ref = self.db.collection('artifacts').document('default-app-id').collection('news')
            collection_ref.add(data)
            logger.info(f"Successfully inserted article into Firestore: {data.get('title')}")
            return True
        except Exception as e:
            logger.error(f"Failed to insert document into Firestore: {e}")
            return False

    @staticmethod
    def _normalize_key(text: str) -> str:
        import re
        return re.sub(r'[^a-z0-9]', '', (text or '').lower())

    def get_all_movies_index(self) -> dict:
        """Returns existing movies indexed by normalized title and tmdbId."""
        by_title = {}
        by_tmdb = {}
        if not self.db:
            logger.error("Firestore client is not initialized.")
            return {"by_title": by_title, "by_tmdb": by_tmdb}

        try:
            collection_ref = self.db.collection('artifacts').document('default-app-id').collection('movies')
            for doc in collection_ref.stream():
                data = doc.to_dict() or {}
                entry = {"id": doc.id, **data}
                norm = self._normalize_key(data.get("title", ""))
                if norm and norm not in by_title:
                    by_title[norm] = entry
                tmdb_id = data.get("tmdbId")
                if tmdb_id is not None:
                    by_tmdb[str(tmdb_id)] = entry
        except Exception as e:
            logger.error(f"Failed to load movies index from Firestore: {e}")

        return {"by_title": by_title, "by_tmdb": by_tmdb}

    def insert_movie_document(self, data: dict) -> str | None:
        if not self.db:
            logger.error("Firestore client is not initialized.")
            return None

        try:
            data["createdAt"] = firestore.SERVER_TIMESTAMP
            data["updatedAt"] = firestore.SERVER_TIMESTAMP
            collection_ref = self.db.collection('artifacts').document('default-app-id').collection('movies')
            _, doc_ref = collection_ref.add(data)
            logger.info(f"Successfully inserted movie into Firestore: {data.get('title')} ({doc_ref.id})")
            return doc_ref.id
        except Exception as e:
            logger.error(f"Failed to insert movie into Firestore ({data.get('title')}): {e}")
            return None

    def update_movie_document(self, doc_id: str, updates: dict) -> bool:
        if not self.db or not updates:
            return False

        try:
            updates["updatedAt"] = firestore.SERVER_TIMESTAMP
            doc_ref = self.db.collection('artifacts').document('default-app-id').collection('movies').document(doc_id)
            doc_ref.update(updates)
            logger.info(f"Successfully updated movie in Firestore: {doc_id} (fields: {', '.join(updates.keys())})")
            return True
        except Exception as e:
            logger.error(f"Failed to update movie {doc_id} in Firestore: {e}")
            return False

    def get_all_celebrities_index(self) -> dict:
        """Returns existing celebrities indexed by normalized name."""
        by_name = {}
        if not self.db:
            return by_name

        try:
            collection_ref = self.db.collection('artifacts').document('default-app-id').collection('celebrities')
            for doc in collection_ref.stream():
                data = doc.to_dict() or {}
                norm = self._normalize_key(data.get("name", ""))
                if norm and norm not in by_name:
                    by_name[norm] = {"id": doc.id, **data}
        except Exception as e:
            logger.error(f"Failed to load celebrities index from Firestore: {e}")

        return by_name

    def insert_celebrity_document(self, data: dict) -> str | None:
        if not self.db:
            return None

        try:
            data["createdAt"] = firestore.SERVER_TIMESTAMP
            data["updatedAt"] = firestore.SERVER_TIMESTAMP
            collection_ref = self.db.collection('artifacts').document('default-app-id').collection('celebrities')
            _, doc_ref = collection_ref.add(data)
            logger.info(f"Inserted celebrity into Firestore: {data.get('name')} ({doc_ref.id})")
            return doc_ref.id
        except Exception as e:
            logger.error(f"Failed to insert celebrity ({data.get('name')}): {e}")
            return None

firebase_client = FirebaseClient()
