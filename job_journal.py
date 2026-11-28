"""Optional SQLite journal so queued file jobs survive a restart (DURABLE_QUEUE_PATH)."""
import json
import logging
import sqlite3
import threading
import uuid

from language_code import LanguageCode

SCHEMA_VERSION = 1
STRIP_KEYS = frozenset({"audio_tracks", "plex_token", "plex_server", "jellyfin_token", "jellyfin_server"})
MAX_ATTEMPTS = 3  # restarts a job may be interrupted by before it is marked failed


def is_journalable(item):
    """File-based jobs only; ASR/upload jobs carry audio bytes in memory."""
    return item.get("type", "transcribe") in ("transcribe", "detect_language") and "audio_content" not in item


def _default(obj):
    if isinstance(obj, LanguageCode):
        return {"__lang__": obj.name}
    raise TypeError(f"{type(obj).__name__} is not JSON serializable")


def _hook(d):
    return LanguageCode[d["__lang__"]] if "__lang__" in d else d


class JobJournal:
    def __init__(self, db_path, strip_keys=STRIP_KEYS):
        self.strip_keys = frozenset(strip_keys)  # never written to disk (secrets, stale probe data)
        self.run_id = uuid.uuid4().hex
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None, timeout=10)
        try:
            self._db.execute("PRAGMA journal_mode=WAL")
            if self._db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                self._db.execute("DROP TABLE IF EXISTS jobs")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS jobs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, payload TEXT NOT NULL, "
                "state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, run_id TEXT)")
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        except Exception:
            self._db.close()
            raise

    @classmethod
    def open(cls, db_path, **kwargs):
        """Return a journal, or None (after logging an ERROR) if the file can't be used."""
        try:
            return cls(db_path, **kwargs)
        except Exception as e:
            logging.error(f"DURABLE_QUEUE_PATH {db_path} is unusable ({e}); running with the in-memory queue only.")
            return None

    def _run(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args)

    def add(self, item):
        """Journal a pending job. Returns True if a new row was written."""
        path = item["path"]
        try:
            payload = json.dumps({k: v for k, v in item.items() if k not in self.strip_keys}, default=_default)
            with self._lock:
                self._db.execute("DELETE FROM jobs WHERE path=? AND state='failed'", (path,))
                return self._db.execute(
                    "INSERT INTO jobs (path, payload) VALUES (?, ?) ON CONFLICT(path) DO NOTHING",
                    (path, payload)).rowcount == 1
        except Exception as e:
            logging.warning(f"Could not journal job {path}; it will not survive a restart: {e}")
            return False

    def mark_running(self, path):
        self._safe("UPDATE jobs SET state='running', run_id=? WHERE path=?", (self.run_id, path))

    def remove(self, path):
        self._safe("DELETE FROM jobs WHERE path=?", (path,))

    def _safe(self, sql, args):
        try:
            self._run(sql, args)
        except Exception as e:
            logging.warning(f"Durable queue update failed for {args[-1]}: {e}")

    def recover(self):
        """Reset jobs left running by an earlier process, then return all pending jobs in order."""
        try:
            with self._lock:
                self._db.execute(
                    "UPDATE jobs SET state='pending', attempts=attempts+1 WHERE state='running' AND run_id IS NOT ?",
                    (self.run_id,))
                for (path,) in self._db.execute(
                        "SELECT path FROM jobs WHERE state='pending' AND attempts>=?", (MAX_ATTEMPTS,)).fetchall():
                    logging.warning(f"Giving up on {path}: interrupted by {MAX_ATTEMPTS} restarts.")
                self._db.execute("UPDATE jobs SET state='failed' WHERE state='pending' AND attempts>=?", (MAX_ATTEMPTS,))
                rows = self._db.execute("SELECT payload FROM jobs WHERE state='pending' ORDER BY id").fetchall()
            return [json.loads(p, object_hook=_hook) for (p,) in rows]
        except Exception as e:
            logging.warning(f"Durable queue recovery failed: {e}")
            return []
