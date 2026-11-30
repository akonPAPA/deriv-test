"""Small transactional cache shared by CLI and web; no cross-customer reuse."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError('Unsupported database version')
            db.executescript('''
              CREATE TABLE IF NOT EXISTS generation_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, value TEXT NOT NULL, expires REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, message TEXT NOT NULL, language TEXT NOT NULL,
                status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL,
                idempotency TEXT NOT NULL, request_hash TEXT NOT NULL, UNIQUE(owner,idempotency));
              CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id), status TEXT NOT NULL,
                version INTEGER NOT NULL, result TEXT, debug TEXT, error TEXT, created REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS replies (
                ticket_id TEXT PRIMARY KEY REFERENCES tickets(id), text TEXT NOT NULL, actor TEXT NOT NULL,
                run_id TEXT NOT NULL, acknowledged INTEGER NOT NULL, created REAL NOT NULL);
              CREATE INDEX IF NOT EXISTS ticket_owner ON tickets(owner,created);
              PRAGMA user_version=1;
            ''')
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, key):
        with self.connect() as db:
            row = db.execute('SELECT value FROM generation_cache WHERE key=?', (key,)).fetchone()
            return row['value'] if row else None

    def put(self, key, value):
        with self.connect() as db:
            db.execute('INSERT INTO generation_cache VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))

    def delete(self, key):
        with self.connect() as db:
            db.execute('DELETE FROM generation_cache WHERE key=?', (key,))
