import json
import unittest

from wrapped_stats import _empty_stats, summary_highlights

PERIOD = {"start": "2026-07-01", "end": "2026-12-05"}


def full_stats():
    s = _empty_stats(PERIOD)
    s.update(
        total_sessions=14,
        total_hours=19.5,
        most_active_month={"month": "2026-10", "sessions": 6},
        longest_weekly_streak={"weeks": 7, "start_week": "2026-09-07", "end_week": "2026-10-19"},
    )
    s["polibrary"]["achieved_moves"] = 6
    s["bingo"]["squares_in_period"] = 6
    return s


class SummaryHighlightsTests(unittest.TestCase):
    def test_empty_member_has_no_highlights(self):
        self.assertEqual(summary_highlights(_empty_stats(PERIOD)), [])

    def test_full_member_gets_six_figures_in_order(self):
        items = summary_highlights(full_stats())
        self.assertEqual(
            [(i["value"], i["label"]) for i in items],
            [
                ("14", "classes"),
                ("19.5", "hours in class"),
                ("7", "week streak"),
                ("October", "busiest month"),
                ("6", "moves in your Pole Diary"),
                ("6", "Bingo squares"),
            ],
        )

    def test_whole_hours_have_no_decimal(self):
        s = full_stats()
        s["total_hours"] = 18.0
        self.assertEqual(summary_highlights(s)[1]["value"], "18")

    def test_one_week_is_not_a_streak(self):
        s = full_stats()
        s["longest_weekly_streak"]["weeks"] = 1
        self.assertNotIn("week streak", [i["label"] for i in summary_highlights(s)])

    def test_singular_labels(self):
        s = _empty_stats(PERIOD)
        s["total_sessions"] = 1
        s["polibrary"]["achieved_moves"] = 1
        s["bingo"]["squares_in_period"] = 1
        self.assertEqual(
            [i["label"] for i in summary_highlights(s)],
            ["class", "move in your Pole Diary", "Bingo square"],
        )

    def test_limit(self):
        self.assertEqual(len(summary_highlights(full_stats(), limit=4)), 4)

    def test_only_counts_and_labels_are_exposed(self):
        # The share image receives these dicts as JSON: nothing but value and label.
        items = summary_highlights(full_stats())
        self.assertTrue(all(set(i) == {"value", "label"} for i in items))
        json.dumps(items)


if __name__ == "__main__":
    unittest.main()
