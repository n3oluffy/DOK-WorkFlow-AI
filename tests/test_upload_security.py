import io
import re
import sys
import types

from app import create_app
from app.processing import extract_text


def make_client(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "upload-test-secret-0123456789abcdef",
            "DATABASE": str(tmp_path / "upload-test.sqlite3"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "LOGIN_RATE_LIMIT": 20,
            "REGISTER_RATE_LIMIT": 20,
        }
    )
    client = app.test_client()
    password = "test-password-12345"
    page = client.get("/register")
    csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "email": "upload@example.test",
            "password": password,
            "confirm_password": password,
        },
    )
    page = client.get("/login")
    csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    client.post(
        "/login",
        data={"csrf_token": csrf, "email": "upload@example.test", "password": password},
    )
    return app, client


def test_unsupported_upload_extension_is_rejected_without_a_document(tmp_path):
    app, client = make_client(tmp_path)
    response = client.post(
        "/upload",
        data={
            "csrf_token": _csrf(client),
            "file": (io.BytesIO(b"not an allowed file"), "notes.txt"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    with app.app_context():
        from app.db import get_db

        assert get_db().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def _csrf(client):
    page = client.get("/upload")
    return re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()


def test_upload_filename_is_sanitized_and_stored_under_user_folder(tmp_path):
    app, client = make_client(tmp_path)
    response = client.post(
        "/upload",
        data={
            "csrf_token": _csrf(client),
            "file": (io.BytesIO(b"invalid pdf"), "../../escape.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    with app.app_context():
        from app.db import get_db

        row = (
            get_db()
            .execute(
                "SELECT user_id,original_name,stored_name,status,extracted_text FROM documents"
            )
            .fetchone()
        )
        assert row["original_name"] == "escape.pdf"
        assert "/" not in row["stored_name"] and "\\" not in row["stored_name"]
        path = tmp_path / "uploads" / str(row["user_id"]) / row["stored_name"]
        assert path.is_file()
        assert row["status"] == "needs_review"
        assert "PDF text extraction failed." in row["extracted_text"]
        assert str(tmp_path) not in row["extracted_text"]
    assert not (tmp_path / "escape.pdf").exists()


def test_filename_that_loses_its_extension_after_sanitizing_is_rejected(tmp_path):
    app, client = make_client(tmp_path)
    response = client.post(
        "/upload",
        data={"csrf_token": _csrf(client), "file": (io.BytesIO(b"invalid"), "..pdf")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    with app.app_context():
        from app.db import get_db

        assert get_db().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def test_request_over_16_mib_is_rejected(tmp_path):
    app, client = make_client(tmp_path)
    payload = io.BytesIO(b"x" * (16 * 1024 * 1024))
    response = client.post(
        "/upload",
        data={"csrf_token": _csrf(client), "file": (payload, "large.pdf")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 413
    with app.app_context():
        from app.db import get_db

        assert get_db().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def test_pdf_page_limit_is_checked_before_text_extraction(monkeypatch, tmp_path):
    fake_pdf = types.ModuleType("pypdf")

    class Reader:
        def __init__(self, path, strict=True):
            self.pages = [object()] * 501

    fake_pdf.PdfReader = Reader
    monkeypatch.setitem(sys.modules, "pypdf", fake_pdf)
    text, status = extract_text(str(tmp_path / "ignored.pdf"), "pdf")
    assert status == "needs_review"
    assert "500-page processing limit" in text


def test_malformed_pdf_returns_a_generic_processing_error(tmp_path):
    path = tmp_path / "malformed.pdf"
    path.write_bytes(b"not a valid PDF")

    text, status = extract_text(str(path), "pdf")

    assert status == "needs_review"
    assert (
        text
        == "PDF text extraction failed. The file may be damaged or password-protected."
    )
    assert str(tmp_path) not in text


def test_ocr_has_pixel_limit_and_timeout(monkeypatch, tmp_path):
    class ImageStub:
        def __init__(self, width, height):
            self.width, self.height = width, height

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    image_module = types.SimpleNamespace(open=lambda _path: ImageStub(100, 100))
    pil = types.ModuleType("PIL")
    pil.Image = image_module
    ocr = types.ModuleType("pytesseract")
    calls = []
    ocr.image_to_string = lambda image, timeout: calls.append(timeout) or "recognized"
    monkeypatch.setitem(sys.modules, "PIL", pil)
    monkeypatch.setitem(sys.modules, "pytesseract", ocr)
    assert extract_text(str(tmp_path / "small.png"), "png") == (
        "recognized",
        "processed",
    )
    assert calls == [30]

    image_module.open = lambda _path: ImageStub(10_000, 5_000)
    text, status = extract_text(str(tmp_path / "large.png"), "png")
    assert status == "needs_review"
    assert "pixel processing limit" in text
    assert calls == [30]


def test_malformed_ocr_image_and_timeout_return_generic_errors(monkeypatch, tmp_path):
    class ImageStub:
        width = 10
        height = 10

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    image_module = types.SimpleNamespace(
        open=lambda _path: ImageStub(),
        DecompressionBombError=type("DecompressionBombError", (Exception,), {}),
    )
    pil = types.ModuleType("PIL")
    pil.Image = image_module
    ocr = types.ModuleType("pytesseract")

    def timeout(_image, timeout):
        raise RuntimeError(f"Tesseract process timeout after {timeout} seconds")

    ocr.image_to_string = timeout
    monkeypatch.setitem(sys.modules, "PIL", pil)
    monkeypatch.setitem(sys.modules, "pytesseract", ocr)
    text, status = extract_text(str(tmp_path / "timeout.png"), "png")
    assert status == "needs_review"
    assert text == "OCR failed. The image may be damaged or exceed processing limits."
    assert str(tmp_path) not in text

    def unreadable(_path):
        raise OSError("private path detail")

    image_module.open = unreadable
    text, status = extract_text(str(tmp_path / "malformed.png"), "png")
    assert status == "needs_review"
    assert text == "OCR failed. The image may be damaged or exceed processing limits."
    assert str(tmp_path) not in text
