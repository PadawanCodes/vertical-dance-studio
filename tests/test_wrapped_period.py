import unittest
from datetime import date, datetime, timedelta

from tests.test_wrapped_stats import EMAIL, WrappedStatsTests
from wrapped_stats import SAMPLE_VARIANTS, get_wrapped_stats, period_info, sample_wrapped_stats, summary_highlights
from wrapped_vibe import get_vibe


class PeriodInfoTests(unittest.TestCase):
    def test_default_season(self):
        info = period_info(date(2026, 7, 1), date(2026, 12, 31))
        self.assertEqual(info["edition"], "2026")
        self.assertEqual(info["since"], "July")
        self.assertEqual([m["key"] for m in info["months"]], [f"2026-{m:02d}" for m in range(7, 13)])
        self.assertEqual([m["abbr"] for m in info["months"]], ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])

    def test_range_across_new_year(self):
        info = period_info(date(2026, 11, 15), date(2027, 2, 10))
        self.assertEqual(info["edition"], "2026/27")
        self.assertEqual(info["since"], "15 November")
        self.assertEqual([m["key"] for m in info["months"]], ["2026-11", "2026-12", "2027-01", "2027-02"])

    def test_single_day_and_full_year(self):
        self.assertEqual(len(period_info(date(2026, 3, 3), date(2026, 3, 3))["months"]), 1)
        self.assertEqual(len(period_info(date(2026, 1, 1), date(2026, 12, 31))["months"]), 12)


class CustomRangeTests(unittest.TestCase):
    """Statistics for a range other than the default, checked against an independent count."""

    def setUp(self):
        self.fx = WrappedStatsTests("add")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        # Every Tuesday 18:00 of 2027 from Jan 5, 60 minutes; every 4th one is Open Training; every 5th is waitlisted.
        self.tuesdays = []
        day = date(2027, 1, 5)
        for i in range(52):
            kind = "Open Training" if i % 4 == 3 else "Pole Sport"
            status = "waiting" if i % 5 == 4 else "enrolled"
            self.fx.add(f"{day.isoformat()}T18:00", minutes=60, class_type=kind, status=status)
            self.tuesdays.append((day, kind, status))
            day += timedelta(days=7)

    def stats(self, start, end, now):
        return get_wrapped_stats(self.fx.db, 1, now, start=start, end=end)

    def expected(self, start, end, now):
        return [
            (d, kind) for d, kind, status in self.tuesdays
            if status == "enrolled" and start <= d <= end and datetime.combine(d, datetime.min.time()) + timedelta(hours=19) <= now
        ]

    def test_counts_hours_and_open_training_match_an_independent_count(self):
        start, end, now = date(2027, 2, 1), date(2027, 4, 30), datetime(2027, 3, 15, 12, 0)
        want = self.expected(start, end, now)
        stats = self.stats(start, end, now)
        self.assertEqual(stats["total_sessions"], len(want))
        self.assertEqual(stats["total_hours"], float(len(want)))
        self.assertEqual(stats["open_training_sessions"], sum(1 for _, kind in want if kind == "Open Training"))
        self.assertEqual(stats["period"], {"start": "2027-02-01", "end": "2027-03-15"})
        self.assertEqual(sum(stats["monthly_sessions"].values()), len(want))
        self.assertEqual(set(stats["monthly_sessions"]), {"2027-02", "2027-03"})

    def test_end_date_is_inclusive_and_caps_the_period(self):
        # Feb 2 is a Tuesday: a range ending that day includes its 18:00 class once it has finished.
        stats = self.stats(date(2027, 1, 1), date(2027, 2, 2), datetime(2027, 6, 1))
        self.assertEqual(stats["period"]["end"], "2027-02-02")
        self.assertEqual(stats["total_sessions"], len(self.expected(date(2027, 1, 1), date(2027, 2, 2), datetime(2027, 6, 1))))
        self.assertIn("2027-02-02", [d.isoformat() for d, *_ in self.tuesdays])

    def test_other_years_are_excluded(self):
        self.assertEqual(self.stats(date(2026, 7, 1), date(2026, 12, 31), datetime(2027, 6, 1))["total_sessions"], 0)

    def test_weekly_streak_follows_the_range(self):
        start, end, now = date(2027, 3, 1), date(2027, 3, 31), datetime(2027, 4, 5)
        want = [d for d, _ in self.expected(start, end, now)]
        longest = run = 0
        previous = None
        for d in want:  # a waitlisted Tuesday leaves a gap week, which ends the run
            run = run + 1 if previous and d - previous == timedelta(days=7) else 1
            longest, previous = max(longest, run), d
        streak = self.stats(start, end, now)["longest_weekly_streak"]
        self.assertEqual(streak["weeks"], longest)
        self.assertLess(longest, len(want))

    def test_before_the_range_starts_there_is_nothing(self):
        stats = self.stats(date(2027, 5, 1), date(2027, 6, 30), datetime(2027, 4, 1))
        self.assertEqual(stats["total_sessions"], 0)
        self.assertEqual(stats["period"], {"start": "2027-05-01", "end": "2027-05-01"})


class SampleDataTests(unittest.TestCase):
    RANGES = (
        (date(2026, 7, 1), date(2026, 12, 31)),
        (date(2026, 3, 3), date(2026, 3, 3)),
        (date(2026, 11, 20), date(2027, 1, 10)),
        (date(2026, 1, 1), date(2026, 12, 31)),
    )

    def test_every_variant_has_the_shape_the_cards_expect(self):
        shape = set(sample_wrapped_stats(*self.RANGES[0], "empty"))
        for start, end in self.RANGES:
            months = {m["key"] for m in period_info(start, end)["months"]}
            for variant in SAMPLE_VARIANTS:
                stats = sample_wrapped_stats(start, end, variant)
                self.assertEqual(set(stats), shape)
                self.assertTrue(set(stats["monthly_sessions"]) <= months, (start, end, variant))
                self.assertTrue(get_vibe(stats)["name"])  # the vibe and summary cards can be built from it
                summary_highlights(stats)

    def test_variants_tell_different_stories(self):
        start, end = self.RANGES[0]
        full, new, empty = (sample_wrapped_stats(start, end, v) for v in SAMPLE_VARIANTS)
        self.assertGreater(full["total_sessions"], new["total_sessions"], "a busy student attends more than a new member")
        self.assertEqual(new["total_sessions"], 3)
        self.assertEqual(new["polibrary"]["achieved_moves"], 0)
        self.assertEqual(empty["total_sessions"], 0)
        self.assertIsNone(empty["most_active_month"])
        self.assertEqual(summary_highlights(empty), [])

    def test_sample_is_deterministic(self):
        start, end = self.RANGES[0]
        self.assertEqual(sample_wrapped_stats(start, end), sample_wrapped_stats(start, end))

    def test_sample_figures_are_internally_consistent(self):
        stats = sample_wrapped_stats(*self.RANGES[0])
        self.assertEqual(sum(stats["monthly_sessions"].values()), stats["total_sessions"])
        self.assertEqual(sum(t["sessions"] for t in stats["by_class_type"]), stats["total_sessions"])
        self.assertEqual(stats["guided_sessions"] + stats["open_training_sessions"], stats["total_sessions"])
        self.assertEqual(stats["total_hours"], round(stats["total_minutes"] / 60, 1))


if __name__ == "__main__":
    unittest.main()
