"""The database is the durable part of the store. APKs are disposable."""

import os
import sqlite3
from pathlib import Path

STATE = Path(os.getenv("STATE_DIR", "/state"))
KEYS = Path(os.getenv("KEY_DIR", "/keys"))
BASE_URL = os.getenv("PUBLIC_URL", "https://goyimstore.whtwr.me").rstrip("/")
REPO = BASE_URL + "/fdroid/repo"
CLIENT = "me.whtwr.goyimstore"
CLIENT_CERT = "40:63:53:BD:15:9A:3B:EF:A7:2F:85:EF:5D:CD:0B:1E:C8:92:E2:A6:7A:1F:A7:0B:D0:4F:64:99:C0:98:87:22"
CLIENT_DIR = Path(os.getenv("CLIENT_DIR", "/client"))
REQUESTS = Path(os.getenv("REQUEST_DIR", "/requests"))
CACHE_LIMIT = int(os.getenv("CACHE_BYTES", "20000000000"))
SCHEMA = """
CREATE TABLE IF NOT EXISTS apps (
    package TEXT PRIMARY KEY, source TEXT NOT NULL,
    first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, checked INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0, misses INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending', pinned TEXT,
    app_id INTEGER, version_id INTEGER, code INTEGER, signer TEXT,
    name TEXT, summary TEXT, categories TEXT, icon TEXT, min_sdk INTEGER, size INTEGER,
    votes INTEGER, price INTEGER, screenshots TEXT
);
CREATE INDEX IF NOT EXISTS by_status ON apps(status, votes DESC);
CREATE TABLE IF NOT EXISTS search (
    package TEXT PRIMARY KEY, folded TEXT NOT NULL, votes INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS history (
    package TEXT NOT NULL, version_id INTEGER NOT NULL, code INTEGER NOT NULL,
    signer TEXT, observed INTEGER NOT NULL, PRIMARY KEY(package, version_id)
);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY, started INTEGER NOT NULL, completed INTEGER, discovered INTEGER DEFAULT 0,
    checked INTEGER DEFAULT 0, updated INTEGER DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS discoveries (
    started INTEGER PRIMARY KEY, completed INTEGER, found INTEGER NOT NULL DEFAULT 0, error TEXT
);
CREATE TABLE IF NOT EXISTS revisions (
    name TEXT PRIMARY KEY, revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    package TEXT PRIMARY KEY, version_id INTEGER NOT NULL, sha256 TEXT NOT NULL,
    size INTEGER NOT NULL, metadata TEXT NOT NULL, verified INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS by_hash ON artifacts(sha256);
CREATE TABLE IF NOT EXISTS media (
    url TEXT PRIMARY KEY, sha256 TEXT, size INTEGER, retry_at INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS jobs (
    package TEXT PRIMARY KEY, version_id INTEGER NOT NULL, requested INTEGER NOT NULL,
    error TEXT, retry_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS published_apks (
    package TEXT PRIMARY KEY, sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS publications (
    name TEXT PRIMARY KEY, timestamp INTEGER NOT NULL, count INTEGER NOT NULL, revision TEXT NOT NULL
);
"""


def connect(state: Path = STATE, *, readonly=False):
    path = state.resolve() / "catalog.sqlite3"
    if not readonly:
        state.mkdir(mode=0o750, parents=True, exist_ok=True)
    db = sqlite3.connect(
        f"{path.as_uri()}?mode={'ro' if readonly else 'rwc'}", uri=True, timeout=60
    )
    db.row_factory = sqlite3.Row
    if not readonly:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.executescript(SCHEMA)
    return db


def changed(db):
    """Mark a completed group of changes for the offline index signer."""
    db.execute("""INSERT INTO revisions VALUES ('catalog', 1)
                  ON CONFLICT(name) DO UPDATE SET revision=revision+1""")


def refresh_search(db):
    """Populate the small casefolded search table, including on first upgrade."""
    indexed = db.execute("SELECT COUNT(*) FROM search").fetchone()[0]
    available = db.execute("SELECT COUNT(*) FROM apps WHERE status='available'").fetchone()[0]
    if indexed != available:
        with db:
            db.execute("DELETE FROM search")
            db.executemany(
                "INSERT OR REPLACE INTO search VALUES (?,?,?)",
                (
                    (package, (name + " " + package).casefold(), votes)
                    for package, name, votes in db.execute(
                        "SELECT package,name,votes FROM apps WHERE status='available'"
                    )
                ),
            )
            changed(db)
