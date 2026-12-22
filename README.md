# DOK WorkFlow AI

A local-first document workflow app built with Flask. Users can register individual accounts; each account has private documents and records. The app supports PDF text extraction, optional local OCR for images, human-reviewed record entry, basic validation, duplicate-reference checks, and CSV/Excel exports.

> **Important:** This is an independent prototype, not an official DOK Solutions product and not connected to any company platform. Do not upload customer, employee, insurance, financial, confidential, or otherwise sensitive company information. Use synthetic/sample files until your employer has explicitly approved the tool, its storage, and its data handling.

## Features

- Email registration, login, logout, CSRF protection, and persistent login/registration throttling.
- Per-user private document and record views, exports, and upload directories.
- Upload PDF, PNG, JPG/JPEG and TIFF files (16 MB maximum).
- Extract selectable PDF text using `pypdf`.
- Optional local OCR for images using Pillow, `pytesseract`, and the Tesseract system application.
- Suggest email, phone and reference fields from extracted text, then require human review before saving.
- Export the signed-in user's saved records to Excel (`.xlsx`) or CSV.

## Quick start (Windows PowerShell)

1. Install Python 3.10 or newer and create/activate a virtual environment.
2. Install dependencies with `pip install -r requirements.txt`.
3. Set a strong secret in the environment. Generate a suitable random value with `python -c "import secrets; print(secrets.token_hex(32))"`, then set it in PowerShell:

   ```powershell
   $env:SECRET_KEY = '<generated-random-value>'
   ```

4. Start the local app with `python run.py`, then open `http://127.0.0.1:5000` and create an account.

`SECRET_KEY` is required; the app refuses to start without it. For HTTPS deployments set `SESSION_COOKIE_SECURE=true`. Keep the real secret outside source control and do not put it in a committed `.env` file.

## Data and migrations

The SQLite database is stored under `instance/`. New uploads are stored under `instance/uploads/<user-id>/`. The application scopes document and record queries, writes, and exports to the signed-in user.

Database schema version 2 is applied automatically and idempotently. If an older ownerless database is found, existing rows are assigned to a disabled legacy account and are not visible to newly registered users. Existing upload files are copied under `instance/uploads/_legacy/` where available; original files are retained. An operator must explicitly reassign legacy data if it should become accessible to a real account. Back up the database and upload directory before upgrading.

## Security notes

- This prototype is not production-hardened. Use HTTPS and secure deployment configuration before any network exposure.
- Passwords are stored using Werkzeug's `scrypt` password hashing. Flask sessions use a signed cookie and the secret key must remain confidential.
- Login throttling is stored in SQLite and keys on normalized account identifier plus the connection's remote address. If deployed behind a proxy, configure a trusted proxy boundary before relying on client IP rate limiting; arbitrary forwarded headers must not be trusted.
- There is no email verification, password reset, MFA, account recovery, or administrative legacy-data reassignment interface.
- There is no encryption-at-rest, audit trail, retention policy, malware scanning, or company-system integration.
- Extracted values can be wrong. A person must verify every field against the source document.

## Tests

Run `pytest` from the project root. Tests use temporary SQLite databases and upload folders.

## Project structure

```text
app/
  __init__.py       Flask app factory and security configuration
  auth.py           Registration, login, logout, sessions and throttling
  db.py             SQLite schema, migration and connection helpers
  processing.py     Text extraction, field suggestions and validation
  routes.py         Owner-scoped upload, review, records and exports
  templates/        HTML pages
  static/           Stylesheets
instance/           Local uploads and database (not committed)
tests/              Authentication, authorization and processing tests
run.py              Development entry point
```

## License

MIT. See `LICENSE`.
