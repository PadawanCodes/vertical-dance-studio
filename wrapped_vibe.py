"""Vertical Vibe: a deterministic, positive personality built from Wrapped stats.

Pure and Flask-free. Input is the dict returned by ``wrapped_stats.get_wrapped_stats``.
Nothing is random, nothing calls out to a service, and a student is only ever
measured against the targets below, never against other students.

Scoring
-------
Every personality reads one metric (see ``vibe_metrics``). The score is 0 when the
metric, or any ``requires`` metric, is below its minimum evidence. Otherwise it is
``min(metric / target, 1.0)`` rounded to 2 decimals. The highest score wins. Equal
scores go to the personality that comes first in ``TIE_BREAK_ORDER``. When nothing
reaches its minimum, the student is The Rising Star.

Class types: only the dedicated Spinning Pole and Static Pole classes signal a
spin or static preference. Pole Sport mixes both, so it counts towards the total
number of sessions but towards neither preference.

Collector and Dreamer read current Pole Diary state, not a time window, so their
copy says "so far" rather than "this year".
"""

SPIN_TYPES = frozenset({"spinning pole"})
STATIC_TYPES = frozenset({"static pole"})
OPEN_TRAINING_TYPES = frozenset({"open training"})
UNSPECIFIED_TYPE = "unspecified"
# A class type counts as "tried and kept" for The Explorer from this many sessions.
REPEAT_SESSIONS = 2

FALLBACK_VIBE = "rising_star"

# Ties on score are settled by this order (first wins).
TIE_BREAK_ORDER = (
    "ritualist",
    "completionist",
    "collector",
    "explorer",
    "dreamer",
    "spin_addict",
    "free_spirit",
    "powerhouse",
    FALLBACK_VIBE,
)

# metric: what is measured. minimum: evidence needed to score at all.
# target: the value that gives a full score. requires: extra minimum evidence.
VIBE_RULES = {
    "spin_addict": {
        "metric": "spin_share", "minimum": 0.30, "target": 0.60,
        "requires": {"spin_sessions": 3},
    },
    "powerhouse": {
        "metric": "static_share", "minimum": 0.30, "target": 0.60,
        "requires": {"static_sessions": 3},
    },
    "free_spirit": {
        "metric": "open_training_share", "minimum": 0.30, "target": 0.50,
        "requires": {"open_training_sessions": 3},
    },
    "collector": {"metric": "achieved_moves", "minimum": 5, "target": 15},
    "dreamer": {"metric": "wishlist_moves", "minimum": 4, "target": 10},
    "completionist": {"metric": "bingo_squares", "minimum": 4, "target": 12},
    "ritualist": {"metric": "streak_weeks", "minimum": 4, "target": 8},
    "explorer": {"metric": "repeat_class_types", "minimum": 3, "target": 4},
}

# Copy shown on the reveal card. Every line is positive and says nothing about
# other students.
VIBE_CONTENT = {
    "spin_addict": {
        "name": "The Spin Addict",
        "tagline": "Round and round, and you wouldn't have it any other way.",
        "basis": "You keep coming back to Spinning Pole.",
    },
    "powerhouse": {
        "name": "The Powerhouse",
        "tagline": "Strong, steady and holding it like it's nothing.",
        "basis": "Static Pole is where you shine.",
    },
    "free_spirit": {
        "name": "The Free Spirit",
        "tagline": "Your pole, your playlist, your rules.",
        "basis": "You love making the most of Open Training.",
    },
    "collector": {
        "name": "The Collector",
        "tagline": "Every move you land goes straight into the collection.",
        "basis": "So far, your Pole Diary is filling up beautifully.",
    },
    "dreamer": {
        "name": "The Dreamer",
        "tagline": "A wishlist full of moves, and a plan to get there.",
        "basis": "So far, you've saved plenty of moves you're excited to try.",
    },
    "completionist": {
        "name": "The Completionist",
        "tagline": "Every square is an invitation.",
        "basis": "You've been ticking off Bingo squares this season.",
    },
    "ritualist": {
        "name": "The Ritualist",
        "tagline": "Same studio, same joy, week after week.",
        "basis": "You keep a lovely rhythm of showing up.",
    },
    "explorer": {
        "name": "The Explorer",
        "tagline": "A little bit of everything, and loving all of it.",
        "basis": "You've tried different kinds of class and kept going back.",
    },
    FALLBACK_VIBE: {
        "name": "The Rising Star",
        "tagline": "Just getting started, and already shining.",
        "basis": "Your story is only beginning, and there is so much to unlock.",
    },
}


def _type_key(class_type):
    return (class_type or "").replace("_", " ").strip().casefold()


def _sessions_of(stats, type_names):
    return sum(t["sessions"] for t in stats["by_class_type"] if _type_key(t["class_type"]) in type_names)


def vibe_metrics(stats):
    """The numbers the rules read, taken from existing Wrapped stats only."""
    total = stats["total_sessions"]
    spin = _sessions_of(stats, SPIN_TYPES)
    static = _sessions_of(stats, STATIC_TYPES)
    open_training = _sessions_of(stats, OPEN_TRAINING_TYPES)

    def share(count):
        return count / total if total else 0.0

    return {
        "spin_sessions": spin,
        "spin_share": share(spin),
        "static_sessions": static,
        "static_share": share(static),
        "open_training_sessions": open_training,
        "open_training_share": share(open_training),
        "achieved_moves": stats["polibrary"]["achieved_moves"],
        "wishlist_moves": stats["wishlist"]["on_wishlist_now"],
        "bingo_squares": stats["bingo"]["squares_in_period"],
        "streak_weeks": stats["longest_weekly_streak"]["weeks"],
        "repeat_class_types": sum(
            1
            for t in stats["by_class_type"]
            if _type_key(t["class_type"]) != UNSPECIFIED_TYPE and t["sessions"] >= REPEAT_SESSIONS
        ),
    }


def _score(rule, metrics):
    if any(metrics[name] < minimum for name, minimum in rule.get("requires", {}).items()):
        return 0.0
    value = metrics[rule["metric"]]
    if value < rule["minimum"]:
        return 0.0
    return round(min(value / rule["target"], 1.0), 2)


def score_vibes(stats, rules=None):
    """Score of every personality, 0.0 to 1.0. The fallback always scores 0."""
    rules = VIBE_RULES if rules is None else rules
    metrics = vibe_metrics(stats)
    scores = {key: _score(rule, metrics) for key, rule in rules.items()}
    scores.setdefault(FALLBACK_VIBE, 0.0)
    return scores


def classify_vibe(stats, rules=None, tie_break_order=TIE_BREAK_ORDER):
    """Key of the winning personality: highest score, then tie-break order."""
    scores = score_vibes(stats, rules)
    rank = {key: index for index, key in enumerate(tie_break_order)}
    contenders = [
        (-score, rank.get(key, len(rank)), key)
        for key, score in scores.items()
        if key != FALLBACK_VIBE and score > 0
    ]
    return min(contenders)[2] if contenders else FALLBACK_VIBE


def get_vibe(stats, rules=None):
    """Winning personality with its card copy: key, name, tagline, basis."""
    key = classify_vibe(stats, rules)
    return {"key": key, **VIBE_CONTENT[key]}
