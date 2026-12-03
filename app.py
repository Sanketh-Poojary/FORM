import csv
import io
import os
from functools import wraps
from flask import (
    Flask,
    Response,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import psycopg2
from psycopg2.extras import RealDictCursor

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-in-vercel")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "12345")


def get_db_connection():
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL environment variable is not set.")
    return psycopg2.connect(db_url, cursor_factory=RealDictCursor)


def init_db():
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS form_settings (
                    id INTEGER PRIMARY KEY,
                    is_open BOOLEAN NOT NULL DEFAULT TRUE
                );
                """
            )
            cur.execute(
                """
                INSERT INTO form_settings (id, is_open)
                VALUES (1, TRUE)
                ON CONFLICT (id) DO NOTHING;
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS submissions (
                    id SERIAL PRIMARY KEY,
                    name TEXT,
                    class_name TEXT,
                    email TEXT,
                    phone TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    approved_at TIMESTAMPTZ
                );
                """
            )
        conn.commit()
    finally:
        conn.close()


def is_form_open():
    init_db()
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT is_open FROM form_settings WHERE id = 1;")
            row = cur.fetchone()
            return bool(row["is_open"]) if row else True
    finally:
        conn.close()


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)

    return decorated


@app.route("/", methods=["GET", "POST"])
def index():
    form_open = is_form_open()

    if request.method == "POST":
        if not form_open:
            flash("Submissions are currently closed by the admin.", "error")
            return redirect(url_for("index"))

        # All fields are optional; submission stays 'pending' until admin approves.
        name = (request.form.get("name") or "").strip() or None
        class_name = (request.form.get("class_name") or "").strip() or None
        email = (request.form.get("email") or "").strip() or None
        phone = (request.form.get("phone") or "").strip() or None

        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO submissions (name, class_name, email, phone, status)
                    VALUES (%s, %s, %s, %s, 'pending');
                    """,
                    (name, class_name, email, phone),
                )
            conn.commit()
        finally:
            conn.close()

        flash(
            "Submitted! Your entry is pending admin approval.",
            "success",
        )
        return redirect(url_for("index"))

    return render_template("index.html", form_open=form_open)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        password = request.form.get("password", "")
        if password == ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        flash("Invalid admin password.", "error")

    return render_template("admin.html", logged_in=False)


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("admin_login"))


@app.route("/admin", methods=["GET"])
@admin_required
def admin_dashboard():
    init_db()
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT is_open FROM form_settings WHERE id = 1;")
            setting = cur.fetchone()
            form_open = bool(setting["is_open"]) if setting else True

            cur.execute(
                """
                SELECT id, name, class_name, email, phone, status, created_at, approved_at
                FROM submissions
                ORDER BY created_at DESC, id DESC;
                """
            )
            submissions = cur.fetchall()
    finally:
        conn.close()

    return render_template(
        "admin.html",
        logged_in=True,
        form_open=form_open,
        submissions=submissions,
    )


@app.route("/admin/toggle-form", methods=["POST"])
@admin_required
def toggle_form():
    init_db()
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE form_settings
                SET is_open = NOT is_open
                WHERE id = 1
                RETURNING is_open;
                """
            )
            updated = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    state_label = "OPEN" if (updated and updated["is_open"]) else "CLOSED"
    flash(f"Form is now {state_label}.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/approve/<int:sub_id>", methods=["POST"])
@admin_required
def approve_submission(sub_id):
    init_db()
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE submissions
                SET status = 'approved', approved_at = NOW()
                WHERE id = %s;
                """,
                (sub_id,),
            )
        conn.commit()
    finally:
        conn.close()

    flash(f"Submission #{sub_id} approved.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/delete/<int:sub_id>", methods=["POST"])
@admin_required
def delete_submission(sub_id):
    init_db()
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM submissions WHERE id = %s;", (sub_id,))
        conn.commit()
    finally:
        conn.close()

    flash(f"Submission #{sub_id} deleted.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/export.csv", methods=["GET"])
@admin_required
def export_csv():
    init_db()
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, name, class_name, email, phone, status, created_at, approved_at
                FROM submissions
                ORDER BY created_at DESC, id DESC;
                """
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "ID",
            "Name",
            "Class",
            "Email",
            "Phone",
            "Status",
            "Submitted At",
            "Approved At",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"],
                r["name"] or "",
                r["class_name"] or "",
                r["email"] or "",
                r["phone"] or "",
                r["status"],
                r["created_at"].isoformat() if r["created_at"] else "",
                r["approved_at"].isoformat() if r["approved_at"] else "",
            ]
        )

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=submissions.csv"},
    )
