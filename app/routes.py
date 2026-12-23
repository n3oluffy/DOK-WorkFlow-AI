import csv
import io
import unicodedata
import uuid
from pathlib import Path

from flask import (
    Blueprint,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from werkzeug.utils import secure_filename

from .auth import login_required
from .db import get_db
from .processing import extract_text, suggest_fields, validate_record

bp = Blueprint("main", __name__)
FIELDS = ("reference", "person_name", "email", "phone", "notes")


def allowed(name):
    return (
        isinstance(name, str)
        and Path(name).suffix.lower().lstrip(".")
        in current_app.config["ALLOWED_EXTENSIONS"]
    )


def _formula_like(value):
    """Whether a string could be interpreted as a spreadsheet formula."""
    if not isinstance(value, str):
        return False
    for char in value:
        if char.isspace() or unicodedata.category(char) in {"Cc", "Cf"}:
            continue
        return char in "=+-@"
    return False


def _safe_csv_value(value):
    # CSV has no text cell type. A leading apostrophe makes Excel treat these
    # values as literal text while retaining the original text after the mark.
    return "'" + value if _formula_like(value) else value


def _append_xlsx_row(sheet, values):
    sheet.append(list(values))
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            # openpyxl otherwise serializes leading '=' strings as formulas.
            # Set the cell to a string explicitly, preserving its exact value.
            cell.data_type = "s"
            cell.number_format = "@"


@bp.get("/")
@login_required
def dashboard():
    db = get_db()
    docs = db.execute(
        "SELECT * FROM documents WHERE user_id=? ORDER BY id DESC LIMIT 8",
        (g.user["id"],),
    ).fetchall()
    total_docs = db.execute(
        "SELECT COUNT(*) n FROM documents WHERE user_id=?", (g.user["id"],)
    ).fetchone()["n"]
    total_records = db.execute(
        "SELECT COUNT(*) n FROM records WHERE user_id=?", (g.user["id"],)
    ).fetchone()["n"]
    review = db.execute(
        "SELECT COUNT(*) n FROM documents WHERE user_id=? AND status='needs_review'",
        (g.user["id"],),
    ).fetchone()["n"]
    return render_template(
        "dashboard.html",
        docs=docs,
        total_docs=total_docs,
        total_records=total_records,
        review=review,
    )


@bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Select a document first.", "error")
            return redirect(url_for("main.upload"))
        if not allowed(file.filename):
            flash(
                "Unsupported file type. Use PDF, PNG, JPG, JPEG, TIF or TIFF.", "error"
            )
            return redirect(url_for("main.upload"))
        original = secure_filename(file.filename)
        if not original or not allowed(original):
            flash("Unsupported or unsafe filename.", "error")
            return redirect(url_for("main.upload"))
        suffix = Path(original).suffix.lower().lstrip(".")
        stored = f"{uuid.uuid4().hex}.{suffix}"
        user_folder = Path(current_app.config["UPLOAD_FOLDER"]) / str(g.user["id"])
        user_folder.mkdir(parents=True, exist_ok=True)
        path = user_folder / stored
        file.save(path)
        text, status = extract_text(str(path), suffix)
        db = get_db()
        cur = db.execute(
            "INSERT INTO documents(user_id,original_name,stored_name,file_type,extracted_text,status) VALUES(?,?,?,?,?,?)",
            (g.user["id"], original, stored, suffix, text, status),
        )
        db.commit()
        flash(
            "Document uploaded. Review the extracted text and suggested fields before saving a record.",
            "success",
        )
        return redirect(url_for("main.document_detail", document_id=cur.lastrowid))
    return render_template("upload.html")


@bp.get("/documents/<int:document_id>")
@login_required
def document_detail(document_id):
    db = get_db()
    doc = db.execute(
        "SELECT * FROM documents WHERE id=? AND user_id=?", (document_id, g.user["id"])
    ).fetchone()
    if not doc:
        return "Document not found", 404
    suggestion = suggest_fields(doc["extracted_text"])
    return render_template("document.html", doc=doc, suggestion=suggestion)


@bp.post("/documents/<int:document_id>/record")
@login_required
def save_record(document_id):
    db = get_db()
    doc = db.execute(
        "SELECT id FROM documents WHERE id=? AND user_id=?", (document_id, g.user["id"])
    ).fetchone()
    if not doc:
        return "Document not found", 404
    data = {k: request.form.get(k, "").strip() for k in FIELDS}
    errors = validate_record(data)
    if errors:
        for error in errors:
            flash(error, "error")
        return redirect(url_for("main.document_detail", document_id=document_id))
    duplicate = (
        db.execute(
            "SELECT id FROM records WHERE user_id=? AND reference=? AND reference<>? LIMIT 1",
            (g.user["id"], data["reference"], ""),
        ).fetchone()
        if data["reference"]
        else None
    )
    if duplicate:
        flash(
            f"Possible duplicate reference. Existing record #{duplicate['id']}. No record was saved.",
            "error",
        )
        return redirect(url_for("main.document_detail", document_id=document_id))
    db.execute(
        "INSERT INTO records(user_id,document_id,reference,person_name,email,phone,notes) VALUES(?,?,?,?,?,?,?)",
        (g.user["id"], document_id, *[data[k] for k in FIELDS]),
    )
    db.execute(
        "UPDATE documents SET status='recorded' WHERE id=? AND user_id=?",
        (document_id, g.user["id"]),
    )
    db.commit()
    flash("Record saved successfully.", "success")
    return redirect(url_for("main.records"))


@bp.get("/records")
@login_required
def records():
    rows = (
        get_db()
        .execute(
            "SELECT r.*, d.original_name FROM records r LEFT JOIN documents d ON d.id=r.document_id AND d.user_id=r.user_id WHERE r.user_id=? ORDER BY r.id DESC",
            (g.user["id"],),
        )
        .fetchall()
    )
    return render_template("records.html", records=rows)


@bp.get("/export.csv")
@login_required
def export_csv():
    rows = (
        get_db()
        .execute(
            "SELECT r.id,r.reference,r.person_name,r.email,r.phone,r.notes,r.created_at,d.original_name FROM records r LEFT JOIN documents d ON d.id=r.document_id AND d.user_id=r.user_id WHERE r.user_id=? ORDER BY r.id",
            (g.user["id"],),
        )
        .fetchall()
    )
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(
        [
            "ID",
            "Reference",
            "Name",
            "Email",
            "Phone",
            "Notes",
            "Created at",
            "Source document",
        ]
    )
    for r in rows:
        writer.writerow([_safe_csv_value(value) for value in r])
    mem = io.BytesIO(stream.getvalue().encode("utf-8-sig"))
    mem.seek(0)
    return send_file(
        mem,
        mimetype="text/csv",
        as_attachment=True,
        download_name="dok-workflow-records.csv",
    )


@bp.get("/export.xlsx")
@login_required
def export_xlsx():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        flash(
            "Excel export dependency is unavailable. Install requirements.txt.", "error"
        )
        return redirect(url_for("main.records"))
    rows = (
        get_db()
        .execute(
            "SELECT r.id,r.reference,r.person_name,r.email,r.phone,r.notes,r.created_at,d.original_name FROM records r LEFT JOIN documents d ON d.id=r.document_id AND d.user_id=r.user_id WHERE r.user_id=? ORDER BY r.id",
            (g.user["id"],),
        )
        .fetchall()
    )
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Reviewed records"
    _append_xlsx_row(
        sheet,
        [
            "ID",
            "Reference",
            "Name",
            "Email",
            "Phone",
            "Notes",
            "Created at",
            "Source document",
        ],
    )
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243B70")
    for row in rows:
        _append_xlsx_row(sheet, list(row))
    for column in sheet.columns:
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(
            max(max(len(str(c.value or "")) for c in column) + 2, 14), 48
        )
    memory = io.BytesIO()
    workbook.save(memory)
    memory.seek(0)
    return send_file(
        memory,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="dok-workflow-records.xlsx",
    )


@bp.get("/health")
def health():
    return {"status": "ok", "app": "DOK WorkFlow AI"}
