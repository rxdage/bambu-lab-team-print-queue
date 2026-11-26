import argparse
import getpass
import logging
import os
import sqlite3
import threading
from contextlib import closing

from waitress import serve
from werkzeug.security import generate_password_hash

from . import create_app, notice
from .store import connect, data_path, initialize


def main():
    parser = argparse.ArgumentParser(description="Single-printer team workbench")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    add = commands.add_parser("add-user")
    add.add_argument("name")
    add.add_argument("--role", choices=["member", "operator"], default="member")
    add.add_argument(
        "--feishu-open-id", default="", help="optional recipient in your Feishu tenant"
    )
    recipient = commands.add_parser("set-recipient")
    recipient.add_argument("name")
    recipient.add_argument("open_id", help="use an empty string to remove the binding")
    reset = commands.add_parser("reset-password")
    reset.add_argument("name")
    args = parser.parse_args()
    path = data_path()
    if args.command == "serve":
        app = create_app(path)
        logging.basicConfig(level=logging.INFO)
        threading.Thread(target=notice.run_worker, args=(path,), daemon=True).start()
        serve(
            app,
            host=os.getenv("PLATE_HOST", "127.0.0.1"),
            port=int(os.getenv("PLATE_PORT", "8000")),
            threads=6,
            max_request_body_size=65 * 1024 * 1024,
            expose_tracebacks=False,
        )
        return
    initialize(path)
    if not args.name.strip() or args.name.strip() != args.name or len(args.name) > 60:
        parser.error("Use a name between 1 and 60 characters, without outer spaces.")
    with closing(connect(path)) as db:
        if args.command == "set-recipient":
            updated = db.execute(
                "UPDATE users SET recipient=? WHERE name=?", (args.open_id, args.name)
            )
            if not updated.rowcount:
                parser.error("Unknown user.")
            return
        password = getpass.getpass("Password (12–256 characters): ")
        if not 12 <= len(password) <= 256 or password != getpass.getpass(
            "Repeat password: "
        ):
            parser.error("Passwords must match and be 12–256 characters.")
        secret = generate_password_hash(password)
        if args.command == "reset-password":
            if not db.execute(
                "UPDATE users SET password=?,session_version=session_version+1 WHERE name=?",
                (secret, args.name),
            ).rowcount:
                parser.error("Unknown user.")
        else:
            try:
                db.execute(
                    "INSERT INTO users(name,password,role,recipient) VALUES (?,?,?,?)",
                    (args.name, secret, args.role, args.feishu_open_id),
                )
            except sqlite3.IntegrityError:
                parser.error("That user already exists.")


if __name__ == "__main__":
    main()
