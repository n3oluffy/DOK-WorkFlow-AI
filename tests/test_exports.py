import csv
import io
import re

from werkzeug.security import generate_password_hash

from app import create_app
from app.db import get_db

FORMULA_TEXTS = [
    "=1+1",
    "  +1+1",
    "\t-1+1",
    "\r\n@SUM(1,1)",
    "\ufeff=2+2",
    "Legitimate text = stays unchanged",
    "Legitimate negative text - stays unchanged",
]


def logged_in_client(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "export-test-secret-0123456789abcdef",
            "DATABASE": str(tmp_path / "exports.sqlite3"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
        }
    )
    client = app.test_client()
    page = client.get("/login")
    token = (
        re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    )
    with app.app_context():
        db = get_db()
        user_id = db.execute(
            "INSERT INTO users(email,password_hash) VALUES(?,?)",
            ("export@example.test", generate_password_hash("unused-test-password")),
        ).lastrowid
        for value in FORMULA_TEXTS:
            db.execute(
                "INSERT INTO records(user_id,notes) VALUES(?,?)", (user_id, value)
            )
        db.commit()
    # Exercise real login so the export request uses an authenticated session.
    page = client.get("/login")
    token = (
        re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    )
    response = client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": "export@example.test",
            "password": "unused-test-password",
        },
    )
    assert response.status_code == 302
    return client


def test_csv_export_escapes_formula_like_cells_and_preserves_other_text(tmp_path):
    client = logged_in_client(tmp_path)
    response = client.get("/export.csv")
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
    exported_notes = [row[5] for row in rows[1:]]
    expected = ["'" + value for value in FORMULA_TEXTS[:5]] + FORMULA_TEXTS[5:]
    assert exported_notes == expected


def test_xlsx_export_writes_formula_like_values_as_literal_text(tmp_path):
    from openpyxl import load_workbook

    client = logged_in_client(tmp_path)
    response = client.get("/export.xlsx")
    assert response.status_code == 200
    workbook = load_workbook(io.BytesIO(response.data), data_only=False)
    sheet = workbook.active
    for row_number, value in enumerate(FORMULA_TEXTS, start=2):
        cell = sheet.cell(row=row_number, column=6)
        # XML spreadsheet readers normalize CR/CRLF line endings.
        if value.startswith("\r\n"):
            assert cell.value.lstrip("\r\n") == value.lstrip("\r\n")
        else:
            assert cell.value == value
        assert cell.data_type == "s"
        assert cell.number_format == "@"
