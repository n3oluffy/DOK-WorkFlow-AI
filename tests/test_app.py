import re
import time
from datetime import timedelta

from app import create_app


def make_app(tmp_path, **config):
    values = {
        "TESTING": True,
        "DATABASE": str(tmp_path / "test.sqlite3"),
        "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        "SECRET_KEY": "test-secret-key-with-enough-randomness",
        "LOGIN_RATE_LIMIT": 20,
        "REGISTER_RATE_LIMIT": 20,
    }
    values.update(config)
    return create_app(values)


def token(client, path="/login"):
    response = client.get(path)
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def register(client, email="one@example.com", password="correct-horse-battery"):
    csrf = token(client, "/register")
    return client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
    )


def login(client, email="one@example.com", password="correct-horse-battery"):
    return client.post(
        "/login",
        data={
            "csrf_token": token(client),
            "email": email,
            "password": password,
        },
    )


def test_public_auth_routes_and_protected_dashboard(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    assert client.get("/health").json["status"] == "ok"
    assert client.get("/").status_code == 302
    assert client.get("/upload").status_code == 302
    assert client.get("/records").status_code == 302
    assert client.get("/documents/1").status_code == 302
    assert client.get("/export.csv").status_code == 302
    assert client.get("/export.xlsx").status_code == 302
    assert register(client).status_code == 302
    assert login(client).status_code == 302
    assert client.get("/").status_code == 200
    assert client.get("/records").status_code == 200


def test_registration_hashes_password_and_normalizes_email(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    assert register(client, " One@Example.com ").status_code == 302
    with app.app_context():
        from app.db import get_db

        row = get_db().execute("SELECT email,password_hash FROM users").fetchone()
        assert row["email"] == "one@example.com"
        assert row["password_hash"] != "correct-horse-battery"
        from werkzeug.security import check_password_hash

        assert check_password_hash(row["password_hash"], "correct-horse-battery")


def test_duplicate_normalized_email_registration_is_rejected(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    assert register(client, "same@example.com").status_code == 302
    duplicate = register(client, " Same@Example.com ")
    assert duplicate.status_code == 400
    assert b"Unable to create an account with those details." in duplicate.data
    with app.app_context():
        from app.db import get_db

        assert (
            get_db()
            .execute("SELECT COUNT(*) FROM users WHERE email=?", ("same@example.com",))
            .fetchone()[0]
            == 1
        )


def test_login_failure_is_generic_and_logout_clears_session(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    register(client)
    bad = login(client, password="wrong-password-123")
    assert b"Email or password is incorrect." in bad.data
    assert login(client).status_code == 302
    response = client.post("/logout", data={"csrf_token": token(client, "/")})
    assert response.status_code == 302
    assert client.get("/").status_code == 302


def test_csrf_is_required_for_registration_and_logout(tmp_path):
    client = make_app(tmp_path).test_client()
    assert client.post("/register", data={"email": "a@b.com"}).status_code == 400
    register(client)
    login(client)
    assert client.post("/logout").status_code == 400


def test_login_rate_limit_persists_in_database(tmp_path):
    app = make_app(tmp_path, LOGIN_RATE_LIMIT=1)
    client = app.test_client()
    register(client)
    assert login(client, password="wrong-password-123").status_code == 400
    assert login(client, password="wrong-password-123").status_code == 429
    with app.app_context():
        from app.db import get_db

        assert (
            get_db().execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0] == 2
        )


def test_registration_rate_limit_is_persistent_and_per_address(tmp_path):
    app = make_app(tmp_path, REGISTER_RATE_LIMIT=1)
    first = app.test_client()
    assert register(first, "first@example.com").status_code == 302
    second = app.test_client()
    response = register(second, "second@example.com")
    assert response.status_code == 429
    with app.app_context():
        from app.db import get_db

        assert get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_login_rate_limit_expires_and_success_clears_attempts(tmp_path, monkeypatch):
    from types import SimpleNamespace

    clock = [1000.0]
    monkeypatch.setattr("app.auth.time", SimpleNamespace(time=lambda: clock[0]))
    app = make_app(
        tmp_path, LOGIN_RATE_LIMIT=1, LOGIN_RATE_WINDOW=60, LOGIN_RATE_COOLDOWN=15
    )
    client = app.test_client()
    register(client)
    assert login(client, password="wrong-password-123").status_code == 400
    assert login(client, password="wrong-password-123").status_code == 429
    clock[0] += 16
    assert login(client, password="wrong-password-123").status_code == 400

    app2 = make_app(tmp_path / "reset", LOGIN_RATE_LIMIT=2)
    reset_client = app2.test_client()
    register(reset_client)
    assert login(reset_client, password="wrong-password-123").status_code == 400
    assert login(reset_client).status_code == 302
    assert (
        reset_client.post(
            "/logout", data={"csrf_token": token(reset_client, "/")}
        ).status_code
        == 302
    )
    assert login(reset_client, password="wrong-password-123").status_code == 400
    assert login(reset_client, password="wrong-password-123").status_code == 400
    assert login(reset_client, password="wrong-password-123").status_code == 429


def test_inactive_user_cannot_log_in_or_keep_an_existing_session(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    register(client)
    with app.app_context():
        from app.db import get_db

        get_db().execute(
            "UPDATE users SET is_active=0 WHERE email=?", ("one@example.com",)
        )
        get_db().commit()
    failed = login(client)
    assert failed.status_code == 400
    assert b"Email or password is incorrect." in failed.data

    app2 = make_app(tmp_path / "invalidate")
    active_client = app2.test_client()
    register(active_client)
    assert login(active_client).status_code == 302
    with app2.app_context():
        from app.db import get_db

        get_db().execute(
            "UPDATE users SET is_active=0 WHERE email=?", ("one@example.com",)
        )
        get_db().commit()
    assert active_client.get("/").status_code == 302


def test_login_sets_eight_hour_permanent_cookie_flags(tmp_path):
    app = make_app(tmp_path, SESSION_COOKIE_SECURE=True)
    client = app.test_client()
    register(client)
    response = login(client)
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Secure" in cookie
    assert "Expires=" in cookie
    assert app.permanent_session_lifetime == timedelta(hours=8)
    with client.session_transaction() as session:
        assert session.permanent is True


def test_expired_permanent_session_cannot_access_protected_routes(tmp_path):
    app = make_app(tmp_path, PERMANENT_SESSION_LIFETIME=timedelta(seconds=1))
    client = app.test_client()
    register(client)
    assert login(client).status_code == 302
    time.sleep(2.1)
    assert client.get("/").status_code == 302


def test_secret_key_is_required(tmp_path, monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    import pytest

    with pytest.raises(RuntimeError):
        create_app(
            {
                "TESTING": True,
                "DATABASE": str(tmp_path / "x.db"),
                "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            }
        )
    with pytest.raises(RuntimeError):
        make_app(tmp_path, SECRET_KEY="short")


def test_legacy_migration_preserves_data_and_is_idempotent(tmp_path):
    import sqlite3

    db_path = tmp_path / "legacy.sqlite3"
    old = sqlite3.connect(db_path)
    old.executescript("""
      CREATE TABLE documents(id INTEGER PRIMARY KEY AUTOINCREMENT, original_name TEXT NOT NULL,
        stored_name TEXT NOT NULL, file_type TEXT NOT NULL, extracted_text TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'uploaded', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE TABLE records(id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER,
        reference TEXT DEFAULT '', person_name TEXT DEFAULT '', email TEXT DEFAULT '',
        phone TEXT DEFAULT '', notes TEXT DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(document_id) REFERENCES documents(id));
      INSERT INTO documents(original_name,stored_name,file_type,extracted_text) VALUES('old.pdf','old.pdf','pdf','old text');
      INSERT INTO records(document_id,reference) VALUES(1,'OLD-1234');
      INSERT INTO records(document_id,reference) VALUES(999,'ORPHAN-1234');
    """)
    old.close()
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "old.pdf").write_bytes(b"legacy file")
    config = {
        "TESTING": True,
        "SECRET_KEY": "migration-test-key-0123456789abcdef",
        "DATABASE": str(db_path),
        "UPLOAD_FOLDER": str(uploads),
    }
    app = create_app(config)
    create_app(config)
    with app.app_context():
        from app.db import get_db

        db = get_db()
        document = db.execute(
            "SELECT user_id,stored_name,extracted_text FROM documents"
        ).fetchone()
        record = db.execute(
            "SELECT user_id,document_id,reference FROM records"
        ).fetchone()
        owner = db.execute(
            "SELECT is_active FROM users WHERE id=?", (document["user_id"],)
        ).fetchone()
        orphan = db.execute(
            "SELECT user_id,document_id,reference FROM records WHERE reference='ORPHAN-1234'"
        ).fetchone()
        assert document["extracted_text"] == "old text"
        assert document["stored_name"] == "_legacy/old.pdf"
        assert record["reference"] == "OLD-1234"
        assert record["user_id"] == document["user_id"]
        assert record["document_id"] == 1
        assert owner["is_active"] == 0
        assert orphan["user_id"] == document["user_id"]
        assert orphan["document_id"] is None
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            db.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE version=2"
            ).fetchone()[0]
            == 1
        )
    assert (uploads / "_legacy" / "old.pdf").read_bytes() == b"legacy file"
    assert (uploads / "old.pdf").read_bytes() == b"legacy file"


def test_legacy_migration_rolls_back_when_schema_is_incomplete(tmp_path):
    import sqlite3

    import pytest

    db_path = tmp_path / "broken-legacy.sqlite3"
    old = sqlite3.connect(db_path)
    old.executescript("""
      CREATE TABLE documents(id INTEGER PRIMARY KEY AUTOINCREMENT, original_name TEXT NOT NULL,
        stored_name TEXT NOT NULL, file_type TEXT NOT NULL, extracted_text TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'uploaded', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE TABLE records(id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER,
        reference TEXT DEFAULT '', person_name TEXT DEFAULT '', email TEXT DEFAULT '',
        phone TEXT DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      INSERT INTO documents(original_name,stored_name,file_type) VALUES('kept.pdf','kept.pdf','pdf');
      INSERT INTO records(document_id,reference) VALUES(1,'KEEP-1234');
    """)
    old.close()
    config = {
        "TESTING": True,
        "SECRET_KEY": "migration-test-key-0123456789abcdef",
        "DATABASE": str(db_path),
        "UPLOAD_FOLDER": str(tmp_path / "uploads"),
    }
    with pytest.raises(sqlite3.OperationalError):
        create_app(config)
    check = sqlite3.connect(db_path)
    try:
        doc_columns = {row[1] for row in check.execute("PRAGMA table_info(documents)")}
        record = check.execute("SELECT document_id,reference FROM records").fetchone()
        assert "user_id" not in doc_columns
        assert record == (1, "KEEP-1234")
        assert (
            check.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            is None
        )
    finally:
        check.close()
