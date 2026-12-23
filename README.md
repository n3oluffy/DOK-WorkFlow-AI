# DOK WorkFlow AI

DOK WorkFlow AI is a local-first Flask application for extracting and reviewing information from PDF and image documents. Users register individual accounts; each user’s documents, reviewed records, and exports are isolated from other users.

> **Important:** This is an independent prototype, not an official DOK Solutions product or a company-connected service. Do not upload customer, employee, insurance, financial, confidential, or otherwise sensitive company information without explicit approval of the application, its storage, and its data handling.

## Features

- Email registration, login, and logout with Werkzeug `scrypt` password hashes.
- CSRF protection, persistent login and registration throttling, and eight-hour absolute sessions.
- Per-user document, record, dashboard, and export isolation.
- PDF text extraction and optional local OCR for image uploads.
- Human review, basic email/phone validation, and per-user duplicate-reference checks.
- CSV and Excel exports of the signed-in user’s records.
- A 16 MiB request body limit, bounded PDF/image processing, and randomized stored upload names.

## Windows PowerShell installation

From the project directory, create and activate a virtual environment, then install the development and application dependencies:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

Generate a fresh secret for this PowerShell process and start the local server:

```powershell
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))").Trim()
python run.py
```

Open `http://127.0.0.1:5000` and choose **Create an account**. `SECRET_KEY` is required and must contain at least 32 characters. The command above creates a high-entropy key for the current local PowerShell process.

`.env.example` is a safe template only. The application does not load `.env` files automatically; set environment variables in the process or configure them through your deployment environment.

## Production deployment

Use a high-entropy `SECRET_KEY` generated with a cryptographically secure random generator. Store it in your deployment secret manager, never in source control or an image. Keep the same key across application restarts and all workers/instances serving the same application. Rotating the key invalidates existing signed session cookies and signs users out.

Production must use HTTPS and set `SESSION_COOKIE_SECURE=true`. This flag makes browsers send the session cookie only over HTTPS. The default `run.py` server is for local development; deploy behind HTTPS using a production WSGI server.

`DATABASE` and `UPLOAD_FOLDER` are Flask configuration values. The application does not read process environment variables with those names directly. By default, the database is `instance/workflow.sqlite3` and uploads are in `instance/uploads/`. Configure these Flask values to absolute paths in your deployment configuration, or mount durable storage at the `instance/` directory. If you run multiple workers, they must share the same database and upload storage as well as the same `SECRET_KEY`.

Restrict database and upload directory permissions to the application service account and authorized operators. The application does not encrypt data at rest; use encrypted storage and protect backups with equivalent access controls. Back up the SQLite database and uploads together using a SQLite-consistent backup procedure, and test restoring both.

## Optional image OCR on Windows

The Python packages Pillow and `pytesseract` are installed with the requirements. OCR also needs the Tesseract executable, which is a separate system dependency and is not installed by pip. Install a current 64-bit Windows build using the [UB Mannheim Tesseract Windows instructions](https://github.com/UB-Mannheim/tesseract/wiki). During setup, include the English language data or the language data your documents need. Add the Tesseract installation directory (commonly `C:\Program Files\Tesseract-OCR`) to `PATH`, open a new PowerShell window, and verify it with:

```powershell
tesseract --version
```

If Tesseract is not available, image uploads remain available for manual review. OCR is limited to 40 million pixels and a 30-second process timeout. PDF processing is limited to 500 pages and one million extracted characters. These limits reduce resource use; they do not replace malware scanning or an operational review for sensitive deployments.

## Sessions and exports

Successful logins create permanent Flask sessions with an **eight-hour absolute expiry**. Requests do not extend that expiry. Session cookies use `HttpOnly` and `SameSite=Lax`; the `Secure` flag is enabled when `SESSION_COOKIE_SECURE=true` and should be enabled whenever HTTPS is used. Flask stores these signed sessions in the client cookie, so logout clears the current browser's cookie but cannot revoke a copied cookie; a copied cookie can remain valid until its eight-hour expiry, the signing key is rotated, or the account is deactivated. The application does not currently provide server-side session revocation.

CSV has no typed text cells, so formula-like values beginning with `=`, `+`, `-`, or `@` (including after leading whitespace or control characters) receive a leading apostrophe in the CSV export. XLSX exports store user text as literal string cells. The stored record data is not changed.

## Database and local files

The SQLite database and uploaded documents are stored under `instance/`. Uploads use per-user directories and random stored names; the application has no direct document-download endpoint. Database reads and writes for application records are scoped to the signed-in user, and record/document ownership is also constrained in the schema.

Schema version 2 migration runs idempotently at startup. Legacy ownerless data is assigned to a disabled account and is not exposed to new users. Legacy uploads are copied under `instance/uploads/_legacy/` when available, with the original files retained. Orphaned legacy record/document references are kept as records with no document link. Back up the database and uploads before upgrading. There is no in-app legacy-data reassignment interface.

## Tests and security checks

Run the test suite from the project root:

```powershell
python -m pytest -q
```

Tests use temporary databases and upload directories. Optional development security checks are:

```powershell
python -m bandit -r app
python -m pip_audit
python -m ruff check app tests
```

Install these tools separately if they are not present in your development environment. Dependency audit results depend on the package index and date the audit is run.

## Security limitations

- **Known Pillow advisory (CVE-2026-137940 / [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)):** The reviewed environment has Pillow 13.0.0 installed, and the advisory identifies versions through 13.0.0 as affected. As of 2026-12-23, no patched PyPI release has been confirmed. The issue concerns `ImageMath` integer division or modulo on specially crafted image data. This project does not directly call `PIL.ImageMath`, but that does not remove the dependency advisory or establish that Pillow is vulnerability-free.
- Use a production WSGI server and HTTPS before network exposure; never expose the built-in Flask development server.
- This prototype does not provide email verification, password reset, MFA, account recovery, encryption at rest, audit logging, retention controls, or malware scanning.
- Login throttling keys on normalized account identifier and the connection’s remote address. If deploying behind a proxy, trust forwarded addresses only from a configured trusted proxy boundary.
- Uploaded documents and extracted values may be sensitive. They remain stored locally and are not encrypted by this application.
- A person must verify extracted fields against the source document.

## Project structure

```text
app/
  __init__.py       Flask application factory and security configuration
  auth.py           Registration, login, logout, sessions, and throttling
  db.py             SQLite schema, migration, and connection helpers
  processing.py     Bounded text extraction, suggestions, and validation
  routes.py         Owner-scoped upload, review, records, and exports
  templates/        HTML pages
  static/           Stylesheets
tests/              Authentication, authorization, export, upload, and processing tests
instance/           Local database and uploads (ignored by Git)
run.py              Local development entry point
```

## License

MIT. See `LICENSE`.
