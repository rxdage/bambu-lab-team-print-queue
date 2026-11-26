import json
import logging
import os
import sqlite3
import time
import urllib.request
from contextlib import closing
from http.client import HTTPException

from .store import connect, transaction

LOG = logging.getLogger(__name__)


def configured():
    return bool(os.getenv("FEISHU_APP_ID") and os.getenv("FEISHU_APP_SECRET"))


def post(path, data, token=None):
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        "https://open.feishu.cn/open-apis/" + path,
        json.dumps(data).encode(),
        headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        result = json.load(response)
    if result.get("code") != 0:
        raise ValueError("Feishu API rejected the request")
    return result


def send_notice(job, recipient, message_id):
    auth = post(
        "auth/v3/tenant_access_token/internal",
        {
            "app_id": os.environ["FEISHU_APP_ID"],
            "app_secret": os.environ["FEISHU_APP_SECRET"],
        },
    )
    post(
        "im/v1/messages?receive_id_type=open_id",
        {
            "receive_id": recipient,
            "msg_type": "text",
            "uuid": message_id,
            "content": json.dumps(
                {"text": f"Plate Relay · #{job} 已结束，请到设备旁取件并确认清盘。"},
                ensure_ascii=False,
            ),
        },
        auth["tenant_access_token"],
    )


def deliver_one(path, send=send_notice):
    now = int(time.time())
    with closing(connect(path)) as db:
        with transaction(db):
            item = db.execute(
                "SELECT * FROM notices WHERE state='pending' AND due<=? ORDER BY job LIMIT 1",
                (now,),
            ).fetchone()
            if item is None:
                return False
            db.execute(
                "UPDATE notices SET due=?, tries=tries+1 WHERE job=?",
                (now + 120, item["job"]),
            )
        try:
            send(item["job"], item["recipient"], item["message_id"])
        except (OSError, ValueError, KeyError, HTTPException):
            LOG.warning(
                "Pickup notification for job %d could not be delivered", item["job"]
            )
            tries = item["tries"] + 1
            db.execute(
                "UPDATE notices SET state=?,due=? WHERE job=? AND state='pending'",
                ("failed" if tries >= 5 else "pending", now + 30 * tries, item["job"]),
            )
        else:
            db.execute("UPDATE notices SET state='sent' WHERE job=?", (item["job"],))
        return True


def run_worker(path):
    while True:
        try:
            if configured() and deliver_one(path):
                continue
        except sqlite3.Error:
            LOG.error("Pickup notification worker could not read the queue")
        time.sleep(5)
