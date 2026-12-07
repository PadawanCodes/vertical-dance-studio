import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from wrapped_stats import get_wrapped_stats

# Studio calendar used below (2026): Mondays are Jun 29, Jul 6, Jul 13, Jul 20, Jul 27, Aug 3.
NOW = datetime(2026, 12, 1, 12, 0)
EMAIL = "stu@example.com"
BUCHAREST = timezone(timedelta(hours=3))  # fixed offset, so no tzdata is needed


class WrappedStatsTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT);
            CREATE TABLE classes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_time TEXT NOT NULL,
                class_type TEXT NOT NULL DEFAULT 'Pole Sport',
                duration_minutes INTEGER NOT NULL DEFAULT 90
            );
            CREATE TABLE enrollments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                class_id INTEGER NOT NULL,
                participant_email TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('enrolled', 'waiting')),
                UNIQUE(class_id, participant_email)
            );
            CREATE TABLE pole_moves (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT 'move');
            -- The real table's CHECK only allows achieved/in_progress/wishlist, so 'both_sides'
            -- cannot be stored there today; the fixture is looser to cover the read path.
            CREATE TABLE user_move_status (
                user_id INTEGER NOT NULL,
                pole_move_id INTEGER NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, pole_move_id)
            );
            CREATE TABLE user_bingo_state (
                user_id INTEGER NOT NULL,
                square_index INTEGER NOT NULL,
                is_completed INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, square_index)
            );
            CREATE TABLE user_bingo_cards (
                user_id INTEGER NOT NULL,
                bingo_item_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                PRIMARY KEY (user_id, position)
            );
            CREATE TABLE user_bingo_checked (
                user_id INTEGER NOT NULL,
                bingo_item_id INTEGER NOT NULL,
                checked_at TEXT NOT NULL,
                PRIMARY KEY (user_id, bingo_item_id)
            );
            INSERT INTO users (id, email) VALUES (1, 'stu@example.com'), (2, 'other@example.com');
            """
        )

    def tearDown(self):
        self.db.close()

    def add(self, start, minutes=90, class_type="Pole Sport", email=EMAIL, status="enrolled"):
        cur = self.db.execute(
            "INSERT INTO classes (start_time, class_type, duration_minutes) VALUES (?, ?, ?)",
            (start, class_type, minutes),
        )
        if email:
            self.enroll(cur.lastrowid, email, status)
        return cur.lastrowid

    def enroll(self, class_id, email=EMAIL, status="enrolled"):
        self.db.execute(
            "INSERT INTO enrollments (class_id, participant_email, status) VALUES (?, ?, ?)",
            (class_id, email, status),
        )

    def stats(self, now=NOW, user_id=1, tz=None):
        return get_wrapped_stats(self.db, user_id, now, tz=tz)

    # --- what counts as attended ---

    def test_counts_only_finished_enrolled_sessions_inside_window(self):
        self.add("2026-07-02T18:00")  # counted
        self.add("2026-07-03T18:00", status="waiting")  # waiting list
        self.add("2026-12-05T18:00")  # not held yet
        self.add("2026-12-01T11:00")  # still running at NOW (ends 12:30)
        self.add("2026-12-01T10:30")  # ends exactly at NOW -> counted
        self.add("2026-06-30T23:00")  # before July 1
        self.add("2026-07-04T18:00", email="other@example.com")  # someone else's
        self.add("2026-07-05T18:00", email=None)  # nobody enrolled
        self.assertEqual(self.stats()["total_sessions"], 2)

    def test_same_class_is_counted_once_when_enrolled_twice(self):
        class_id = self.add("2026-07-02T18:00", email="Stu@Example.com")
        self.enroll(class_id, "stu@example.com")
        self.assertEqual(self.stats()["total_sessions"], 1)
        self.assertEqual(self.stats()["total_minutes"], 90)

    def test_accepts_space_separated_timestamps_and_skips_unparseable_ones(self):
        self.add("2026-07-02 18:00:00")
        self.add("not a date")
        self.assertEqual(self.stats()["total_sessions"], 1)

    def test_unknown_user_and_empty_history_return_zeroed_stats(self):
        for stats in (self.stats(user_id=99), self.stats()):
            self.assertEqual(stats["total_sessions"], 0)
            self.assertEqual(stats["total_hours"], 0.0)
            self.assertEqual(stats["by_class_type"], [])
            self.assertIsNone(stats["most_active_month"])
            self.assertEqual(stats["longest_weekly_streak"]["weeks"], 0)

    # --- window ---

    def test_window_is_capped_at_december_31(self):
        self.add("2026-12-31T20:00")
        self.add("2027-01-05T18:00")
        stats = self.stats(now=datetime(2027, 2, 1))
        self.assertEqual(stats["total_sessions"], 1)
        self.assertEqual(stats["period"], {"start": "2026-07-01", "end": "2026-12-31"})

    def test_before_july_first_has_nothing_to_report(self):
        self.add("2026-07-10T18:00")
        stats = self.stats(now=datetime(2026, 6, 15, 9, 0))
        self.assertEqual(stats["total_sessions"], 0)
        self.assertEqual(stats["period"], {"start": "2026-07-01", "end": "2026-07-01"})

    def test_period_ends_today_while_the_year_is_running(self):
        self.assertEqual(self.stats()["period"], {"start": "2026-07-01", "end": "2026-12-01"})

    # --- guided vs open training, hours, class types ---

    def test_guided_and_open_training_split(self):
        self.add("2026-07-02T18:00", class_type="Pole Sport")
        self.add("2026-07-03T18:00", class_type="Pole Sport")
        self.add("2026-07-04T18:00", class_type="Open Training")
        self.add("2026-07-05T18:00", class_type="open training")
        stats = self.stats()
        self.assertEqual(stats["total_sessions"], 4)
        self.assertEqual(stats["guided_sessions"], 2)
        self.assertEqual(stats["open_training_sessions"], 2)

    def test_total_hours_sum_scheduled_durations(self):
        self.add("2026-07-02T18:00", minutes=90)
        self.add("2026-07-03T18:00", minutes=90)
        self.add("2026-07-04T18:00", minutes=120)
        stats = self.stats()
        self.assertEqual(stats["total_minutes"], 300)
        self.assertEqual(stats["total_hours"], 5.0)

    def test_attendance_by_class_type_is_grouped_and_ordered(self):
        self.add("2026-07-02T18:00", minutes=90, class_type="Spinning Pole")
        self.add("2026-07-03T18:00", minutes=60, class_type="Pole Sport")
        self.add("2026-07-04T18:00", minutes=90, class_type="Pole Sport")
        self.add("2026-07-05T18:00", minutes=120, class_type="Open Training")
        self.add("2026-07-06T18:00", minutes=120, class_type="open_training")
        by_type = self.stats()["by_class_type"]
        self.assertEqual(
            by_type,
            [
                {"class_type": "Open Training", "sessions": 2, "minutes": 240},
                {"class_type": "Pole Sport", "sessions": 2, "minutes": 150},
                {"class_type": "Spinning Pole", "sessions": 1, "minutes": 90},
            ],
        )

    # --- most active month ---

    def test_most_active_month_is_the_one_with_most_sessions(self):
        self.add("2026-07-02T18:00")
        for day in (3, 10, 17):
            self.add(f"2026-08-{day:02d}T18:00")
        self.add("2026-09-02T18:00")
        stats = self.stats()
        self.assertEqual(stats["most_active_month"], {"month": "2026-08", "sessions": 3})
        self.assertEqual(stats["monthly_sessions"], {"2026-07": 1, "2026-08": 3, "2026-09": 1})

    def test_month_tie_goes_to_more_minutes(self):
        self.add("2026-07-02T18:00", minutes=60)
        self.add("2026-07-09T18:00", minutes=60)
        self.add("2026-09-02T18:00", minutes=60)
        self.add("2026-09-09T18:00", minutes=120)
        self.assertEqual(self.stats()["most_active_month"], {"month": "2026-09", "sessions": 2})

    def test_month_tie_with_equal_minutes_goes_to_the_earlier_month(self):
        self.add("2026-09-02T18:00", minutes=90)
        self.add("2026-09-09T18:00", minutes=90)
        self.add("2026-10-01T18:00", minutes=90)
        self.add("2026-10-08T18:00", minutes=90)
        self.assertEqual(self.stats()["most_active_month"]["month"], "2026-09")

    # --- weekly streak ---

    def test_longest_weekly_streak_uses_monday_weeks(self):
        self.add("2026-07-01T18:00")  # Wed, week of Jun 29
        self.add("2026-07-12T10:00")  # Sun, week of Jul 6
        self.add("2026-07-13T10:00")  # Mon, week of Jul 13
        # nothing in the week of Jul 20
        self.add("2026-07-28T18:00")  # Tue, week of Jul 27
        self.add("2026-08-05T18:00")  # Wed, week of Aug 3
        self.add("2026-08-06T18:00")  # Thu, same week
        streak = self.stats()["longest_weekly_streak"]
        self.assertEqual(streak, {"weeks": 3, "start_week": "2026-06-29", "end_week": "2026-07-13"})

    def test_several_sessions_in_one_week_do_not_extend_the_streak(self):
        self.add("2026-07-06T18:00")
        self.add("2026-07-08T18:00")
        self.add("2026-07-10T18:00")
        self.assertEqual(self.stats()["longest_weekly_streak"]["weeks"], 1)

    def test_skipped_week_breaks_the_streak(self):
        self.add("2026-07-06T18:00")
        self.add("2026-07-20T18:00")
        self.assertEqual(self.stats()["longest_weekly_streak"]["weeks"], 1)

    # --- Polibrary / Pole Diary ---

    def set_move(self, move_id, status, updated_at="2026-08-10T10:00:00", user_id=1):
        self.db.execute("INSERT OR IGNORE INTO pole_moves (id) VALUES (?)", (move_id,))
        self.db.execute(
            "INSERT INTO user_move_status (user_id, pole_move_id, status, updated_at) VALUES (?, ?, ?, ?)",
            (user_id, move_id, status, updated_at),
        )

    def test_achieved_moves_are_current_progress_with_a_since_july_subset(self):
        self.set_move(1, "achieved", "2026-05-02T10:00:00")  # before the window
        self.set_move(2, "achieved", "2026-08-10T10:00:00")
        self.set_move(3, "in_progress")
        self.set_move(4, "wishlist")
        self.set_move(5, "achieved", user_id=2)  # someone else's
        poli = self.stats()["polibrary"]
        self.assertEqual(poli["achieved_moves"], 2)
        self.assertEqual(poli["achieved_in_period"], 1)
        self.assertEqual(poli["moves_in_library"], 5)

    def test_both_sides_counts_as_achieved_and_separately(self):
        self.set_move(1, "achieved")
        self.set_move(2, "both_sides")
        poli = self.stats()["polibrary"]
        self.assertEqual((poli["achieved_moves"], poli["both_sides_moves"]), (2, 1))

    def test_move_timestamps_are_read_as_utc_and_compared_in_studio_time(self):
        self.set_move(1, "achieved", "2026-06-30T22:30:00.123456")  # 01:30 on Jul 1 in Bucharest
        self.assertEqual(self.stats(tz=BUCHAREST)["polibrary"]["achieved_in_period"], 1)
        self.assertEqual(self.stats()["polibrary"]["achieved_in_period"], 0)

    def test_moves_outside_or_without_a_usable_timestamp_stay_out_of_the_period(self):
        self.set_move(1, "achieved", "2027-01-01T00:00:00")
        self.set_move(2, "achieved", "not a date")
        poli = self.stats()["polibrary"]
        self.assertEqual((poli["achieved_moves"], poli["achieved_in_period"]), (2, 0))

    # --- wishlist ---

    def test_wishlist_transitions_are_never_inferred(self):
        self.set_move(1, "wishlist")
        self.set_move(2, "achieved")  # may or may not have been wished for; not recorded
        wish = self.stats()["wishlist"]
        self.assertEqual(wish["on_wishlist_now"], 1)
        self.assertIsNone(wish["achieved_from_wishlist"])

    # --- Bingo ---

    def tick(self, *indexes, when="2026-08-10T10:00:00", done=1, user_id=1):
        for index in indexes:
            self.db.execute(
                "INSERT OR REPLACE INTO user_bingo_state (user_id, square_index, is_completed, updated_at)"
                " VALUES (?, ?, ?, ?)",
                (user_id, index, done, when),
            )

    def test_squares_count_ticked_squares_and_those_ticked_in_the_period(self):
        self.tick(0, 1, 2)
        self.tick(3, when="2026-06-01T10:00:00")
        self.tick(4, done=0)  # ticked and un-ticked
        self.tick(5, user_id=2)
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["squares_done"], bingo["squares_in_period"]), (4, 3))
        self.assertEqual((bingo["lines_done"], bingo["full_card"]), (1, False))  # squares 0-3 are row 0

    def test_a_line_is_dated_by_its_last_square(self):
        self.tick(0, 1, 2, when="2026-06-01T10:00:00")
        self.tick(3, when="2026-08-01T10:00:00")  # completes row 0
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["lines_done"], bingo["lines_in_period"]), (1, 1))

    def test_a_line_finished_before_july_is_not_a_period_line(self):
        self.tick(0, 5, 10, 15, when="2026-06-01T10:00:00")  # diagonal
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["lines_done"], bingo["lines_in_period"]), (1, 0))

    def test_a_line_with_an_undated_square_is_not_a_period_line(self):
        self.tick(1, 5, 9, when="2026-08-01T10:00:00")
        self.tick(13, when="garbage")  # column 1
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["lines_done"], bingo["lines_in_period"]), (1, 0))

    def test_full_card_has_every_line(self):
        self.tick(*range(16))
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["full_card"], bingo["full_card_in_period"]), (True, True))
        self.assertEqual((bingo["lines_done"], bingo["lines_in_period"]), (10, 10))

    def test_full_card_is_dated_by_its_last_square(self):
        self.tick(*range(15), when="2026-06-01T10:00:00")
        self.tick(15, when="2026-08-01T10:00:00")
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["full_card"], bingo["full_card_in_period"]), (True, True))
        self.tick(*range(16), when="2026-06-01T10:00:00")
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["full_card"], bingo["full_card_in_period"]), (True, False))

    def test_legacy_checked_items_count_on_their_card_position(self):
        self.db.execute("INSERT INTO user_bingo_cards (user_id, bingo_item_id, position) VALUES (1, 70, 6)")
        self.db.execute("INSERT INTO user_bingo_cards (user_id, bingo_item_id, position) VALUES (1, 71, 7)")
        self.db.execute("INSERT INTO user_bingo_checked VALUES (1, 70, '2026-09-01T10:00:00')")
        self.db.execute("INSERT INTO user_bingo_checked VALUES (1, 71, '2026-09-01T10:00:00')")
        self.tick(7, when="2026-05-01T10:00:00")  # the state row wins for square 7
        bingo = self.stats()["bingo"]
        self.assertEqual((bingo["squares_done"], bingo["squares_in_period"]), (2, 1))

    def test_new_or_reset_board_and_unknown_user_have_no_bingo_or_moves(self):
        self.tick(0, user_id=2)
        for stats in (self.stats(), self.stats(user_id=99)):
            self.assertEqual(stats["bingo"]["squares_done"], 0)
            self.assertEqual(stats["bingo"]["lines_done"], 0)
            self.assertEqual(stats["polibrary"]["achieved_moves"], 0)
            self.assertEqual(stats["wishlist"]["on_wishlist_now"], 0)

    def test_progress_is_reported_even_without_any_attended_class(self):
        self.set_move(1, "achieved")
        stats = self.stats()
        self.assertEqual(stats["total_sessions"], 0)
        self.assertEqual(stats["polibrary"]["achieved_moves"], 1)


if __name__ == "__main__":
    unittest.main()
