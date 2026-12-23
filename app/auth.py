import hmac
import re
import secrets
import sqlite3
import time
from functools import wraps

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, rate_limit_bucket

bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,63}$")


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf():
    expected = session.get("_csrf_token", "")
    supplied = request.form.get("csrf_token", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        abort(400, description="Invalid CSRF token.")


def load_current_user():
    user_id = session.get("user_id")
    g.user = None
    if user_id is not None:
        g.user = (
            get_db()
            .execute(
                "SELECT id,email FROM users WHERE id=? AND is_active=1", (user_id,)
            )
            .fetchone()
        )
        if g.user is None:
            session.clear()
    return g.user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if load_current_user() is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def _consume_attempt(email, address, registration=False):
    db = get_db()
    now = time.time()
    bucket = rate_limit_bucket(email, address)
    prefix = "REGISTER" if registration else "LOGIN"
    window = current_app.config[f"{prefix}_RATE_WINDOW"]
    maximum = current_app.config[f"{prefix}_RATE_LIMIT"]
    cooldown = current_app.config[f"{prefix}_RATE_COOLDOWN"]
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute(
            "DELETE FROM login_attempts WHERE blocked_until < ? AND window_started < ?",
            (now, now - max(window, cooldown) * 2),
        )
        row = db.execute(
            "SELECT * FROM login_attempts WHERE bucket=?", (bucket,)
        ).fetchone()
        if row and row["blocked_until"] > now:
            db.commit()
            return False
        if row and row["blocked_until"]:
            # Start a fresh window after the cooldown rather than extending a
            # block on every request until the original window rolls over.
            row = None
        if row is None or now - row["window_started"] >= window:
            attempts, started = 1, now
        else:
            attempts, started = row["attempts"] + 1, row["window_started"]
        blocked_until = now + cooldown if attempts > maximum else 0
        db.execute(
            "INSERT INTO login_attempts(bucket,window_started,attempts,blocked_until) VALUES(?,?,?,?) ON CONFLICT(bucket) DO UPDATE SET window_started=excluded.window_started,attempts=excluded.attempts,blocked_until=excluded.blocked_until",
            (bucket, started, attempts, blocked_until),
        )
        db.commit()
        return attempts <= maximum
    except Exception:
        db.rollback()
        raise


def _clear_attempts(email, address):
    get_db().execute(
        "DELETE FROM login_attempts WHERE bucket=?",
        (rate_limit_bucket(email, address),),
    )
    get_db().commit()


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        validate_csrf()
        email = request.form.get("email", "").strip().casefold()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not _consume_attempt("registration", request.remote_addr, registration=True):
            flash("Registration is temporarily unavailable. Try again later.", "error")
            return render_template("register.html"), 429
        if not EMAIL_RE.fullmatch(email) or len(email) > 254:
            flash("Enter a valid email address.", "error")
            return render_template("register.html"), 400
        if len(password) < 12 or len(password) > 1024:
            flash("Use a password between 12 and 1024 characters.", "error")
            return render_template("register.html"), 400
        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("register.html"), 400
        try:
            get_db().execute(
                "INSERT INTO users(email,password_hash) VALUES(?,?)",
                (email, generate_password_hash(password, method="scrypt")),
            )
            get_db().commit()
        except sqlite3.IntegrityError:
            get_db().rollback()
            flash("Unable to create an account with those details.", "error")
            return render_template("register.html"), 400
        flash("Account created. You can now sign in.", "success")
        return redirect(url_for("auth.login"))
    return render_template("register.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if load_current_user() is not None:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        validate_csrf()
        email = request.form.get("email", "").strip().casefold()[:254]
        password = request.form.get("password", "")
        allowed = _consume_attempt(email, request.remote_addr)
        if not allowed:
            flash("Email or password is incorrect.", "error")
            return render_template("login.html"), 429
        user = (
            get_db()
            .execute(
                "SELECT id,password_hash,is_active FROM users WHERE email=?", (email,)
            )
            .fetchone()
        )
        # Hash a fixed dummy password for unknown users to reduce timing leaks.
        valid = (
            check_password_hash(user["password_hash"], password)
            if user
            else check_password_hash(
                current_app.config["DUMMY_PASSWORD_HASH"], password
            )
        )
        if not user or not user["is_active"] or not valid:
            flash("Email or password is incorrect.", "error")
            return render_template("login.html"), 400
        _clear_attempts(email, request.remote_addr)
        session.clear()
        session.permanent = True
        session["user_id"] = user["id"]
        csrf_token()
        return redirect(url_for("main.dashboard"))
    return render_template("login.html")


@bp.post("/logout")
@login_required
def logout():
    validate_csrf()
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("auth.login"))
