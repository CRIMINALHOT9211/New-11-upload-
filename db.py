import os
import time
from datetime import datetime, timedelta
from typing import Optional, Dict, List, Union, Any
from modules.vars import *
import colorama
from colorama import Fore, Style
from typing_extensions import Literal
import sqlite3
import threading

import json
import os
import re
import sqlite3
import threading
import uuid
from datetime import datetime
from typing import Any, Optional


def _encode_value(value):
    if isinstance(value, datetime):
        return {"__prime_datetime__": value.isoformat()}
    raise TypeError(f"Unsupported value: {type(value).__name__}")


def _decode_value(value):
    if isinstance(value, dict) and set(value) == {"__prime_datetime__"}:
        try:
            return datetime.fromisoformat(value["__prime_datetime__"])
        except Exception:
            return value["__prime_datetime__"]
    return value


def _loads(payload):
    return json.loads(payload, object_hook=lambda obj: _decode_value(obj))


def _matches(document, query):
    for key, expected in (query or {}).items():
        actual = document.get(key)
        if key == "_id":
            actual = document.get("_id")
        if isinstance(expected, dict):
            for operator, operand in expected.items():
                if operator == "$exists":
                    if (key in document) != bool(operand):
                        return False
                elif operator == "$lt":
                    if actual is None or not actual < operand:
                        return False
                elif operator == "$nin":
                    if actual in operand:
                        return False
                elif operator == "$in":
                    if actual not in operand:
                        return False
                elif operator == "$ne":
                    if actual == operand:
                        return False
                else:
                    raise ValueError(f"Unsupported SQLite query operator: {operator}")
        elif actual != expected:
            return False
    return True


class _UpdateResult:
    def __init__(self, modified_count=0, upserted_id=None):
        self.modified_count = modified_count
        self.upserted_id = upserted_id


class _DeleteResult:
    def __init__(self, deleted_count=0):
        self.deleted_count = deleted_count


