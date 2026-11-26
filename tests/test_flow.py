import io
import os
import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from werkzeug.security import generate_password_hash

from examples.make_sample import make_sample
from plate_relay import create_app, notice
from plate_relay.store import connect


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.sqlite3"
        self.sample = Path(self.tmp.name) / "cube.3mf"
        make_sample(self.sample)
        self.app = create_app(self.path)
        self.app.testing = True
        self.db = connect(self.path)
        self.addCleanup(self.db.close)
        self.password = os.urandom(20).hex()
        self.db.executemany(
            "INSERT INTO users(name,password,role) VALUES (?,?,?)",
            [
                (n, generate_password_hash(self.password), r)
                for n, r in [
                    ("first", "member"),
                    ("second", "member"),
                    ("desk", "operator"),
                ]
            ],
        )
        self.first, self.second, self.desk = [
            self.login(n) for n in ("first", "second", "desk")
        ]

    def login(self, name):
        client = self.app.test_client()
        html = client.get("/login").text
        csrf = re.search(r'name="csrf" value="([^"]+)"', html)[1]
        self.assertEqual(
            client.post(
                "/login", data={"name": name, "password": self.password, "csrf": csrf}
            ).status_code,
            302,
        )
        client.get("/")
        return client

    def post(self, client, url, **fields):
        with client.session_transaction() as session:
            fields["csrf"] = session["csrf"]
        return client.post(url, data=fields)

    def submit(self, client, nonce="first-visit", **fields):
        return self.post(
            client,
            "/jobs",
            title="Test cube",
            setup="PLA",
            submission=nonce,
            file=(io.BytesIO(self.sample.read_bytes()), "cube.3mf"),
            **fields,
        )

    def state(self, job):
        return self.db.execute("SELECT state FROM jobs WHERE id=?", (job,)).fetchone()[
            0
        ]

    def test_clear_targets_exact_next_and_survives_restart(self):
        self.submit(self.first)
        self.submit(self.second)
        self.assertEqual(self.first.get("/jobs/2/file").status_code, 403)
        self.assertEqual(self.desk.get("/jobs/1/file").data, self.sample.read_bytes())
        self.assertEqual(
            self.post(self.second, "/jobs/2/reserve", onsite="yes").status_code, 409
        )
        self.assertEqual(
            self.post(self.first, "/jobs/1/reserve", onsite="yes").status_code, 302
        )
        self.post(self.first, "/jobs/1/start")
        self.post(self.first, "/jobs/1/finish")
        self.assertEqual(
            self.post(
                self.first, "/jobs/1/clear", onsite="yes", next_id="2"
            ).status_code,
            403,
        )
        self.assertEqual(
            self.post(
                self.desk, "/jobs/1/clear", onsite="yes", next_id="3"
            ).status_code,
            409,
        )
        self.assertEqual(self.state(1), "pickup")
        self.post(self.desk, "/jobs/1/clear", onsite="yes", next_id="2")
        self.assertEqual((self.state(1), self.state(2)), ("closed", "reserved"))
        self.assertEqual(
            self.post(
                self.desk, "/jobs/1/clear", onsite="yes", next_id="2"
            ).status_code,
            409,
        )
        self.app = create_app(self.path)
        self.assertIn("待 Studio 开打", self.login("second").get("/jobs/2").text)

    def test_submission_and_concurrent_claims(self):
        self.submit(self.first)
        self.submit(self.first)
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)
        clients = [self.first, self.desk]
        with ThreadPoolExecutor(2) as pool:
            statuses = list(
                pool.map(
                    lambda c: self.post(c, "/jobs/1/reserve", onsite="yes").status_code,
                    clients,
                )
            )
        self.assertEqual(sorted(statuses), [302, 409])

    def test_shared_feedback_and_authenticated_snapshot(self):
        self.submit(self.first)
        for action in ("reserve", "start", "stop", "clear"):
            self.post(self.first, "/jobs/1/" + action, onsite="yes")
        note = {
            "part": "Cube",
            "observed": "Smooth edge",
            "scope": "PLA sample",
            "advice": "Repeat",
        }
        self.post(self.first, "/jobs/1/feedback", **note)
        note["observed"] = "Shared observation"
        self.post(self.first, "/jobs/1/feedback", shared="yes", **note)
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/snapshot").status_code, 401)
        key = os.urandom(32).hex()
        with patch.dict(os.environ, PLATE_SYNC_TOKEN=key):
            result = anon.get(
                "/api/snapshot", headers={"Authorization": "Bearer " + key}
            ).get_json()
        self.assertEqual(len(result["lessons"]), 1)
        self.assertEqual(result["lessons"][0]["observed"], "Shared observation")
        self.assertNotIn("Smooth edge", self.second.get("/jobs/1").text)
        self.assertIn("Smooth edge", self.first.get("/jobs/1").text)

    def test_required_onsite_checks_and_package_format(self):
        self.assertEqual(
            self.first.post("/station", data={"setup": "new"}).status_code, 403
        )
        self.assertEqual(
            self.post(self.first, "/station", setup="new").status_code, 403
        )
        self.submit(self.first)
        self.assertEqual(self.post(self.first, "/jobs/1/reserve").status_code, 400)
        for names in (["Metadata/one.gcode", "Metadata/two.gcode"], ["../bad.model"]):
            buffer = io.BytesIO()
            with ZipFile(buffer, "w") as archive:
                for name in names:
                    archive.writestr(name, "test entry")
            buffer.seek(0)
            response = self.post(
                self.first,
                "/jobs",
                title="Test",
                setup="PLA",
                submission="second-visit",
                file=(buffer, "parts.3mf"),
            )
            self.assertEqual(response.status_code, 400)

    def test_optional_pickup_notification(self):
        self.db.execute(
            "UPDATE users SET recipient='test-recipient' WHERE name='first'"
        )
        with patch.object(notice, "configured", return_value=True):
            self.submit(self.first, notify="yes")
        for action in ("reserve", "start", "finish"):
            self.post(self.first, "/jobs/1/" + action, onsite="yes")
        sent = []
        with closing(connect(self.path)) as db:
            self.assertEqual(
                db.execute("SELECT state FROM notices").fetchone()[0], "pending"
            )

        def record(*args):
            sent.append(args)

        with patch.object(
            notice, "send_notice", side_effect=AssertionError("no network in tests")
        ):
            notice.deliver_one(self.path, record)
            self.assertFalse(notice.deliver_one(self.path, record))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][:2], (1, "test-recipient"))
