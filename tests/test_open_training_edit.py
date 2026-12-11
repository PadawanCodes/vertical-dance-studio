"""Members can move or cancel their own open training requests; admin-made bookings stay locked.

Runs against a throwaway SQLite file (see test_wrapped_admin.py for the pattern).
"""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="ot-edit-test-")
os.environ["STUDIO_DB_PATH"] = os.path.join(_TMP, "studio.db")

import app as appmod  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

NOW = datetime(2026, 12, 1, 12, 0)
PASSWORD = "Test1234!"


def setUpModule():
    appmod.DB_PATH = os.path.join(_TMP, "studio.db")
    appmod._BOOTSTRAP_DONE = False
    with appmod.app.app_context():
        appmod.ensure_bootstrap_once()


class OpenTrainingTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        appmod.app.config["TESTING"] = True
        db = sqlite3.connect(appmod.DB_PATH)
        password_hash = generate_password_hash(PASSWORD)
        for name, email, role in (
            ("Ana Student", "ana@ot.example", "user"),
            ("Bia Student", "bia@ot.example", "user"),
            ("Cy Student", "cy@ot.example", "user"),
            ("Ada Admin", "ada@ot.example", "admin"),
        ):
            db.execute(
                "INSERT OR IGNORE INTO users (full_name, email, password_hash, role, created_at, class_terms_accepted_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (name, email, password_hash, role, "2026-06-01T00:00:00", "2026-06-01T00:00:00"),
            )
        db.commit()
        cls.ids = {r[1]: r[0] for r in db.execute("SELECT id, email FROM users")}
        db.close()

    def setUp(self):
        patcher = mock.patch.object(appmod, "get_current_time", return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("send_admin_push", "notify_member"):
            p = mock.patch.object(appmod, name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        db = sqlite3.connect(appmod.DB_PATH)
        for table in ("open_training_request_participants", "open_training_requests", "enrollments", "classes", "studio_blocks"):
            db.execute(f"DELETE FROM {table}")
        db.commit()
        db.close()

    def client(self, email="ana@ot.example"):
        client = appmod.app.test_client()
        response = client.post("/login", data={"identifier": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 302)
        return client

    def add_request(self, status="pending", start="2026-12-05T10:00", by_admin=False, requester="ana@ot.example"):
        db = sqlite3.connect(appmod.DB_PATH)
        created = "2026-12-01T09:00:00"
        decided = created if by_admin else ("2026-12-01T09:05:00" if status == "approved" else None)
        class_id = None
        if status == "approved":
            class_id = db.execute(
                "INSERT INTO classes (title, description, instructor, start_time, capacity, class_type)"
                " VALUES ('Open training', 'd', 'Open training', ?, 2, 'Open training')",
                (start,),
            ).lastrowid
            db.execute(
                "INSERT INTO enrollments (class_id, participant_name, participant_email, status, created_at)"
                " VALUES (?, 'Ana', 'ana@ot.example', 'enrolled', ?)",
                (class_id, created),
            )
        request_id = db.execute(
            "INSERT INTO open_training_requests (requester_user_id, start_time, status, created_at, decided_at, approved_class_id)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (self.ids[requester], start, status, created, decided, class_id),
        ).lastrowid
        db.execute(
            "INSERT INTO open_training_request_participants (request_id, user_id) VALUES (?, ?)",
            (request_id, self.ids["bia@ot.example"]),
        )
        db.commit()
        db.close()
        return request_id, class_id

    @staticmethod
    def query(sql, *params):
        db = sqlite3.connect(appmod.DB_PATH)
        rows = db.execute(sql, params).fetchall()
        db.close()
        return rows


class OpenTrainingEditTests(OpenTrainingTestBase):
    def move(self, client, request_id, date="2026-12-06", time="14:00"):
        return client.post(f"/user/open-training/{request_id}/reschedule", data={"ot_date": date, "ot_time": time})

    def test_member_moves_pending_request_and_admins_are_told(self):
        request_id, _ = self.add_request("pending")
        self.move(self.client(), request_id)
        self.assertEqual(self.query("SELECT start_time FROM open_training_requests WHERE id=?", request_id), [("2026-12-06T14:00",)])
        self.send_admin_push.assert_called_once()
        self.notify_member.assert_called_once()  # the invited buddy

    def test_moving_an_approved_request_moves_its_class(self):
        request_id, class_id = self.add_request("approved")
        self.move(self.client(), request_id)
        self.assertEqual(self.query("SELECT start_time FROM classes WHERE id=?", class_id), [("2026-12-06T14:00",)])

    def test_cannot_move_into_a_busy_slot_but_own_slot_is_not_busy(self):
        request_id, _ = self.add_request("approved", start="2026-12-05T10:00")
        self.add_request("approved", start="2026-12-06T14:00")
        self.move(self.client(), request_id)
        self.assertEqual(self.query("SELECT start_time FROM open_training_requests WHERE id=?", request_id), [("2026-12-05T10:00",)])
        self.move(self.client(), request_id, date="2026-12-05", time="10:30")
        self.assertEqual(self.query("SELECT start_time FROM open_training_requests WHERE id=?", request_id), [("2026-12-05T10:30",)])

    def test_cancel_approved_request_removes_class_and_spots(self):
        request_id, class_id = self.add_request("approved")
        self.client().post(f"/user/open-training/{request_id}/cancel")
        self.assertEqual(self.query("SELECT id FROM open_training_requests"), [])
        self.assertEqual(self.query("SELECT id FROM classes WHERE id=?", class_id), [])
        self.assertEqual(self.query("SELECT id FROM enrollments WHERE class_id=?", class_id), [])
        self.send_admin_push.assert_called_once()

    def test_other_members_admin_bookings_and_past_requests_cannot_be_changed(self):
        mine, _ = self.add_request("pending")
        by_admin, _ = self.add_request("approved", by_admin=True, start="2026-12-07T10:00")
        past, _ = self.add_request("pending", start="2026-11-30T10:00")
        bia = self.client("bia@ot.example")
        self.move(bia, mine)
        bia.post(f"/user/open-training/{mine}/cancel")
        ana = self.client()
        self.move(ana, by_admin)
        ana.post(f"/user/open-training/{by_admin}/cancel")
        self.move(ana, past)
        ana.post(f"/user/open-training/{past}/cancel")
        self.assertEqual(len(self.query("SELECT id FROM open_training_requests")), 3)
        starts = {r[0] for r in self.query("SELECT start_time FROM open_training_requests")}
        self.assertEqual(starts, {"2026-12-05T10:00", "2026-12-07T10:00", "2026-11-30T10:00"})

    def test_account_page_only_offers_edit_on_own_requests(self):
        self.add_request("pending")
        self.add_request("approved", by_admin=True, start="2026-12-07T10:00")
        html = self.client().get("/user/account?tab=classes").get_data(as_text=True)
        self.assertEqual(html.count("Change time"), 1)
        self.assertEqual(html.count("Cancel request"), 1)


class OpenOrClosedRequestTests(OpenTrainingTestBase):
    """The student picks whether the approved open training is open to others or closed."""

    def request_and_approve(self, visibility):
        data = {"ot_date": "2026-12-05", "ot_time": "10:00", "ot_mode": "solo"}
        if visibility:
            data["ot_visibility"] = visibility
        with mock.patch.object(appmod, "send_new_booking_request_email"):
            self.client().post("/user/open-training/request", data=data)
        request_id = self.query("SELECT id FROM open_training_requests")[0][0]
        self.client("ada@ot.example").post(f"/admin/open-training/{request_id}/approve")
        return self.query("SELECT enrollment_status, capacity, id FROM classes")[0]

    def test_open_request_with_a_guest_leaves_two_spots(self):
        with mock.patch.object(appmod, "send_new_booking_request_email"):
            self.client().post(
                "/user/open-training/request",
                data={"ot_date": "2026-12-05", "ot_time": "10:00", "ot_mode": "guests", "ot_guest_count": "1",
                      "ot_guest_names": "Dana", "ot_visibility": "open"},
            )
        request_id = self.query("SELECT id FROM open_training_requests")[0][0]
        self.client("ada@ot.example").post(f"/admin/open-training/{request_id}/approve")
        capacity, enrolled = self.query(
            "SELECT c.capacity, (SELECT COUNT(*) FROM enrollments e WHERE e.class_id = c.id) FROM classes c"
        )[0]
        self.assertEqual(capacity - enrolled, 2)

    def lists_class(self, email, class_id):
        html = self.client(email).get("/schedule?week_start=2026-11-30").get_data(as_text=True)
        return "10:00\u201311:30" in html

    def test_instructors_browse_the_schedule_like_members(self):
        db = sqlite3.connect(appmod.DB_PATH)
        db.execute("INSERT OR IGNORE INTO users (full_name, email, password_hash, role, created_at, class_terms_accepted_at)"
                   " VALUES ('Ins Tructor', 'ins@ot.example', ?, 'instructor', '2026-06-01T00:00:00', '2026-06-01T00:00:00')",
                   (appmod.generate_password_hash(PASSWORD),))
        db.commit()
        db.close()
        _, _, class_id = self.request_and_approve(None)
        self.assertFalse(self.lists_class("ins@ot.example", class_id))
        self.assertTrue(self.lists_class("ana@ot.example", class_id))  # the requester still sees their own

    def test_closed_is_the_default_and_stays_off_the_schedule_for_others(self):
        status, capacity, class_id = self.request_and_approve(None)
        self.assertEqual((status, capacity), ("closed", 1))
        self.assertTrue(self.lists_class("ana@ot.example", class_id))
        self.assertFalse(self.lists_class("cy@ot.example", class_id))

    def test_open_request_shows_in_schedule_and_others_can_join_up_to_three(self):
        status, capacity, class_id = self.request_and_approve("open")
        self.assertEqual((status, capacity), ("open", appmod.OPEN_TRAINING_MAX_PARTICIPANTS))
        self.assertTrue(self.lists_class("cy@ot.example", class_id))
        for email in ("bia@ot.example", "cy@ot.example"):
            self.client(email).post(f"/classes/{class_id}/join")
        self.assertEqual(self.query("SELECT COUNT(*) FROM enrollments WHERE class_id=?", class_id), [(3,)])

    def test_closed_open_training_made_by_an_admin_is_hidden_but_busy(self):
        db = sqlite3.connect(appmod.DB_PATH)
        closed_id = db.execute(
            "INSERT INTO classes (title, description, instructor, start_time, capacity, class_type, enrollment_status)"
            " VALUES ('Open training', 'd', 'Open training', '2026-12-05T10:00', 4, 'Open training', 'closed')"
        ).lastrowid
        db.execute(
            "INSERT INTO classes (title, description, instructor, start_time, capacity, class_type, enrollment_status, enrollment_opens_at)"
            " VALUES ('Open training', 'd', 'Open training', '2026-12-05T14:00', 4, 'Open training', 'closed', '2999-01-01T00:00:00')"
        )
        db.commit()
        db.close()
        html = self.client("cy@ot.example").get("/schedule?week_start=2026-11-30").get_data(as_text=True)
        self.assertNotIn("10:00\u201311:30", html)
        self.assertIn("14:00\u201315:30", html)  # set to open later: members still see when
        with appmod.app.test_request_context("/schedule"):
            labels = [(s.strftime("%H:%M"), label) for s, _e, _k, label in appmod.get_open_training_busy_intervals(appmod.get_db())]
        self.assertIn(("10:00", "Busy"), labels)


class StudioBlockTests(OpenTrainingTestBase):
    """An admin can book the studio; members then see it as busy and can't request that time."""

    def book(self, start="10:00", end="12:00", day="2026-12-05"):
        return self.client("ada@ot.example").post(
            "/admin/studio-blocks", data={"block_date": day, "block_start": start, "block_end": end, "block_note": "Photoshoot"}
        )

    def timeline_labels(self, day="2026-12-05"):
        with appmod.app.test_request_context("/schedule"):
            timeline = appmod.build_open_training_timeline(appmod.get_db())
        return [(b["start"], b["end"], b["label"]) for d in timeline["days"] if d["date"] == day for b in d["busy"]]

    def test_booked_time_is_busy_and_cannot_be_requested(self):
        self.book()
        self.assertEqual(self.timeline_labels(), [("10:00", "12:00", "Busy")])
        with mock.patch.object(appmod, "send_new_booking_request_email"):
            self.client().post("/user/open-training/request", data={"ot_date": "2026-12-05", "ot_time": "11:00", "ot_mode": "solo"})
            self.client().post("/user/open-training/request", data={"ot_date": "2026-12-05", "ot_time": "12:00", "ot_mode": "solo"})
        self.assertEqual(self.query("SELECT start_time FROM open_training_requests"), [("2026-12-05T12:00",)])

    def test_removing_the_booking_frees_the_time(self):
        self.book()
        block_id = self.query("SELECT id FROM studio_blocks")[0][0]
        self.client("ada@ot.example").post(f"/admin/studio-blocks/{block_id}/delete")
        self.assertEqual(self.timeline_labels(), [])

    def test_members_cannot_book_the_studio(self):
        self.client().post("/admin/studio-blocks", data={"block_date": "2026-12-05", "block_start": "10:00", "block_end": "12:00"})
        self.assertEqual(self.query("SELECT id FROM studio_blocks"), [])

    def test_requests_show_as_open_or_closed_on_the_calendar(self):
        self.add_request("pending", start="2026-12-05T10:00")
        db = sqlite3.connect(appmod.DB_PATH)
        db.execute("UPDATE open_training_requests SET is_open = 1")
        db.commit()
        db.close()
        self.add_request("approved", start="2026-12-05T14:00")
        labels = [label for _s, _e, label in self.timeline_labels()]
        self.assertEqual(labels, ["Open training (open)", "Busy"])  # members see a closed training as busy


class UserRequestsPageTests(OpenTrainingTestBase):
    def test_page_splits_review_upcoming_and_past_by_month(self):
        self.add_request("pending", start="2026-12-09T10:00")
        self.add_request("approved", start="2026-12-05T10:00")
        self.add_request("approved", start="2026-11-20T10:00")
        self.add_request("approved", start="2026-10-02T10:00")
        html = self.client("ada@ot.example").get("/admin/requests/past").get_data(as_text=True)
        self.assertEqual(html.count("rq-card rq-card--pending"), 1)
        upcoming = html.split('id="rq-upcoming-h"')[1].split('id="rq-past-h"')[0]
        self.assertEqual(upcoming.count("rq-booking__when"), 1)
        past = html.split('id="rq-past-h"')[1]
        self.assertEqual(past.count("rq-booking__when"), 2)
        self.assertLess(past.index("November 2026"), past.index("October 2026"))
        self.assertIn("Ana Student, Bia Student", upcoming)


class AdminWeekCalendarTests(OpenTrainingTestBase):
    def calendar(self, week_start="2026-11-30"):
        with appmod.app.test_request_context("/admin/requests"):
            return appmod.build_admin_week_calendar(appmod.get_db(), appmod.get_requested_week_start(week_start))

    def test_week_shows_requests_bookings_and_studio_blocks_on_their_day(self):
        self.add_request("pending", start="2026-12-02T10:00")
        self.add_request("approved", start="2026-12-05T14:00")
        self.client("ada@ot.example").post(
            "/admin/studio-blocks", data={"block_date": "2026-12-02", "block_start": "11:00", "block_end": "13:00", "block_note": "Photoshoot"}
        )
        days = {d["date"]: d for d in self.calendar()["days"]}
        wed = [(b["title"], b["sub"], b["kind"]) for b in days["2026-12-02"]["blocks"]]
        self.assertEqual(wed, [("Open training (closed)", "Ana Student · pending", "ot_closed"), ("Photoshoot", "Busy", "blocked")])
        self.assertEqual([b["track"] for b in days["2026-12-02"]["blocks"]], [0, 1])  # 10:00-11:30 overlaps 11:00-13:00
        self.assertEqual(len(days["2026-12-05"]["blocks"]), 1)

    def test_blocks_open_a_popup_with_details_and_actions(self):
        pending, _ = self.add_request("pending", start="2026-12-02T10:00")
        _, class_id = self.add_request("approved", start="2026-12-03T10:00")
        self.client("ada@ot.example").post(
            "/admin/studio-blocks", data={"block_date": "2026-12-04", "block_start": "10:00", "block_end": "12:00", "block_note": "Photoshoot"}
        )
        days = {d["date"]: d for d in self.calendar()["days"]}
        decide = days["2026-12-02"]["blocks"][0]["detail"]
        self.assertEqual(decide["decide_request_id"], pending)
        self.assertIn(("Requested by", "Ana Student"), decide["rows"])
        self.assertEqual(days["2026-12-03"]["blocks"][0]["detail"]["links"], [("View bookings", f"/admin/classes/{class_id}/attendance")])
        self.assertIn("remove_block_id", days["2026-12-04"]["blocks"][0]["detail"])
        html = self.client("ada@ot.example").get("/admin/requests?week_start=2026-11-30").get_data(as_text=True)
        self.assertEqual(html.count("data-pop="), 3)
        self.assertIn('id="rq-cal-dialog"', html)

    def test_overlapping_blocks_get_their_own_track_and_next_week_is_empty(self):
        self.add_request("approved", start="2026-12-02T10:00")
        self.add_request("approved", start="2026-12-02T11:00")
        self.assertEqual([b["track"] for b in {d["date"]: d for d in self.calendar()["days"]}["2026-12-02"]["blocks"]], [0, 1])
        self.assertTrue(all(not d["blocks"] for d in self.calendar("2026-12-07")["days"]))
        html = self.client("ada@ot.example").get("/admin/requests?week_start=2026-12-07").get_data(as_text=True)
        self.assertIn("7 Dec", html)


class StudioPageTests(OpenTrainingTestBase):
    """/studio shows the next event (when there is one) with the featured promo cards below it."""

    def studio_html(self):
        return self.client().get("/studio").get_data(as_text=True)

    def test_event_then_promo_cards(self):
        db = sqlite3.connect(appmod.DB_PATH)
        db.execute("DELETE FROM home_promo_cards")
        db.execute(
            "INSERT INTO home_promo_cards (tag, title, body, cta_label, cta_url, accent_color, sort_order, is_active, created_at)"
            " VALUES ('NEW', 'Summer pass', 'b', '', '', '', 0, 1, '2026-12-01T00:00:00')"
        )
        db.commit()
        db.close()
        html = self.studio_html()
        self.assertIn("Summer pass", html)
        self.assertNotIn("st-event__title", html)
        db = sqlite3.connect(appmod.DB_PATH)
        db.execute(
            "INSERT INTO classes (title, description, instructor, start_time, capacity, class_type, is_event)"
            " VALUES ('Doubles Workshop', 'd', 'Andra', '2026-12-20T18:00', 10, 'Pole Sport', 1)"
        )
        db.commit()
        db.close()
        html = self.studio_html()
        self.assertIn("Doubles Workshop", html)
        self.assertLess(html.index("Doubles Workshop"), html.index("Summer pass"))


class NeedsPlanningTests(OpenTrainingTestBase):
    def test_open_training_never_needs_planning_even_when_typed_pole_sport(self):
        db = sqlite3.connect(appmod.DB_PATH)
        for title, instructor, class_type in (("Open training", "Open training", "Pole Sport"), ("Pole Sport", "Andra", "Pole Sport")):
            class_id = db.execute(
                "INSERT INTO classes (title, description, instructor, start_time, capacity, class_type)"
                " VALUES (?, 'd', ?, '2026-12-03T19:00', 10, ?)",
                (title, instructor, class_type),
            ).lastrowid
            db.execute(
                "INSERT INTO enrollments (class_id, participant_name, participant_email, status, created_at)"
                " VALUES (?, 'Ana', 'ana@ot.example', 'enrolled', '2026-12-01T09:00:00')",
                (class_id,),
            )
        db.commit()
        db.close()
        with appmod.app.test_request_context("/admin"):
            rows = appmod.get_schedule_rows()
            needs = {r["title"]: appmod._admin_session_card(r, NOW, set())["needs_planning"] for r in rows}
        self.assertEqual(needs, {"Open training": False, "Pole Sport": True})


class AdminManageOpenTrainingTests(OpenTrainingTestBase):
    def admin(self):
        return self.client("ada@ot.example")

    def edit(self, request_id, **data):
        form = {"ot_date": "2026-12-06", "ot_time": "14:00", "ot_visibility": "closed", "ot_notes": "", "next": "/admin/requests"}
        form.update(data)
        return self.admin().post(f"/admin/open-training/{request_id}/edit", data=form)

    def test_admin_moves_an_approved_training_and_opens_it(self):
        request_id, class_id = self.add_request("approved")
        self.edit(request_id, ot_visibility="open", ot_notes="Bring water")
        self.assertEqual(self.query("SELECT start_time, is_open, notes FROM open_training_requests"), [("2026-12-06T14:00", 1, "Bring water")])
        self.assertEqual(self.query("SELECT start_time, enrollment_status, capacity FROM classes WHERE id=?", class_id),
                         [("2026-12-06T14:00", "open", appmod.OPEN_TRAINING_MAX_PARTICIPANTS)])
        self.notify_member.assert_called()  # the requester and the invited buddy hear about the new time

    def test_admin_edit_rejects_a_clash_and_members_cannot_edit_or_delete_here(self):
        request_id, _ = self.add_request("approved", start="2026-12-05T10:00")
        self.add_request("approved", start="2026-12-06T14:00")
        self.edit(request_id)
        self.assertEqual(self.query("SELECT start_time FROM open_training_requests WHERE id=?", request_id), [("2026-12-05T10:00",)])
        member = self.client()
        member.post(f"/admin/open-training/{request_id}/edit", data={"ot_date": "2026-12-08", "ot_time": "09:00"})
        member.post(f"/admin/open-training/{request_id}/delete")
        self.assertEqual(len(self.query("SELECT id FROM open_training_requests")), 2)

    def test_admin_delete_releases_the_class_and_spots(self):
        request_id, class_id = self.add_request("approved")
        self.admin().post(f"/admin/open-training/{request_id}/delete", data={"next": "/admin/requests"})
        self.assertEqual(self.query("SELECT id FROM open_training_requests"), [])
        self.assertEqual(self.query("SELECT id FROM classes WHERE id=?", class_id), [])
        self.assertEqual(self.query("SELECT id FROM enrollments WHERE class_id=?", class_id), [])
        self.notify_member.assert_called()

    def test_legacy_bookings_delete_also_removes_the_class(self):
        request_id, class_id = self.add_request("approved")
        self.admin().post(f"/admin/bookings/{request_id}/delete")
        self.assertEqual(self.query("SELECT id FROM classes WHERE id=?", class_id), [])


class LeadTimeTests(OpenTrainingTestBase):
    def test_a_start_30_minutes_from_now_is_allowed_but_20_is_not(self):
        with appmod.app.test_request_context("/schedule"):
            db = appmod.get_db()
            self.assertTrue(appmod.open_training_slot_is_available(db, datetime(2026, 12, 1, 12, 30)))
            self.assertFalse(appmod.open_training_slot_is_available(db, datetime(2026, 12, 1, 12, 20)))


if __name__ == "__main__":
    unittest.main()