class _SQLiteCollection:
    def __init__(self, database, name):
        self.database = database
        self.name = name

    def _all(self):
        rows = self.database.connection.execute(
            "SELECT id, payload FROM prime_documents WHERE collection = ? ORDER BY id",
            (self.name,),
        ).fetchall()
        result = []
        for row_id, payload in rows:
            item = _loads(payload)
            item["_id"] = row_id
            result.append(item)
        return result

    @staticmethod
    def _project(document, projection):
        if not projection:
            return document
        included = [key for key, value in projection.items() if value and key != "_id"]
        if included:
            result = {key: document[key] for key in included if key in document}
            if projection.get("_id", 1) and "_id" in document:
                result["_id"] = document["_id"]
            return result
        result = dict(document)
        for key, value in projection.items():
            if not value:
                result.pop(key, None)
        return result

    def find_one(self, query=None, projection=None):
        for document in self._all():
            if _matches(document, query or {}):
                return self._project(document, projection)
        return None

    def find(self, query=None, projection=None):
        return [self._project(document, projection) for document in self._all()
                if _matches(document, query or {})]

    def _save(self, row_id, document):
        stored = dict(document)
        stored.pop("_id", None)
        payload = json.dumps(stored, ensure_ascii=False, default=_encode_value)
        self.database.connection.execute(
            "UPDATE prime_documents SET payload = ? WHERE collection = ? AND id = ?",
            (payload, self.name, row_id),
        )

    def _insert(self, document):
        stored = dict(document)
        stored.pop("_id", None)
        payload = json.dumps(stored, ensure_ascii=False, default=_encode_value)
        cursor = self.database.connection.execute(
            "INSERT INTO prime_documents(collection, payload) VALUES (?, ?)",
            (self.name, payload),
        )
        return cursor.lastrowid

    def update_one(self, query, update, upsert=False):
        for document in self._all():
            if _matches(document, query or {}):
                original = dict(document)
                self._apply_update(document, update, inserting=False)
                self._save(document["_id"], document)
                self.database.connection.commit()
                return _UpdateResult(int(document != original))
        if not upsert:
            return _UpdateResult()
        seed = {key: value for key, value in (query or {}).items()
                if not (isinstance(value, dict) and any(str(k).startswith("$") for k in value))}
        self._apply_update(seed, update, inserting=True)
        row_id = self._insert(seed)
        self.database.connection.commit()
        return _UpdateResult(0, row_id)

    def update_many(self, query, update):
        modified = 0
        for document in self._all():
            if _matches(document, query or {}):
                original = dict(document)
                self._apply_update(document, update, inserting=False)
                if document != original:
                    self._save(document["_id"], document)
                    modified += 1
        self.database.connection.commit()
        return _UpdateResult(modified)

    @staticmethod
    def _apply_update(document, update, inserting=False):
        if any(str(key).startswith("$") for key in (update or {})):
            for key, values in (update or {}).items():
                if key == "$set":
                    document.update(values)
                elif key == "$setOnInsert" and inserting:
                    for field, value in values.items():
                        document.setdefault(field, value)
                else:
                    raise ValueError(f"Unsupported SQLite update operator: {key}")
        else:
            keep_id = document.get("_id")
            document.clear()
            document.update(update or {})
            if keep_id is not None:
                document["_id"] = keep_id

    def replace_one(self, query, replacement, upsert=False):
        for document in self._all():
            if _matches(document, query or {}):
                replacement = dict(replacement)
                replacement["_id"] = document["_id"]
                self._save(document["_id"], replacement)
                self.database.connection.commit()
                return _UpdateResult(1)
        if upsert:
            row_id = self._insert(replacement)
            self.database.connection.commit()
            return _UpdateResult(0, row_id)
        return _UpdateResult()

    def delete_one(self, query):
        for document in self._all():
            if _matches(document, query or {}):
                self.database.connection.execute(
                    "DELETE FROM prime_documents WHERE collection = ? AND id = ?",
                    (self.name, document["_id"]),
                )
                self.database.connection.commit()
                return _DeleteResult(1)
        return _DeleteResult()

    def delete_many(self, query):
        ids = [document["_id"] for document in self._all() if _matches(document, query or {})]
        if ids:
            self.database.connection.executemany(
                "DELETE FROM prime_documents WHERE collection = ? AND id = ?",
                [(self.name, row_id) for row_id in ids],
            )
            self.database.connection.commit()
        return _DeleteResult(len(ids))

    def distinct(self, field):
        values = []
        for document in self._all():
            value = document.get(field)
            if value not in values:
                values.append(value)
        return values

    def create_index(self, keys, unique=False, name=None, **kwargs):
        # SQLite JSON indexes retain the useful lookup/uniqueness behavior.
        fields = [item[0] for item in keys] if isinstance(keys, list) else [keys]
        safe_name = re.sub(r"[^A-Za-z0-9_]", "_", name or f"idx_{self.name}_{'_'.join(fields)}")
        expressions = [f"json_extract(payload, '$.{field}')" for field in fields]
        unique_sql = "UNIQUE " if unique else ""
        try:
            self.database.connection.execute(
                f"CREATE {unique_sql}INDEX IF NOT EXISTS {safe_name} "
                f"ON prime_documents(collection, {', '.join(expressions)})"
            )
            self.database.connection.commit()
        except sqlite3.IntegrityError:
            # Existing duplicate records should not prevent the bot from starting.
            pass
        ttl_seconds = kwargs.get("expireAfterSeconds")
        if ttl_seconds is not None:
            self.database.ttl_indexes.append((self.name, fields[0], int(ttl_seconds)))
        return safe_name


class _SQLiteDatabase:
    def __init__(self, connection):
        self.connection = connection
        self._collections = {}
        self.ttl_indexes = []

    def purge_expired(self):
        """Apply Mongo-style TTL index expiry using SQLite document timestamps."""
        now = datetime.now()
        for collection_name, field, ttl_seconds in self.ttl_indexes:
            cutoff = now - __import__("datetime").timedelta(seconds=ttl_seconds)
            collection = self[collection_name]
            expired_ids = []
            for document in collection._all():
                value = document.get(field)
                if isinstance(value, datetime) and value < cutoff:
                    expired_ids.append(document["_id"])
            if expired_ids:
                self.connection.executemany(
                    "DELETE FROM prime_documents WHERE collection = ? AND id = ?",
                    [(collection_name, row_id) for row_id in expired_ids],
                )
        self.connection.commit()

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = _SQLiteCollection(self, name)
        return self._collections[name]

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self[name]


