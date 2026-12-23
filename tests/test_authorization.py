import re

from app import create_app


def csrf(client, path):
    response = client.get(path)
    match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
    assert match
    return match.group(1).decode()


def account(client, email):
    password = "correct-horse-battery"
    client.post(
        "/register",
        data={
            "csrf_token": csrf(client, "/register"),
            "email": email,
            "password": password,
            "confirm_password": password,
        },
    )
    client.post(
        "/login",
        data={
            "csrf_token": csrf(client, "/login"),
            "email": email,
            "password": password,
        },
    )


def upload(client, filename):
    return client.post(
        "/upload",
        data={
            "csrf_token": csrf(client, "/upload"),
            "file": (__import__("io").BytesIO(filename.encode()), filename),
        },
        content_type="multipart/form-data",
        follow_redirects=False,
    )


def test_documents_records_and_exports_are_user_scoped(tmp_path, monkeypatch):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key-0123456789abcdef",
            "DATABASE": str(tmp_path / "test.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "LOGIN_RATE_LIMIT": 20,
            "REGISTER_RATE_LIMIT": 20,
        }
    )
    monkeypatch.setattr(
        "app.routes.extract_text", lambda path, suffix: ("sample text", "processed")
    )
    one, two = app.test_client(), app.test_client()
    account(one, "one@example.com")
    upload_one = upload(one, "one.pdf")
    assert upload_one.status_code == 302
    document_one = int(upload_one.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        from app.db import get_db

        row = (
            get_db()
            .execute(
                "SELECT user_id,stored_name FROM documents WHERE id=?", (document_one,)
            )
            .fetchone()
        )
        user_one_id = row["user_id"]
        assert (tmp_path / "uploads" / str(user_one_id) / row["stored_name"]).is_file()
        get_db().execute(
            "INSERT INTO records(user_id,document_id,reference,person_name) VALUES(?,?,?,?)",
            (user_one_id, document_one, "PRIVATE-1", "Private User"),
        )
        get_db().commit()

    account(two, "two@example.com")
    upload_two = upload(two, "two.pdf")
    assert upload_two.status_code == 302
    document_two = int(upload_two.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        from app.db import get_db

        row = (
            get_db()
            .execute(
                "SELECT user_id,stored_name FROM documents WHERE id=?", (document_two,)
            )
            .fetchone()
        )
        user_two_id, stored_two = row["user_id"], row["stored_name"]
        assert user_two_id != user_one_id
        assert (tmp_path / "uploads" / str(user_two_id) / stored_two).is_file()
        get_db().execute(
            "INSERT INTO records(user_id,document_id,reference,person_name) VALUES(?,?,?,?)",
            (user_two_id, document_two, "PRIVATE-2", "Other Private User"),
        )
        get_db().commit()

    # User A cannot read or mutate User B's document, even by guessing its ID.
    assert one.get(f"/documents/{document_two}").status_code == 404
    assert two.get(f"/documents/{document_one}").status_code == 404
    forged = one.post(
        f"/documents/{document_two}/record",
        data={
            "csrf_token": csrf(one, "/upload"),
            "reference": "FORGED-1234",
            "person_name": "Nope",
        },
    )
    assert forged.status_code == 404
    # No document download or deletion routes exist; uploaded files are outside static serving.
    assert one.get(f"/documents/{document_two}/download").status_code == 404
    assert one.get(f"/uploads/{user_two_id}/{stored_two}").status_code == 404
    csrf_token = csrf(one, "/upload")
    assert (
        one.delete(
            f"/documents/{document_two}", data={"csrf_token": csrf_token}
        ).status_code
        == 405
    )
    assert (
        one.post(
            f"/documents/{document_two}", data={"csrf_token": csrf_token}
        ).status_code
        == 405
    )

    assert (
        one.post(
            "/upload",
            data={"file": (__import__("io").BytesIO(b"x"), "x.pdf")},
            content_type="multipart/form-data",
        ).status_code
        == 400
    )
    assert (
        one.post(
            f"/documents/{document_one}/record", data={"reference": "NO-CSRF-123"}
        ).status_code
        == 400
    )
    assert b"PRIVATE-1" not in two.get("/records").data
    assert b"PRIVATE-2" not in one.get("/records").data
    assert b"PRIVATE-1" not in two.get("/export.csv").data
    assert b"PRIVATE-2" not in one.get("/export.csv").data
    assert b"PRIVATE-1" not in two.get("/export.xlsx").data
    assert b"PRIVATE-2" not in one.get("/export.xlsx").data
    assert b"PRIVATE-1" in one.get("/records").data
    assert b"PRIVATE-2" in two.get("/records").data


def test_foreign_key_prevents_record_cross_owner_link(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key-0123456789abcdef",
            "DATABASE": str(tmp_path / "test.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        }
    )
    with app.app_context():
        from app.db import get_db

        db = get_db()
        db.execute("INSERT INTO users(email,password_hash) VALUES('a@example.com','x')")
        db.execute("INSERT INTO users(email,password_hash) VALUES('b@example.com','x')")
        doc_id = db.execute(
            "INSERT INTO documents(user_id,original_name,stored_name,file_type) VALUES(1,'a.pdf','a.pdf','pdf')"
        ).lastrowid
        import sqlite3

        try:
            db.execute(
                "INSERT INTO records(user_id,document_id) VALUES(2,?)", (doc_id,)
            )
            assert False, "cross-owner record link should fail"
        except sqlite3.IntegrityError:
            db.rollback()
