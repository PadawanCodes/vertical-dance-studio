"""Wrapped management (Studio > Vertical Wrapped) and student data isolation, through the real Flask app.

The app runs against a throwaway SQLite file: STUDIO_DB_PATH is set before ``app`` is imported (and
``app.DB_PATH`` is re-pointed in case another test imported it first), so studio.db is never touched.
"""

import json
import os
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="wrapped-admin-test-")
os.environ["STUDIO_DB_PATH"] = os.path.join(_TMP, "studio.db")
os.environ.pop("VERTICAL_WRAPPED", None)

import app as appmod  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0)
PASSWORD = "Test1234!"
SHARE_JSON = re.compile(r'<script type="application/json" data-share-data>(.*?)</script>', re.S)


def setUpModule():
    appmod.DB_PATH = os.path.join(_TMP, "studio.db")
    appmod._BOOTSTRAP_DONE = False
    with appmod.app.app_context():
        appmod.ensure_bootstrap_once()


class WrappedAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        appmod.app.config["TESTING"] = True
        db = sqlite3.connect(appmod.DB_PATH)
        password_hash = generate_password_hash(PASSWORD)
        for name, email, role in (
            ("Ada Admin", "ada@test.example", "admin"),
            ("Ana Student", "ana@test.example", "user"),
            ("Bia Student", "bia@test.example", "user"),
            ("Cleo Newbie", "cleo@test.example", "user"),
        ):
            db.execute(
                "INSERT OR IGNORE INTO users (full_name, email, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
                (name, email, password_hash, role, "2026-06-01T00:00:00"),
            )
        db.commit()
        cls.ids = {r[1]: r[0] for r in db.execute("SELECT id, email FROM users")}
        # Ana: 3 finished classes. Bia: 1. Cleo: none. One class in 2027 for Ana (outside the default range).
        cls.add_class(db, "2026-09-07T18:00", "Spinning Pole", ["ana@test.example", "bia@test.example"])
        cls.add_class(db, "2026-09-14T18:00", "Pole Sport", ["ana@test.example"])
        cls.add_class(db, "2026-10-05T18:00", "Static Pole", ["ana@test.example"])
        cls.add_class(db, "2027-02-02T18:00", "Pole Sport", ["ana@test.example"])
        db.commit()
        db.close()

    @staticmethod
    def add_class(db, start, class_type, emails):
        cur = db.execute(
            "INSERT INTO classes (title, description, instructor, start_time, capacity, class_type, duration_minutes)"
            " VALUES (?, 'd', 'Instructor', ?, 10, ?, 60)",
            (f"{class_type} test", start, class_type),
        )
        for email in emails:
            db.execute(
                "INSERT INTO enrollments (class_id, participant_name, participant_email, status, created_at)"
                " VALUES (?, ?, ?, 'enrolled', '2026-06-01T00:00:00')",
                (cur.lastrowid, email, email),
            )

    def setUp(self):
        self.reset_settings()
        patcher = mock.patch.object(appmod, "get_current_time", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"VERTICAL_WRAPPED": ""})
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def reset_settings():
        db = sqlite3.connect(appmod.DB_PATH)
        db.execute("DELETE FROM app_settings WHERE key LIKE 'wrapped_%'")
        db.commit()
        db.close()

    @staticmethod
    def settings():
        db = sqlite3.connect(appmod.DB_PATH)
        rows = dict(db.execute("SELECT key, value FROM app_settings WHERE key LIKE 'wrapped_%'").fetchall())
        db.close()
        return rows

    def client_for(self, email=None):
        client = appmod.app.test_client()
        if email:
            response = client.post("/login", data={"identifier": email, "password": PASSWORD})
            self.assertEqual(response.status_code, 302, f"login failed for {email}")
        return client

    def save(self, client, state="on", start="2026-07-01", end="2026-12-31"):
        return client.post("/admin/wrapped/settings", data={"state": state, "start": start, "end": end})

    def turn_on(self, start="2026-07-01", end="2026-12-31"):
        self.save(self.client_for("ada@test.example"), "on", start, end)

    @staticmethod
    def share(response):
        return json.loads(SHARE_JSON.search(response.get_data(as_text=True)).group(1))

    @staticmethod
    def classes_in(share):
        return next((int(h["value"]) for h in share["highlights"] if h["label"] in ("class", "classes")), 0)

    # ---- backend authorization -------------------------------------------------

    def test_only_admins_can_change_settings_or_preview(self):
        for who in (None, "ana@test.example"):
            client = self.client_for(who)
            for response in (
                self.save(client, "on"),
                client.get("/admin/wrapped/preview"),
                client.get(f"/admin/wrapped/preview?student={self.ids['bia@test.example']}"),
            ):
                self.assertEqual(response.status_code, 302, who)
                self.assertIn("/login", response.headers["Location"])
        self.assertEqual(self.settings(), {})

    def test_instructor_is_not_an_admin(self):
        client = self.client_for()
        with client.session_transaction() as s:
            s["role"] = "instructor"
            s["user_id"] = self.ids["ana@test.example"]
            s["user_email"] = "ana@test.example"
        self.assertEqual(self.save(client, "on").status_code, 302)
        self.assertEqual(client.get("/admin/wrapped/preview").status_code, 302)
        self.assertEqual(self.settings(), {})

    def test_studio_page_section_is_admin_only(self):
        self.assertEqual(self.client_for("ana@test.example").get("/admin/studio/overview").status_code, 302)
        page = self.client_for("ada@test.example").get("/admin/studio/overview").get_data(as_text=True)
        self.assertIn('id="wrapped"', page)
        self.assertIn("Choose a student", page)

    # ---- switch ----------------------------------------------------------------

    def test_wrapped_is_off_by_default_and_follows_the_admin_switch(self):
        student = self.client_for("ana@test.example")
        self.assertEqual(student.get("/wrapped").status_code, 404)
        self.turn_on()
        self.assertEqual(student.get("/wrapped").status_code, 200)
        self.save(self.client_for("ada@test.example"), "off")
        self.assertEqual(student.get("/wrapped").status_code, 404)

    def test_banner_follows_the_switch_and_edition(self):
        student = self.client_for("ana@test.example")
        self.assertNotIn("wr-banner", student.get("/user/account").get_data(as_text=True))
        self.turn_on("2026-11-01", "2027-02-28")
        page = student.get("/user/account").get_data(as_text=True)
        self.assertIn("wr-banner", page)
        self.assertIn("The 2026/27 edition", page)

    def test_admin_switch_beats_environment(self):
        student = self.client_for("ana@test.example")
        with mock.patch.dict(os.environ, {"VERTICAL_WRAPPED": "on"}):
            self.assertEqual(student.get("/wrapped").status_code, 200)  # nothing saved yet: environment decides
            self.save(self.client_for("ada@test.example"), "off")
            self.assertEqual(student.get("/wrapped").status_code, 404)

    def test_wrapped_is_not_a_page_for_admins(self):
        self.turn_on()
        response = self.client_for("ada@test.example").get("/wrapped")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_student_pages_are_not_cacheable(self):
        self.turn_on()
        response = self.client_for("ana@test.example").get("/wrapped")
        self.assertIn("no-store", response.headers["Cache-Control"])

    # ---- date range ------------------------------------------------------------

    def test_invalid_settings_are_rejected_and_nothing_is_saved(self):
        admin = self.client_for("ada@test.example")
        for state, start, end in (
            ("on", "2026-12-31", "2026-07-01"),  # end before start
            ("on", "2026-01-01", "2027-01-31"),  # 13 months
            ("on", "not-a-date", "2026-12-31"),
            ("on", "", ""),
            ("on", "2019-01-01", "2019-06-01"),
            ("maybe", "2026-07-01", "2026-12-31"),
        ):
            response = self.save(admin, state, start, end)
            self.assertEqual(response.status_code, 302)
        self.assertEqual(self.settings(), {})

    def test_range_is_saved_and_limits_the_statistics(self):
        student = self.client_for("ana@test.example")
        self.turn_on()  # July 1 - Dec 31, 2026; "today" is Dec 1, 2026
        self.assertEqual(self.classes_in(self.share(student.get("/wrapped"))), 3)
        self.turn_on("2026-09-10", "2026-12-31")  # drops the Sep 7 class
        self.assertEqual(self.classes_in(self.share(student.get("/wrapped"))), 2)
        self.assertEqual(self.settings()["wrapped_start"], "2026-09-10")

    def test_range_in_another_year_is_used_for_labels_and_data(self):
        self.turn_on("2027-01-01", "2027-03-31")
        with mock.patch.object(appmod, "get_current_time", return_value=datetime(2027, 3, 1, 12, 0)):
            response = self.client_for("ana@test.example").get("/wrapped")
        page = response.get_data(as_text=True)
        share = self.share(response)
        self.assertEqual(share["year"], "2027")
        self.assertEqual(self.classes_in(share), 1)
        self.assertIn("The 2027 edition", page)
        self.assertNotIn("2026", share["year"])

    # ---- student isolation -----------------------------------------------------

    def test_student_only_ever_sees_their_own_data(self):
        self.turn_on()
        ana, bia = self.ids["ana@test.example"], self.ids["bia@test.example"]
        ana_client, bia_client = self.client_for("ana@test.example"), self.client_for("bia@test.example")
        self.assertEqual(self.classes_in(self.share(ana_client.get("/wrapped"))), 3)
        self.assertEqual(self.classes_in(self.share(bia_client.get("/wrapped"))), 1)
        # Identity can't be chosen through the request.
        spoof = bia_client.get(f"/wrapped?user_id={ana}&student={ana}&email=ana@test.example&id={ana}")
        self.assertEqual(self.classes_in(self.share(spoof)), 1)
        # The student can't reach the admin preview, which is the only place another student's figures appear.
        self.assertEqual(bia_client.get(f"/admin/wrapped/preview?student={ana}").status_code, 302)

    def test_share_payload_has_no_private_account_data(self):
        self.turn_on()
        response = self.client_for("ana@test.example").get("/wrapped")
        payload = json.dumps(self.share(response)).lower()
        for private in ("ana student", "ana@test.example", "membership", "balance", "password"):
            self.assertNotIn(private, payload)

    # ---- previews --------------------------------------------------------------

    def test_preview_works_while_wrapped_is_off_and_writes_nothing(self):
        admin = self.client_for("ada@test.example")
        for variant in ("full", "new", "empty", "bogus"):
            response = admin.get(f"/admin/wrapped/preview?sample={variant}")
            self.assertEqual(response.status_code, 200, variant)
            self.assertIn("data-wrapped-preview", response.get_data(as_text=True))
        self.assertEqual(self.settings(), {})
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_student_preview_matches_the_students_own_wrapped(self):
        self.turn_on()
        ana = self.ids["ana@test.example"]
        own = self.share(self.client_for("ana@test.example").get("/wrapped"))
        previewed = self.client_for("ada@test.example").get(f"/admin/wrapped/preview?student={ana}")
        self.assertIn("Ana Student", previewed.get_data(as_text=True))
        self.assertEqual(self.share(previewed), own)

    def test_student_preview_rejects_unknown_and_non_student_ids(self):
        admin = self.client_for("ada@test.example")
        for bad in ("9999", "abc", "-1", "1 OR 1=1", str(self.ids["ada@test.example"])):
            response = admin.get("/admin/wrapped/preview", query_string={"student": bad})
            self.assertEqual(response.status_code, 302, bad)
            self.assertIn("/admin/studio/overview", response.headers["Location"])

    # ---- empty states and new members -------------------------------------------

    def test_student_without_activity_gets_a_complete_experience(self):
        self.turn_on()
        response = self.client_for("cleo@test.example").get("/wrapped")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        share = self.share(response)
        self.assertEqual(share["highlights"], [])
        self.assertEqual(share["vibe"]["key"], "rising_star")
        self.assertGreaterEqual(page.count("data-story-card"), 3)  # at least intro, vibe, share card
        self.assertNotIn("None", re.sub(r"<script.*?</script>", "", page, flags=re.S).split("wr-stage", 1)[1])

    def test_new_member_with_one_class(self):
        self.turn_on()
        response = self.client_for("bia@test.example").get("/wrapped")
        share = self.share(response)
        self.assertEqual(self.classes_in(share), 1)
        labels = [h["label"] for h in share["highlights"]]
        self.assertNotIn("week streak", labels)  # one week is not a streak


if __name__ == "__main__":
    unittest.main()
