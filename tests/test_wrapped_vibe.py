import unittest

from wrapped_stats import _empty_stats
from wrapped_vibe import (
    FALLBACK_VIBE,
    TIE_BREAK_ORDER,
    VIBE_CONTENT,
    VIBE_RULES,
    classify_vibe,
    get_vibe,
    score_vibes,
)

PERIOD = {"start": "2026-07-01", "end": "2026-12-01"}


def make_stats(types=None, achieved=0, wishlist=0, bingo=0, streak=0):
    """Stats shaped like get_wrapped_stats output. ``types`` maps class type to sessions."""
    stats = _empty_stats(PERIOD)
    types = types or {}
    stats["by_class_type"] = [{"class_type": name, "sessions": n, "minutes": n * 60} for name, n in types.items()]
    stats["total_sessions"] = sum(types.values())
    stats["polibrary"]["achieved_moves"] = achieved
    stats["wishlist"]["on_wishlist_now"] = wishlist
    stats["bingo"]["squares_in_period"] = bingo
    stats["longest_weekly_streak"] = {"weeks": streak, "start_week": None, "end_week": None}
    return stats


class VibeClassifierTests(unittest.TestCase):
    def test_empty_and_new_members_are_rising_stars(self):
        self.assertEqual(classify_vibe(make_stats()), "rising_star")
        self.assertEqual(classify_vibe(make_stats({"Pole Sport": 2})), "rising_star")

    def test_each_personality_wins_with_its_own_evidence(self):
        cases = {
            "spin_addict": make_stats({"Spinning Pole": 5, "Pole Sport": 3}),
            "powerhouse": make_stats({"Static Pole": 5, "Pole Sport": 3}),
            "free_spirit": make_stats({"Open Training": 4, "Pole Sport": 4}),
            "collector": make_stats(achieved=10),
            "dreamer": make_stats(wishlist=8),
            "completionist": make_stats(bingo=9),
            "ritualist": make_stats(streak=6),
            "explorer": make_stats({"Pole Sport": 3, "Flexibility": 2, "Open Training": 2}),
        }
        for expected, stats in cases.items():
            with self.subTest(expected):
                self.assertEqual(classify_vibe(stats), expected)

    def test_pole_sport_alone_signals_neither_spin_nor_static(self):
        scores = score_vibes(make_stats({"Pole Sport": 20}))
        self.assertEqual(scores["spin_addict"], 0.0)
        self.assertEqual(scores["powerhouse"], 0.0)

    def test_class_type_names_are_normalised(self):
        self.assertEqual(classify_vibe(make_stats({"spinning_pole": 4})), "spin_addict")
        self.assertEqual(classify_vibe(make_stats({" STATIC POLE ": 4})), "powerhouse")

    def test_minimum_evidence_is_required(self):
        # Right share but too few sessions.
        self.assertEqual(score_vibes(make_stats({"Spinning Pole": 2}))["spin_addict"], 0.0)
        # Enough sessions but too small a share.
        self.assertEqual(score_vibes(make_stats({"Spinning Pole": 3, "Pole Sport": 10}))["spin_addict"], 0.0)
        # Just enough of both.
        self.assertGreater(score_vibes(make_stats({"Spinning Pole": 3, "Pole Sport": 7}))["spin_addict"], 0.0)
        self.assertEqual(score_vibes(make_stats(achieved=4))["collector"], 0.0)
        self.assertGreater(score_vibes(make_stats(achieved=5))["collector"], 0.0)
        self.assertEqual(score_vibes(make_stats(streak=3))["ritualist"], 0.0)
        self.assertEqual(score_vibes(make_stats(bingo=3))["completionist"], 0.0)
        self.assertEqual(score_vibes(make_stats(wishlist=3))["dreamer"], 0.0)

    def test_explorer_ignores_unspecified_and_one_off_types(self):
        stats = make_stats({"Pole Sport": 3, "Flexibility": 1, "Open Training": 2, "Unspecified": 5})
        self.assertEqual(score_vibes(stats)["explorer"], 0.0)

    def test_scores_are_capped_and_rounded(self):
        scores = score_vibes(make_stats(achieved=99, streak=7))
        self.assertEqual(scores["collector"], 1.0)
        self.assertEqual(scores["ritualist"], 0.88)

    def test_higher_score_beats_tie_break_priority(self):
        # Ritualist 0.5 outranks Powerhouse at 1.0 in the tie-break list, but score comes first.
        stats = make_stats({"Static Pole": 5}, streak=4)
        self.assertEqual(classify_vibe(stats), "powerhouse")

    def test_ties_follow_the_tie_break_order(self):
        stats = make_stats(achieved=15, wishlist=10, bingo=12, streak=8)
        scores = score_vibes(stats)
        self.assertEqual({scores[k] for k in ("collector", "dreamer", "completionist", "ritualist")}, {1.0})
        self.assertEqual(classify_vibe(stats), "ritualist")
        self.assertEqual(classify_vibe(make_stats(achieved=15, wishlist=10, bingo=12)), "completionist")
        self.assertEqual(classify_vibe(make_stats(achieved=15, wishlist=10)), "collector")
        self.assertEqual(classify_vibe(make_stats({"Spinning Pole": 6, "Static Pole": 6})), "spin_addict")

    def test_same_input_always_gives_same_answer(self):
        stats = make_stats({"Pole Sport": 3, "Flexibility": 2, "Open Training": 2}, achieved=6, bingo=6, streak=7)
        results = {classify_vibe(stats) for _ in range(50)}
        self.assertEqual(results, {"ritualist"})

    def test_demo_member_is_a_ritualist(self):
        stats = make_stats({"Pole Sport": 9, "Flexibility": 3, "Open Training": 2}, achieved=6, wishlist=2, bingo=6, streak=7)
        scores = score_vibes(stats)
        self.assertEqual(scores["ritualist"], 0.88)
        self.assertEqual(scores["explorer"], 0.75)
        self.assertEqual(scores["completionist"], 0.5)
        self.assertEqual(classify_vibe(stats), "ritualist")

    def test_rules_are_configurable(self):
        rules = {**VIBE_RULES, "collector": {"metric": "achieved_moves", "minimum": 1, "target": 2}}
        self.assertEqual(classify_vibe(make_stats(achieved=1), rules), "collector")
        self.assertEqual(classify_vibe(make_stats(achieved=1)), "rising_star")

    def test_every_personality_has_positive_card_copy(self):
        self.assertEqual(set(VIBE_CONTENT), set(TIE_BREAK_ORDER))
        self.assertEqual(set(VIBE_RULES) | {FALLBACK_VIBE}, set(TIE_BREAK_ORDER))
        for key, copy in VIBE_CONTENT.items():
            with self.subTest(key):
                self.assertTrue(copy["name"] and copy["tagline"] and copy["basis"])
                text = " ".join(copy.values()).lower()
                for word in ("rank", "best", "top ", "more than", "less than", "behind", "worst"):
                    self.assertNotIn(word, text)

    def test_get_vibe_returns_card_copy(self):
        vibe = get_vibe(make_stats(streak=8))
        self.assertEqual(vibe["key"], "ritualist")
        self.assertEqual(vibe["name"], "The Ritualist")


if __name__ == "__main__":
    unittest.main()