class Database:
    def __init__(self, max_retries: int = 3, retry_delay: float = 2.0):
        """Initialize the local SQLite database."""
        self._print_startup_message()
        self.client = None
        self.db = None
        self.users = None
        self.settings = None
        self._lock = threading.RLock()
        self._connect_with_retry(max_retries, retry_delay)

    def _connect_with_retry(self, max_retries: int, retry_delay: float):
        """Open SQLite with retry handling and WAL enabled for host stability."""
        db_path = os.environ.get(
            "SQLITE_DB_PATH",
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "prime_uploader.db"),
        )
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        for attempt in range(1, max_retries + 1):
            try:
                print(f"{Fore.YELLOW}⌛ Attempt {attempt}/{max_retries}: Opening SQLite database...{Style.RESET_ALL}")
                self.client = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
                self.client.row_factory = sqlite3.Row
                self.client.execute("PRAGMA journal_mode=WAL")
                self.client.execute("PRAGMA synchronous=NORMAL")
                self.client.execute("PRAGMA foreign_keys=ON")
                self.client.execute("""
                    CREATE TABLE IF NOT EXISTS prime_documents (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        collection TEXT NOT NULL,
                        payload TEXT NOT NULL
                    )
                """)
                self.client.execute("CREATE INDEX IF NOT EXISTS idx_prime_documents_collection ON prime_documents(collection)")
                self.client.commit()
                self.db = _SQLiteDatabase(self.client)
                self.users = self.db['users']
                self.settings = self.db['user_settings']
                print(f"{Fore.GREEN}✓ SQLite Connected Successfully! ({db_path}){Style.RESET_ALL}")
                self._initialize_database()
                return
            except Exception as e:
                print(f"{Fore.RED}✕ SQLite connection attempt {attempt} failed: {str(e)}{Style.RESET_ALL}")
                if self.client:
                    try:
                        self.client.close()
                    except Exception:
                        pass
                if attempt < max_retries:
                    time.sleep(retry_delay)
                else:
                    raise ConnectionError(f"Failed to initialize SQLite after {max_retries} attempts") from e

    def _print_startup_message(self):
        """Print formatted startup message"""
        print(f"\n{Fore.CYAN}{'='*50}")
        print(f"{Fore.CYAN}🚀 PRIME GHOST UPLOADER - SQLite Database Initialization")
        print(f"{'='*50}{Style.RESET_ALL}\n")

    def _initialize_database(self):
        """Initialize database indexes and perform migrations"""
        print(f"{Fore.YELLOW}⌛ Setting up database...{Style.RESET_ALL}")
        
        try:
            # Create indexes with error handling
            self._create_indexes()
            print(f"{Fore.GREEN}✓ Database indexes created!{Style.RESET_ALL}")
            
            # Run migrations
            self._migrate_existing_users()
            self.db.purge_expired()
            
            print(f"{Fore.GREEN}✓ Database initialization complete!{Style.RESET_ALL}\n")
        except Exception as e:
            print(f"{Fore.RED}⚠ Database initialization error: {str(e)}{Style.RESET_ALL}")
            raise

    def _create_indexes(self):
        """Create necessary indexes with error handling"""
        index_results = []
        
        try:
            # Compound index for users collection
            self.users.create_index(
                [("bot_username", 1), ("user_id", 1)], 
                unique=True,
                name="user_identity"
            )
            index_results.append("users compound index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create users compound index: {str(e)}{Style.RESET_ALL}")

        try:
            # Single field index for settings
            self.settings.create_index(
                [("user_id", 1)],
                unique=True,
                name="user_settings"
            )
            index_results.append("settings index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create settings index: {str(e)}{Style.RESET_ALL}")

        try:
            # TTL index for expiry dates
            self.users.create_index(
                "expiry_date",
                name="user_expiry",
                expireAfterSeconds=0  # Documents will be deleted at expiry_date
            )
            index_results.append("expiry TTL index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create expiry index: {str(e)}{Style.RESET_ALL}")
            
        # ✅ NEW INDEXES FOR TOPIC THREADS
        try:
            # Compound index for topic_threads collection
            self.db.topic_threads.create_index(
                [("bot_username", 1), ("channel_id", 1), ("topic_name", 1)], 
                unique=True,
                name="topic_identity"
            )
            index_results.append("topic_threads compound index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create topic_threads index: {str(e)}{Style.RESET_ALL}")

        try:
            # TTL index for old topics (auto-delete after 30 days)
            self.db.topic_threads.create_index(
                "last_used",
                name="topic_last_used",
                expireAfterSeconds=60*60*24*30  # 30 days
            )
            index_results.append("topic TTL index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create topic TTL index: {str(e)}{Style.RESET_ALL}")

        try:
            # Identity index for resumable index-session storage
            self.db.index_sessions.create_index(
                [("bot_username", 1), ("channel_id", 1), ("batch_name", 1), ("source_key", 1)],
                unique=True,
                name="index_session_identity"
            )
            index_results.append("index_sessions compound index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create index_sessions identity index: {str(e)}{Style.RESET_ALL}")

        try:
            # Keep stale incomplete sessions trimmed automatically
            self.db.index_sessions.create_index(
                "last_updated",
                name="index_session_last_updated",
                expireAfterSeconds=60 * 60 * 24 * 14  # 14 days
            )
            index_results.append("index_sessions TTL index")
        except Exception as e:
            print(f"{Fore.YELLOW}⚠ Could not create index_sessions TTL index: {str(e)}{Style.RESET_ALL}")
            
        return index_results

    def _migrate_existing_users(self):
        """Migrate existing users to new schema if needed"""
        try:
            update_result = self.users.update_many(
                {"bot_username": {"$exists": False}},
                {"$set": {"bot_username": "Primedrbot"}}
            )
            
            if update_result.modified_count > 0:
                print(f"{Fore.YELLOW}⚠ Migrated {update_result.modified_count} users to new schema{Style.RESET_ALL}")
        except Exception as e:
            print(f"{Fore.RED}⚠ Could not migrate users: {str(e)}{Style.RESET_ALL}")

    def get_user(self, user_id: int, bot_username: str = "Primedrbot") -> Optional[dict]:
        """
        Retrieve a user document
        
        Args:
            user_id: Telegram user ID
            bot_username: Bot username (default: "Primedrbot")
            
        Returns:
            User document or None if not found
        """
        try:
            return self.users.find_one({
                "user_id": user_id,
                "bot_username": bot_username
            })
        except Exception as e:
            print(f"{Fore.RED}Error getting user {user_id}: {str(e)}{Style.RESET_ALL}")
            return None

    def is_user_authorized(self, user_id: int, bot_username: str = "Primedrbot") -> bool:
        """
        Check if user is authorized (admin or has valid subscription)
        
        Args:
            user_id: Telegram user ID
            bot_username: Bot username
            
        Returns:
            True if authorized, False otherwise
        """
        try:
            # First check if user is admin/owner
            if user_id == OWNER_ID or user_id in ADMINS:
                return True
                
            # Then check subscription status
            user = self.get_user(user_id, bot_username)
            if not user:
                return False
                
            expiry = user.get('expiry_date')
            if not expiry:
                return False
                
            # Handle string expiry dates (backward compatibility)
            if isinstance(expiry, str):
                expiry = datetime.strptime(expiry, "%Y-%m-%d %H:%M:%S")
                
            return expiry > datetime.now()
            
        except Exception as e:
            print(f"{Fore.RED}Authorization error for {user_id}: {str(e)}{Style.RESET_ALL}")
            return False

    def add_user(self, user_id: int, name: str, days: int, 
                bot_username: str = "Primedrbot") -> tuple[bool, Optional[datetime]]:
        """
        Add or update a user in the database
        
        Args:
            user_id: Telegram user ID
            name: User's display name
            days: Subscription duration in days
            bot_username: Bot username
            
        Returns:
            Tuple of (success, expiry_date)
        """
        try:
            expiry_date = datetime.now() + timedelta(days=days)
            update_result = self.users.update_one(
                {"user_id": user_id, "bot_username": bot_username},
                {"$set": {
                    "name": name,
                    "expiry_date": expiry_date,
                    "added_date": datetime.now(),
                    "last_updated": datetime.now()
                }},
                upsert=True
            )
            
            if update_result.upserted_id or update_result.modified_count > 0:
                return True, expiry_date
            return False, None
            
        except Exception as e:
            print(f"{Fore.RED}Add user error for {user_id}: {str(e)}{Style.RESET_ALL}")
            return False, None

    def remove_user(self, user_id: int, bot_username: str = "Primedrbot") -> bool:
        """
        Remove a user from the database
        
        Args:
            user_id: Telegram user ID
            bot_username: Bot username
            
        Returns:
            True if user was deleted, False otherwise
        """
        try:
            result = self.users.delete_one({
                "user_id": user_id,
                "bot_username": bot_username
            })
            return result.deleted_count > 0
        except Exception as e:
            print(f"{Fore.RED}Remove user error for {user_id}: {str(e)}{Style.RESET_ALL}")
            return False

    def list_users(self, bot_username: str = "Primedrbot") -> List[dict]:
        """
        List all users for a specific bot
        
        Args:
            bot_username: Bot username to filter by
            
        Returns:
            List of user documents
        """
        try:
            return list(self.users.find(
                {"bot_username": bot_username},
                {"_id": 0, "name": 1, "user_id": 1, "expiry_date": 1}
            ))
        except Exception as e:
            print(f"{Fore.RED}List users error: {str(e)}{Style.RESET_ALL}")
            return []

    def is_admin(self, user_id: int) -> bool:
        """
        Check if user is admin or owner
        
        Args:
            user_id: Telegram user ID
            
        Returns:
            True if admin/owner, False otherwise
        """
        try:
            is_admin = user_id == OWNER_ID or user_id in ADMINS
            if is_admin:
                print(f"{Fore.GREEN}✓ Admin/Owner {user_id} verified{Style.RESET_ALL}")
            return is_admin
        except Exception as e:
            print(f"{Fore.RED}Admin check error: {str(e)}{Style.RESET_ALL}")
            return False

    def get_log_channel(self, bot_username: str):
        """Get the log channel ID for a specific bot"""
        try:
            settings = self.db.bot_settings.find_one({"bot_username": bot_username})
            if settings and 'log_channel' in settings:
                return settings['log_channel']
            return None
        except Exception as e:
            print(f"Error getting log channel: {str(e)}")
            return None

    def set_log_channel(self, bot_username: str, channel_id: int):
        """Set the log channel ID for a specific bot"""
        try:
            self.db.bot_settings.update_one(
                {"bot_username": bot_username},
                {"$set": {"log_channel": channel_id}},
                upsert=True
            )
            return True
        except Exception as e:
            print(f"Error setting log channel: {str(e)}")
            return False
            
    def list_bot_usernames(self) -> List[str]:
        """
        Get distinct bot usernames from users collection
        
        Returns:
            List of bot usernames
        """
        try:
            usernames = self.users.distinct("bot_username")
            return usernames if usernames else ["Primedrbot"]
        except Exception as e:
            print(f"{Fore.RED}List bot usernames error: {str(e)}{Style.RESET_ALL}")
            return ["Primedrbot"]

    async def cleanup_expired_users(self, bot) -> int:
        """
        Clean up expired users and notify them
        
        Args:
            bot: Telegram bot instance
            
        Returns:
            Number of users removed
        """
        try:
            current_time = datetime.now()
            expired_users = self.users.find({
                "expiry_date": {"$lt": current_time},
                "user_id": {"$nin": [OWNER_ID] + ADMINS}
            })

            removed_count = 0
            for user in expired_users:
                try:
                    # Notify user
                    await bot.send_message(
                        user["user_id"],
                        f"**⚠️ Your subscription has expired!**\n\n"
                        f"• Name: {user['name']}\n"
                        f"• Expired on: {user['expiry_date'].strftime('%d-%m-%Y')}\n\n"
                        f"Contact admin to renew your subscription."
                    )
                    
                    # Remove user
                    self.users.delete_one({"_id": user["_id"]})
                    removed_count += 1

                    # Log to admins
                    log_msg = (
                        f"**🚫 Removed Expired User**\n\n"
                        f"• Name: {user['name']}\n"
                        f"• ID: {user['user_id']}\n"
                        f"• Expired on: {user['expiry_date'].strftime('%d-%m-%Y')}"
                    )
                    for admin in ADMINS + [OWNER_ID]:
                        try:
                            await bot.send_message(admin, log_msg)
                        except:
                            continue

                except Exception as e:
                    print(f"{Fore.YELLOW}Error processing user {user['user_id']}: {str(e)}{Style.RESET_ALL}")
                    continue

            return removed_count

        except Exception as e:
            print(f"{Fore.RED}Cleanup error: {str(e)}{Style.RESET_ALL}")
            return 0

    def get_user_expiry_info(self, user_id: int, bot_username: str = "Primedrbot") -> Optional[dict]:
        """
        Get user's subscription expiry information
        
        Args:
            user_id: Telegram user ID
            bot_username: Bot username
            
        Returns:
            Dictionary with expiry info or None if not found
        """
        try:
            user = self.get_user(user_id, bot_username)
            if not user:
                return None

            expiry = user.get('expiry_date')
            if not expiry:
                return None

            if isinstance(expiry, str):
                expiry = datetime.strptime(expiry, "%Y-%m-%d %H:%M:%S")

            days_left = (expiry - datetime.now()).days

            return {
                "name": user.get('name', 'Unknown'),
                "user_id": user_id,
                "expiry_date": expiry.strftime("%d-%m-%Y"),
                "days_left": days_left,
                "added_date": user.get('added_date', 'Unknown'),
                "is_active": days_left > 0
            }

        except Exception as e:
            print(f"{Fore.RED}Get expiry info error for {user_id}: {str(e)}{Style.RESET_ALL}")
            return None

    # ==================== INDEX SETTINGS + SESSION FUNCTIONS ====================

    def get_user_index_mode(self, user_id: int) -> str:
        """Get index mode for a user. Modes: first, second, both, off."""
        try:
            doc = self.settings.find_one({"user_id": user_id}, {"_id": 0, "index_mode": 1})
            # Default is "first" (summary ON) until the user picks a mode in Settings.
            mode = (doc or {}).get("index_mode", "first")
            if mode in {"first", "second", "both", "off"}:
                return mode
            return "first"
        except Exception as e:
            print(f"{Fore.RED}Error getting index mode for {user_id}: {str(e)}{Style.RESET_ALL}")
            return "first"

    def set_user_index_mode(self, user_id: int, mode: str) -> bool:
        """Set index mode for a user. Modes: first, second, both, off."""
        if mode not in {"first", "second", "both", "off"}:
            return False
        try:
            self.settings.update_one(
                {"user_id": user_id},
                {
                    "$set": {
                        "index_mode": mode,
                        "last_updated": datetime.now()
                    }
                },
                upsert=True
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error setting index mode for {user_id}: {str(e)}{Style.RESET_ALL}")
            return False

    def upsert_index_session_topics(
        self,
        bot_username: str,
        channel_id: Union[int, str],
        batch_name: str,
        source_key: str,
        topic_entries: List[Dict[str, str]]
    ) -> bool:
        """Merge first-link topic entries for resumable index generation."""
        try:
            collection = self.db["index_sessions"]
            existing = collection.find_one(
                {
                    "bot_username": bot_username,
                    "channel_id": str(channel_id),
                    "batch_name": batch_name,
                    "source_key": source_key,
                }
            )

            merged_by_topic: Dict[str, Dict[str, str]] = {}
            topic_label_by_key: Dict[str, str] = {}

            for item in (existing or {}).get("topic_entries", []):
                topic = str(item.get("topic", "")).strip()
                url = str(item.get("url", "")).strip()
                if topic and url:
                    key = topic.casefold()
                    topic_label_by_key[key] = topic
                    merged_by_topic[key] = {"topic": topic, "url": url}

            for item in topic_entries:
                topic = str(item.get("topic", "")).strip()
                url = str(item.get("url", "")).strip()
                if topic and url:
                    key = topic.casefold()
                    # New values override previous values for same topic key.
                    topic_label_by_key[key] = topic
                    merged_by_topic[key] = {"topic": topic, "url": url}

            merged_entries = list(merged_by_topic.values())

            now = datetime.now()
            collection.update_one(
                {
                    "bot_username": bot_username,
                    "channel_id": str(channel_id),
                    "batch_name": batch_name,
                    "source_key": source_key,
                },
                {
                    "$set": {
                        "topic_entries": merged_entries,
                        "last_updated": now,
                        "status": "running",
                    },
                    "$setOnInsert": {
                        "created_at": now,
                    },
                },
                upsert=True,
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error upserting index session topics: {str(e)}{Style.RESET_ALL}")
            return False

    def get_index_session_topics(
        self,
        bot_username: str,
        channel_id: Union[int, str],
        batch_name: str,
        source_key: str,
    ) -> List[Dict[str, str]]:
        """Get merged topic entries for one upload session."""
        try:
            doc = self.db["index_sessions"].find_one(
                {
                    "bot_username": bot_username,
                    "channel_id": str(channel_id),
                    "batch_name": batch_name,
                    "source_key": source_key,
                },
                {"_id": 0, "topic_entries": 1},
            )
            entries = (doc or {}).get("topic_entries", [])
            return entries if isinstance(entries, list) else []
        except Exception as e:
            print(f"{Fore.RED}Error getting index session topics: {str(e)}{Style.RESET_ALL}")
            return []

    def complete_index_session(
        self,
        bot_username: str,
        channel_id: Union[int, str],
        batch_name: str,
        source_key: str,
    ) -> bool:
        """Mark index-session as completed once index message is posted."""
        try:
            self.db["index_sessions"].update_one(
                {
                    "bot_username": bot_username,
                    "channel_id": str(channel_id),
                    "batch_name": batch_name,
                    "source_key": source_key,
                },
                {
                    "$set": {
                        "status": "completed",
                        "last_updated": datetime.now(),
                    }
                },
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error completing index session: {str(e)}{Style.RESET_ALL}")
            return False

    # ==================== RESUME SESSION FUNCTIONS ====================

    def save_resume_session(self, bot_username: str, chat_id: int, data: dict) -> bool:
        """Create/overwrite the resumable session of a chat (one per chat)."""
        try:
            doc = dict(data)
            doc.update({
                "bot_username": bot_username,
                "chat_id": int(chat_id),
                "last_updated": datetime.now(),
            })
            self.db["resume_sessions"].replace_one(
                {"bot_username": bot_username, "chat_id": int(chat_id)},
                doc,
                upsert=True,
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error saving resume session: {str(e)}{Style.RESET_ALL}")
            return False

    def update_resume_session(self, bot_username: str, chat_id: int, **fields) -> bool:
        """Update progress/status fields of a resumable session."""
        try:
            fields["last_updated"] = datetime.now()
            self.db["resume_sessions"].update_one(
                {"bot_username": bot_username, "chat_id": int(chat_id)},
                {"$set": fields},
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error updating resume session: {str(e)}{Style.RESET_ALL}")
            return False

    def get_resume_session(self, bot_username: str, chat_id: int) -> Optional[dict]:
        try:
            return self.db["resume_sessions"].find_one(
                {"bot_username": bot_username, "chat_id": int(chat_id)},
                {"_id": 0},
            )
        except Exception as e:
            print(f"{Fore.RED}Error getting resume session: {str(e)}{Style.RESET_ALL}")
            return None

    def list_resume_sessions(self, bot_username: str, status: str = "running") -> List[dict]:
        try:
            return list(self.db["resume_sessions"].find(
                {"bot_username": bot_username, "status": status},
                {"_id": 0},
            ))
        except Exception as e:
            print(f"{Fore.RED}Error listing resume sessions: {str(e)}{Style.RESET_ALL}")
            return []

    def delete_resume_session(self, bot_username: str, chat_id: int) -> bool:
        try:
            self.db["resume_sessions"].delete_one(
                {"bot_username": bot_username, "chat_id": int(chat_id)}
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error deleting resume session: {str(e)}{Style.RESET_ALL}")
            return False

    # ==================== END RESUME SESSION FUNCTIONS ====================

    # ==================== END INDEX FUNCTIONS ====================

    # ==================== TOPIC THREADS FUNCTIONS ====================
    
    def get_topic_thread(self, bot_username: str, channel_id: int, topic_name: str) -> Optional[int]:
        """
        Get existing topic thread ID from database
        
        Args:
            bot_username: Bot username
            channel_id: Channel ID
            topic_name: Topic name
            
        Returns:
            Thread ID if found, None otherwise
        """
        try:
            collection = self.db['topic_threads']
            topic_data = collection.find_one({
                'bot_username': bot_username,
                'channel_id': channel_id,
                'topic_name': topic_name
            })
            return topic_data['thread_id'] if topic_data else None
        except Exception as e:
            print(f"{Fore.RED}Error getting topic thread: {str(e)}{Style.RESET_ALL}")
            return None

    def save_topic_thread(self, bot_username: str, channel_id: int, topic_name: str, thread_id: int) -> bool:
        """
        Save topic thread ID to database
        
        Args:
            bot_username: Bot username
            channel_id: Channel ID
            topic_name: Topic name
            thread_id: Thread ID
            
        Returns:
            True if successful, False otherwise
        """
        try:
            collection = self.db['topic_threads']
            collection.update_one(
                {
                    'bot_username': bot_username,
                    'channel_id': channel_id,
                    'topic_name': topic_name
                },
                {
                    '$set': {
                        'thread_id': thread_id,
                        'created_at': datetime.now(),
                        'last_used': datetime.now()
                    }
                },
                upsert=True
            )
            return True
        except Exception as e:
            print(f"{Fore.RED}Error saving topic thread: {str(e)}{Style.RESET_ALL}")
            return False

    def get_all_topics(self, bot_username: str, channel_id: int) -> List[dict]:
        """
        Get all topics for a specific channel
        
        Args:
            bot_username: Bot username
            channel_id: Channel ID
            
        Returns:
            List of topic documents
        """
        try:
            collection = self.db['topic_threads']
            return list(collection.find({
                'bot_username': bot_username,
                'channel_id': channel_id
            }, {'_id': 0}))
        except Exception as e:
            print(f"{Fore.RED}Error getting topics: {str(e)}{Style.RESET_ALL}")
            return []

    def cleanup_old_topics(self, bot_username: str, days: int = 30) -> int:
        """
        Delete topics older than specified days
        
        Args:
            bot_username: Bot username
            days: Days threshold
            
        Returns:
            Number of topics deleted
        """
        try:
            collection = self.db['topic_threads']
            cutoff_date = datetime.now() - timedelta(days=days)
            result = collection.delete_many({
                'bot_username': bot_username,
                'last_used': {'$lt': cutoff_date}
            })
            return result.deleted_count
        except Exception as e:
            print(f"{Fore.RED}Error cleaning up topics: {str(e)}{Style.RESET_ALL}")
            return 0

    # ==================== END OF TOPIC FUNCTIONS ====================


    def close(self):
        """Close SQLite connection."""
        if self.client:
            self.client.close()
            print(f"{Fore.YELLOW}✓ SQLite connection closed{Style.RESET_ALL}")

    def __enter__(self):
        """Context manager entry"""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - close connection"""
        self.close()

# 🔰 Startup Message
print(f"\n{Fore.CYAN}{'='*50}")
print(f"🤖 Initializing PRIME GHOST UPLOADER Database")
print(f"{'='*50}{Style.RESET_ALL}\n")

# 🔌 Connect to DB with error handling
try:
    db = Database(max_retries=3, retry_delay=2)
except Exception as e:
    print(f"{Fore.RED}✕ Fatal Error: DB initialization failed!{Style.RESET_ALL}")
    raise
