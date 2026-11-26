import uuid

from werkzeug.exceptions import Conflict, Forbidden, NotFound

ACTIVE = ("reserved", "printing", "pickup")
LABELS = {
    "queued": "等待排队",
    "reserved": "待 Studio 开打",
    "printing": "打印中",
    "pickup": "待取件清盘",
    "closed": "已取件",
    "cancelled": "已撤单",
}


def permitted(user, job):
    return user["role"] == "operator" or user["id"] == job["owner"]


def head(db):
    return db.execute(
        "SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1"
    ).fetchone()


def event(db, job_id, user_id, state):
    db.execute(
        "INSERT INTO events(job,actor,state) VALUES (?,?,?)", (job_id, user_id, state)
    )


def move(db, job, user, state):
    db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job["id"]))
    event(db, job["id"], user["id"], state)


def advance(db, job_id, actor, action, next_id=None):
    """Caller owns a BEGIN IMMEDIATE transaction through every check and state change."""
    job = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        raise NotFound()
    if not permitted(actor, job):
        raise Forbidden("仅本单提交人或值班员可操作。")
    state = job["state"]
    first = head(db)
    if action == "reserve" and state == "queued":
        busy = db.execute(
            "SELECT 1 FROM jobs WHERE state IN ('reserved','printing','pickup')"
        ).fetchone()
        if busy or first["id"] != job_id:
            raise Conflict("队首或设备占用情况已变化，请刷新后再确认。")
        move(db, job, actor, "reserved")
    elif action == "start" and state == "reserved":
        move(db, job, actor, "printing")
    elif action == "release" and state == "reserved":
        move(db, job, actor, "queued")
    elif action == "cancel" and state == "queued":
        move(db, job, actor, "cancelled")
    elif action in ("finish", "stop") and state == "printing":
        move(db, job, actor, "pickup")
        db.execute(
            "UPDATE jobs SET result=? WHERE id=?",
            ("完成" if action == "finish" else "中止", job_id),
        )
        recipient = db.execute(
            "SELECT recipient FROM users WHERE id=?", (job["owner"],)
        ).fetchone()[0]
        if job["notify"] and recipient:
            db.execute(
                "INSERT INTO notices(job,recipient,message_id) VALUES (?,?,?)",
                (job_id, recipient, str(uuid.uuid4())),
            )
    elif action == "clear" and state == "pickup":
        if next_id is not None:
            if not first or first["id"] != next_id:
                raise Conflict("下一单已变化，请重新核对。")
            if not permitted(actor, first):
                raise Forbidden("请只确认本单清盘，由下一单提交人或值班员接手。")
        move(db, job, actor, "closed")
        db.execute(
            "UPDATE notices SET state='collected' WHERE job=? AND state IN ('pending','failed')",
            (job_id,),
        )
        if next_id is not None:
            move(db, first, actor, "reserved")
    else:
        raise Conflict("此操作已过期，请刷新查看当前状态。")
