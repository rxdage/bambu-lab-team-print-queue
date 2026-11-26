import hashlib
import hmac
import io
import os
import secrets
import time
from datetime import timedelta
from pathlib import Path

from flask import (
    Flask,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from . import notice, workflow
from .packages import inspect_package
from .store import connect, data_path, initialize, transaction

JOB = """SELECT j.*, u.name AS owner_name, n.state AS notice_state FROM jobs j
         JOIN users u ON u.id=j.owner LEFT JOIN notices n ON n.job=j.id"""


def field(name, limit, required=True):
    value = request.form.get(name, "").strip()
    if (required and not value) or len(value) > limit:
        abort(400, "请填写所需内容，并检查文字长度。")
    return value


def create_app(path=None):
    app = Flask(__name__)
    path = Path(path) if path else data_path()
    app.config.update(
        SECRET_KEY=initialize(path),
        MAX_CONTENT_LENGTH=65 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("PLATE_COOKIE_SECURE") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    dummy_password = generate_password_hash(secrets.token_urlsafe())

    @app.before_request
    def load_user():
        if request.endpoint in ("static", "health") or request.endpoint is None:
            return
        g.db = connect(path)
        g.user = g.db.execute(
            "SELECT id,name,role,recipient FROM users WHERE id=? AND session_version=?",
            (session.get("uid"), session.get("version")),
        ).fetchone()
        if request.endpoint == "snapshot":
            return
        if not g.user and request.endpoint != "login":
            return redirect(url_for("login"))
        if request.method == "POST":
            received = request.form.get("csrf", "")
            if not received or not secrets.compare_digest(
                received.encode(), session.get("csrf", "").encode()
            ):
                abort(403, "表单已过期，请刷新页面。")

    @app.teardown_appcontext
    def close_db(error=None):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'; object-src 'none'"
        )
        return response

    @app.context_processor
    def helpers():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return {
            "csrf": session["csrf"],
            "labels": workflow.LABELS,
            "permitted": workflow.permitted,
            "feishu": notice.configured(),
        }

    @app.errorhandler(HTTPException)
    def error(error):
        return render_template("error.html", error=error), error.code

    @app.get("/healthz")
    def health():
        db = connect(path)
        try:
            db.execute("SELECT 1 FROM settings WHERE name='station'").fetchone()
        finally:
            db.close()
        return {"status": "ok"}

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html")
        name, password = field("name", 60), request.form.get("password", "")
        now = int(time.time())
        client = request.remote_addr or ""
        with transaction(g.db):
            g.db.execute("DELETE FROM attempts WHERE stamp<?", (now - 300,))
            count = g.db.execute(
                "SELECT count(*) FROM attempts WHERE client=? AND name=?",
                (client, name),
            ).fetchone()[0]
            if count >= 8:
                abort(429, "尝试次数过多，请稍后再试。")
            attempt = g.db.execute(
                "INSERT INTO attempts(client,name,stamp) VALUES (?,?,?)",
                (client, name, now),
            ).lastrowid
        user = g.db.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
        if (
            len(password) > 256
            or not check_password_hash(
                user["password"] if user else dummy_password, password
            )
            or not user
        ):
            abort(401, "用户名或密码有误。")
        g.db.execute("DELETE FROM attempts WHERE rowid=?", (attempt,))
        session.clear()
        session.permanent = True
        session["uid"] = user["id"]
        session["version"] = user["session_version"]
        return redirect(url_for("board"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def board():
        rows = g.db.execute(
            JOB
            + " WHERE j.state IN ('reserved','printing','pickup','queued') ORDER BY j.id"
        ).fetchall()
        active = next((row for row in rows if row["state"] in workflow.ACTIVE), None)
        waiting = [row for row in rows if row["state"] == "queued"]
        history = g.db.execute(
            JOB + " WHERE j.state IN ('closed','cancelled') ORDER BY j.id DESC LIMIT 30"
        ).fetchall()
        station = g.db.execute(
            "SELECT value FROM settings WHERE name='station'"
        ).fetchone()[0]
        return render_template(
            "board.html",
            active=active,
            waiting=waiting,
            history=history,
            station=station,
            submission=secrets.token_hex(16),
        )

    @app.post("/station")
    def station():
        if g.user["role"] != "operator":
            abort(403)
        g.db.execute(
            "UPDATE settings SET value=? WHERE name='station'", (field("setup", 500),)
        )
        return redirect(url_for("board"))

    @app.post("/jobs")
    def submit():
        title, setup = field("title", 80), field("setup", 400)
        key = field("submission", 64)
        item = request.files.get("file")
        if not item:
            abort(400, "请选择打印文件。")
        filename = item.filename.replace("\\", "/").split("/")[-1]
        if len(filename) > 160 or any(ord(c) < 32 for c in filename):
            abort(400, "文件名无效。")
        try:
            sliced = inspect_package(item.stream, filename)
        except ValueError as exc:
            abort(400, str(exc))
        body = item.stream.read(64 * 1024 * 1024 + 1)
        if len(body) > 64 * 1024 * 1024:
            abort(413)
        notify = request.form.get("notify") == "yes"
        if notify and not (g.user["recipient"] and notice.configured()):
            abort(400, "请先配置飞书收件人。")
        with transaction(g.db):
            previous = g.db.execute(
                "SELECT job FROM submissions WHERE owner=? AND nonce=?",
                (g.user["id"], key),
            ).fetchone()
            if previous:
                return redirect(url_for("detail", job_id=previous[0]))
            job_id = g.db.execute(
                """INSERT INTO jobs(owner,title,setup,filename,digest,sliced,notify)
                                    VALUES (?,?,?,?,?,?,?)""",
                (
                    g.user["id"],
                    title,
                    setup,
                    filename,
                    hashlib.sha256(body).hexdigest(),
                    sliced,
                    notify,
                ),
            ).lastrowid
            g.db.execute("INSERT INTO files VALUES (?,?)", (job_id, body))
            g.db.execute(
                "INSERT INTO submissions VALUES (?,?,?)", (g.user["id"], key, job_id)
            )
            workflow.event(g.db, job_id, g.user["id"], "queued")
        return redirect(url_for("detail", job_id=job_id))

    def get_job(job_id):
        job = g.db.execute(JOB + " WHERE j.id=?", (job_id,)).fetchone()
        if not job:
            abort(404)
        return job

    @app.get("/jobs/<int:job_id>")
    def detail(job_id):
        job = get_job(job_id)
        private = workflow.permitted(g.user, job)
        first = workflow.head(g.db)
        busy = g.db.execute(
            "SELECT 1 FROM jobs WHERE state IN ('reserved','printing','pickup')"
        ).fetchone()
        lessons = g.db.execute(
            "SELECT * FROM lessons WHERE job=? AND (shared OR ?) ORDER BY id",
            (job_id, private),
        ).fetchall()
        events = g.db.execute(
            """SELECT e.state,e.stamp,u.name FROM events e JOIN users u ON u.id=e.actor
                                WHERE job=? ORDER BY e.id""",
            (job_id,),
        ).fetchall()
        return render_template(
            "job.html",
            job=job,
            private=private,
            first=first,
            busy=busy,
            events=events,
            lessons=lessons,
        )

    @app.get("/jobs/<int:job_id>/file")
    def download(job_id):
        job = get_job(job_id)
        if not workflow.permitted(g.user, job):
            abort(403, "仅提交人和值班员可下载工程。")
        body = g.db.execute("SELECT body FROM files WHERE job=?", (job_id,)).fetchone()
        return send_file(
            io.BytesIO(body[0]),
            as_attachment=True,
            download_name=job["filename"],
            mimetype="application/octet-stream",
        )

    @app.post("/jobs/<int:job_id>/<action>")
    def update(job_id, action):
        next_id = field("next_id", 12, False)
        if next_id and (not next_id.isascii() or not next_id.isdigit()):
            abort(400)
        if action in ("reserve", "clear") and request.form.get("onsite") != "yes":
            abort(400, "请在设备旁核对板面、喷嘴和用料。")
        with transaction(g.db):
            workflow.advance(
                g.db, job_id, g.user, action, int(next_id) if next_id else None
            )
        return redirect(url_for("detail", job_id=int(next_id) if next_id else job_id))

    @app.post("/jobs/<int:job_id>/feedback")
    def feedback(job_id):
        job = get_job(job_id)
        if not workflow.permitted(g.user, job):
            abort(403)
        if job["state"] not in ("pickup", "closed"):
            abort(409, "待本单结束后记录实物反馈。")
        values = [
            field("part", 80),
            field("observed", 600),
            field("scope", 400),
            field("advice", 400),
        ]
        share = request.form.get("shared") == "yes"
        g.db.execute(
            """INSERT INTO lessons(job,author,part,observed,scope,advice,shared)
                        VALUES (?,?,?,?,?,?,?)""",
            (job_id, g.user["id"], *values, share),
        )
        return redirect(url_for("detail", job_id=job_id))

    def shared_lessons():
        return [
            dict(row)
            for row in g.db.execute("""SELECT job,part,observed,scope,advice,stamp
                                                     FROM lessons WHERE shared=1 ORDER BY id DESC""")
        ]

    @app.get("/lessons")
    def lessons():
        return render_template("lessons.html", lessons=shared_lessons())

    @app.get("/api/snapshot")
    def snapshot():
        secret = os.getenv("PLATE_SYNC_TOKEN", "")
        auth = request.headers.get("Authorization", "")
        if not g.user and not (
            len(secret) >= 32
            and hmac.compare_digest(auth.encode(), ("Bearer " + secret).encode())
        ):
            abort(401)
        station = g.db.execute(
            "SELECT value FROM settings WHERE name='station'"
        ).fetchone()[0]
        jobs = g.db.execute(
            "SELECT id,state FROM jobs WHERE state IN ('queued','reserved','printing','pickup') ORDER BY id"
        )
        return jsonify(
            station=station, queue=[dict(row) for row in jobs], lessons=shared_lessons()
        )

    return app
