import hashlib
import secrets
import shutil
import sqlite3
from pathlib import Path

from flask import current_app, g
from werkzeug.security import generate_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 email TEXT NOT NULL UNIQUE,
 password_hash TEXT NOT NULL,
 is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS documents (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL REFERENCES users(id),
 original_name TEXT NOT NULL,
 stored_name TEXT NOT NULL,
 file_type TEXT NOT NULL,
 extracted_text TEXT DEFAULT '',
 status TEXT NOT NULL DEFAULT 'uploaded',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(id, user_id)
);
CREATE TABLE IF NOT EXISTS records (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL REFERENCES users(id),
 document_id INTEGER,
 reference TEXT DEFAULT '',
 person_name TEXT DEFAULT '',
 email TEXT DEFAULT '',
 phone TEXT DEFAULT '',
 notes TEXT DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(document_id, user_id) REFERENCES documents(id, user_id)
);
CREATE TABLE IF NOT EXISTS login_attempts (
 bucket TEXT PRIMARY KEY,
 window_started REAL NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 blocked_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS schema_migrations (
 version INTEGER PRIMARY KEY,
 applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_documents_user_id_id ON documents(user_id, id);
CREATE INDEX IF NOT EXISTS idx_records_user_id_id ON records(user_id, id);
CREATE INDEX IF NOT EXISTS idx_records_user_reference ON records(user_id, reference);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def _columns(db, table):
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def _copy_legacy_uploads(db, upload_root):
    """Copy ownerless upload files before committing the schema migration."""
    legacy_root = Path(upload_root) / "_legacy"
    rows = db.execute("SELECT id, stored_name FROM documents").fetchall()
    copied = {}
    for row in rows:
        name = row["stored_name"]
        if not name or Path(name).name != name:
            continue
        source = Path(upload_root) / name
        if not source.is_file():
            continue
        legacy_root.mkdir(parents=True, exist_ok=True)
        target = legacy_root / name
        if not target.exists():
            shutil.copy2(source, target)
        copied[row["id"]] = f"_legacy/{name}"
    return copied


def _migrate_legacy_database(db, upload_root):
    """Move the original ownerless schema to version 2 without exposing rows."""
    existing = {
        row["name"]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "documents" not in existing and "records" not in existing:
        db.executescript(SCHEMA)
        db.execute("INSERT OR IGNORE INTO schema_migrations(version) VALUES (2)")
        db.commit()
        return

    # Copy files first. If copying fails, no database migration has committed,
    # so startup can be retried without losing the original data or path.
    copied_uploads = (
        _copy_legacy_uploads(db, upload_root)
        if "documents" in existing
        and "stored_name" in _columns(db, "documents")
        and "user_id" not in _columns(db, "documents")
        else {}
    )

    # The original app has no users table or migration metadata. A disabled
    # owner keeps all prior data private until an operator explicitly reassigns it.
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        if 2 not in {r[0] for r in db.execute("SELECT version FROM schema_migrations")}:
            db.execute("""CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            if "documents" not in existing:
                db.execute(
                    """CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id), original_name TEXT NOT NULL, stored_name TEXT NOT NULL, file_type TEXT NOT NULL, extracted_text TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'uploaded', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(id,user_id))"""
                )
            if "records" not in existing:
                db.execute(
                    """CREATE TABLE records (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id), document_id INTEGER, reference TEXT DEFAULT '', person_name TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '', notes TEXT DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(document_id,user_id) REFERENCES documents(id,user_id))"""
                )

            if "documents" in existing and "user_id" not in _columns(db, "documents"):
                db.execute(
                    """CREATE TABLE documents_v2 (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id), original_name TEXT NOT NULL, stored_name TEXT NOT NULL, file_type TEXT NOT NULL, extracted_text TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'uploaded', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(id,user_id))"""
                )
                legacy_id = db.execute(
                    "SELECT id FROM users WHERE email='legacy-data@invalid.local'"
                ).fetchone()
                if legacy_id is None:
                    legacy_user_id = db.execute(
                        "INSERT INTO users(email,password_hash,is_active) VALUES(?,?,0)",
                        (
                            "legacy-data@invalid.local",
                            generate_password_hash(secrets.token_urlsafe(48)),
                        ),
                    ).lastrowid
                else:
                    legacy_user_id = legacy_id[0]
                db.execute(
                    "INSERT INTO documents_v2(id,user_id,original_name,stored_name,file_type,extracted_text,status,created_at) SELECT id,?,original_name,stored_name,file_type,extracted_text,status,created_at FROM documents",
                    (legacy_user_id,),
                )
                db.execute("ALTER TABLE documents RENAME TO documents_legacy")
                db.execute("ALTER TABLE documents_v2 RENAME TO documents")
                db.execute("DROP TABLE documents_legacy")

            if "records" in existing and "user_id" not in _columns(db, "records"):
                legacy_user = db.execute(
                    "SELECT id FROM users WHERE email='legacy-data@invalid.local'"
                ).fetchone()
                if legacy_user is None:
                    legacy_user_id = db.execute(
                        "INSERT INTO users(email,password_hash,is_active) VALUES(?,?,0)",
                        (
                            "legacy-data@invalid.local",
                            generate_password_hash(secrets.token_urlsafe(48)),
                        ),
                    ).lastrowid
                else:
                    legacy_user_id = legacy_user[0]
                db.execute(
                    """CREATE TABLE records_v2 (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id), document_id INTEGER, reference TEXT DEFAULT '', person_name TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '', notes TEXT DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY(document_id,user_id) REFERENCES documents(id,user_id))"""
                )
                db.execute(
                    """INSERT INTO records_v2(id,user_id,document_id,reference,person_name,email,phone,notes,created_at)
                    SELECT id,?,CASE WHEN document_id IS NULL OR EXISTS
                        (SELECT 1 FROM documents d WHERE d.id=records.document_id)
                        THEN document_id ELSE NULL END,
                        reference,person_name,email,phone,notes,created_at FROM records""",
                    (legacy_user_id,),
                )
                db.execute("ALTER TABLE records RENAME TO records_legacy")
                db.execute("ALTER TABLE records_v2 RENAME TO records")
                db.execute("DROP TABLE records_legacy")

            db.execute(
                """CREATE TABLE IF NOT EXISTS login_attempts (bucket TEXT PRIMARY KEY, window_started REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, blocked_until REAL NOT NULL DEFAULT 0)"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_user_id_id ON documents(user_id,id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_records_user_id_id ON records(user_id,id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_records_user_reference ON records(user_id,reference)"
            )
            for document_id, stored_name in copied_uploads.items():
                db.execute(
                    "UPDATE documents SET stored_name=? WHERE id=?",
                    (stored_name, document_id),
                )
            db.execute("INSERT INTO schema_migrations(version) VALUES (2)")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def init_db(app):
    with app.app_context():
        db = sqlite3.connect(app.config["DATABASE"], timeout=10)
        db.row_factory = sqlite3.Row
        try:
            existing = {
                row["name"]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if (
                "schema_migrations" in existing
                and db.execute(
                    "SELECT 1 FROM schema_migrations WHERE version=2"
                ).fetchone()
            ):
                db.executescript(SCHEMA)
            else:
                _migrate_legacy_database(db, app.config["UPLOAD_FOLDER"])
        finally:
            db.close()


def close_db(_=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def rate_limit_bucket(email, remote_addr):
    value = f"{email.lower()}\0{remote_addr or 'unknown'}".encode()
    return hashlib.sha256(value).hexdigest()
