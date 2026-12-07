"""Vertical Wrapped 2026 statistics for a single student.

Read-only: runs SELECTs over the existing ``users``, ``enrollments`` and
``classes`` tables and never writes. It has no Flask dependency; callers pass
an open sqlite3 connection, the authenticated user's id and the studio-local
"now" (``get_current_time()`` in app.py).

What "attended" means
---------------------
The schema has no check-in or attendance flag, and cancelling deletes the
enrollment row. A session therefore counts as attended when the student holds
an ``enrolled`` spot (waiting-list rows never count) and the class has already
finished: start_time + duration_minutes <= now. This is the closest signal
the data offers; a no-show is indistinguishable from an attendance.

Open training is not read from ``open_training_requests``. Approving a request
already creates a normal ``classes`` row (class_type 'Open Training') plus one
enrollment per participant, so reading the requests as well would count each
session twice.

Each class is counted once per student, even if the enrollments table holds
several rows for the same class (e.g. the email stored with different casing).

Durations are the scheduled ``classes.duration_minutes``; actual session
length is not recorded.

Polibrary, Pole Diary, wishlist and Bingo
-----------------------------------------
These come from rows that hold the *current* state, so each figure says which
kind of claim the data supports:

* ``user_move_status`` keeps one row per move and overwrites it on every
  change; ``updated_at`` is when the status was last set. Counts of achieved
  moves are therefore *current progress*. ``achieved_in_period`` is the
  narrower "status last set to achieved since July" and is the only
  period-based move figure. Earlier statuses are not kept, so a wishlist move
  that became achieved cannot be told apart from a move that was achieved
  directly. ``wishlist["achieved_from_wishlist"]`` is therefore always None
  until such transitions are recorded; it is never inferred.
* ``user_bingo_state.updated_at`` is when a square was last ticked, so squares
  and lines have real completion times (a line is done when its last square
  is). Resetting the board deletes its rows, so only the *current* board is
  visible; boards completed before a reset are gone.

Timestamps in those tables are written with ``datetime.utcnow()``. Pass the
studio tzinfo as ``tz`` so they are compared with the Wrapped window in studio
time; without it they are read as UTC.
"""

import calendar
from datetime import datetime, timedelta, timezone

# Default recap window. The admin can change it (Studio > Vertical Wrapped); callers then pass
# ``start``/``end`` dates to ``get_wrapped_stats``.
WRAPPED_START = datetime(2026, 7, 1)
WRAPPED_END = datetime(2026, 12, 31, 23, 59, 59)

# Keep in step with BINGO_SIZE and _bingo_has_four_in_a_row in app.py (4 x 4 board).
_BINGO_GRID = 4
_BINGO_SIZE = _BINGO_GRID * _BINGO_GRID
_BINGO_LINES = tuple(
    [tuple(r * _BINGO_GRID + c for c in range(_BINGO_GRID)) for r in range(_BINGO_GRID)]
    + [tuple(r * _BINGO_GRID + c for r in range(_BINGO_GRID)) for c in range(_BINGO_GRID)]
    + [tuple(i * _BINGO_GRID + i for i in range(_BINGO_GRID))]
    + [tuple(i * _BINGO_GRID + (_BINGO_GRID - 1 - i) for i in range(_BINGO_GRID))]
)

_OPEN_TRAINING = "open training"
_UNSPECIFIED_TYPE = "Unspecified"


def _type_key(class_type):
    return (class_type or "").replace("_", " ").strip().casefold()


def _is_open_training(class_type):
    return _type_key(class_type) == _OPEN_TRAINING


def _window(start=None, end=None):
    """(first moment, last moment) of the recap window; ``start``/``end`` are inclusive dates."""
    first = datetime.combine(start, datetime.min.time()) if start else WRAPPED_START
    last = datetime.combine(end, datetime.max.time()).replace(microsecond=0) if end else WRAPPED_END
    return first, last


def _fetch_attended_sessions(db, email, now, window):
    """Distinct finished sessions inside the Wrapped window, oldest first.

    Returns a list of dicts: class_id, start (datetime), minutes, class_type.
    """
    rows = db.execute(
        """
        SELECT DISTINCT c.id, c.start_time, c.duration_minutes, c.class_type
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.participant_email = ? COLLATE NOCASE
          AND e.status = 'enrolled'
        """,
        (email,),
    ).fetchall()

    sessions = {}
    for class_id, start_time, duration_minutes, class_type in rows:
        try:
            start = datetime.fromisoformat(start_time)
        except (TypeError, ValueError):
            continue
        minutes = max(int(duration_minutes or 0), 0)
        if not (window[0] <= start <= window[1]):
            continue
        if start + timedelta(minutes=minutes) > now:
            continue
        sessions[class_id] = {
            "class_id": class_id,
            "start": start,
            "minutes": minutes,
            "class_type": (class_type or "").strip() or _UNSPECIFIED_TYPE,
        }
    return sorted(sessions.values(), key=lambda s: (s["start"], s["class_id"]))


def _longest_weekly_streak(starts):
    """Longest run of consecutive Monday-start weeks with at least one session.

    Several sessions in one week count as one week. Returns
    {"weeks", "start_week", "end_week"} using the Monday dates of the first
    and last week of the run, or weeks=0 with None dates when there are none.
    """
    weeks = sorted({(s.date() - timedelta(days=s.weekday())) for s in starts})
    best = (0, None, None)
    run_start = None
    previous = None
    for week in weeks:
        if previous is not None and week - previous == timedelta(days=7):
            length = (week - run_start).days // 7 + 1
        else:
            run_start = week
            length = 1
        if length > best[0]:
            best = (length, run_start, week)
        previous = week
    weeks_count, first, last = best
    return {
        "weeks": weeks_count,
        "start_week": first.isoformat() if first else None,
        "end_week": last.isoformat() if last else None,
    }


def _empty_progress():
    return {
        "polibrary": {
            "moves_in_library": 0,
            "achieved_moves": 0,
            "both_sides_moves": 0,
            "achieved_in_period": 0,
        },
        "wishlist": {"on_wishlist_now": 0, "achieved_from_wishlist": None},
        "bingo": {
            "board_size": _BINGO_SIZE,
            "squares_done": 0,
            "squares_in_period": 0,
            "lines_done": 0,
            "lines_in_period": 0,
            "full_card": False,
            "full_card_in_period": False,
        },
    }


def _empty_stats(period):
    return {
        "period": period,
        "total_sessions": 0,
        "guided_sessions": 0,
        "open_training_sessions": 0,
        "total_minutes": 0,
        "total_hours": 0.0,
        "by_class_type": [],
        "monthly_sessions": {},
        "most_active_month": None,
        "longest_weekly_streak": _longest_weekly_streak([]),
        **_empty_progress(),
    }


def _to_studio_time(value, tz):
    """Parse a stored timestamp (naive values are UTC) into naive studio time.

    Returns None for missing or unparseable values.
    """
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(tz or timezone.utc).replace(tzinfo=None)


def _in_window(moment, window):
    return moment is not None and window[0] <= moment <= window[1]


def _polibrary_and_wishlist(db, user_id, tz, window):
    rows = db.execute(
        "SELECT status, updated_at FROM user_move_status WHERE user_id = ?", (user_id,)
    ).fetchall()
    achieved = both_sides = achieved_in_period = on_wishlist = 0
    for status, updated_at in rows:
        if status == "wishlist":
            on_wishlist += 1
        elif status in ("achieved", "both_sides"):
            achieved += 1
            both_sides += status == "both_sides"
            achieved_in_period += _in_window(_to_studio_time(updated_at, tz), window)
    library = db.execute("SELECT COUNT(*) FROM pole_moves").fetchone()[0]
    return {
        "polibrary": {
            "moves_in_library": library,
            "achieved_moves": achieved,
            "both_sides_moves": both_sides,
            "achieved_in_period": achieved_in_period,
        },
        "wishlist": {"on_wishlist_now": on_wishlist, "achieved_from_wishlist": None},
    }


def _bingo(db, user_id, tz, window):
    """Squares and lines on the current board, with completion times.

    A square is done when ``user_bingo_state`` says so, or (legacy rows) when
    its item is in ``user_bingo_checked``; the state row wins when both exist.
    """
    done = {}  # square index -> completion time in studio time, or None
    for index, updated_at in db.execute(
        "SELECT square_index, updated_at FROM user_bingo_state"
        " WHERE user_id = ? AND is_completed = 1 AND square_index BETWEEN 0 AND ?",
        (user_id, _BINGO_SIZE - 1),
    ):
        done[index] = _to_studio_time(updated_at, tz)
    for index, checked_at in db.execute(
        """
        SELECT ubc.position, ubch.checked_at
        FROM user_bingo_checked ubch
        JOIN user_bingo_cards ubc
          ON ubc.user_id = ubch.user_id AND ubc.bingo_item_id = ubch.bingo_item_id
        WHERE ubch.user_id = ? AND ubc.position BETWEEN 0 AND ?
        """,
        (user_id, _BINGO_SIZE - 1),
    ):
        done.setdefault(index, _to_studio_time(checked_at, tz))

    def finished_in_period(indexes):
        # Done once the last square is ticked; one undated square leaves it undated.
        times = [done[i] for i in indexes]
        return None not in times and _in_window(max(times), window)

    complete_lines = [line for line in _BINGO_LINES if all(i in done for i in line)]
    full_card = len(done) == _BINGO_SIZE
    return {
        "board_size": _BINGO_SIZE,
        "squares_done": len(done),
        "squares_in_period": sum(_in_window(t, window) for t in done.values()),
        "lines_done": len(complete_lines),
        "lines_in_period": sum(finished_in_period(line) for line in complete_lines),
        "full_card": full_card,
        "full_card_in_period": full_card and finished_in_period(done),
    }


def _attendance_stats(sessions):
    total_minutes = sum(s["minutes"] for s in sessions)
    open_count = sum(1 for s in sessions if _is_open_training(s["class_type"]))

    by_type = {}
    by_month = {}
    for s in sessions:
        entry = by_type.setdefault(_type_key(s["class_type"]), {"class_type": s["class_type"], "sessions": 0, "minutes": 0})
        entry["sessions"] += 1
        entry["minutes"] += s["minutes"]
        month = by_month.setdefault(s["start"].strftime("%Y-%m"), {"sessions": 0, "minutes": 0})
        month["sessions"] += 1
        month["minutes"] += s["minutes"]

    # Busiest month: most sessions, then most minutes, then the earliest month.
    top_month = min(by_month, key=lambda m: (-by_month[m]["sessions"], -by_month[m]["minutes"], m))

    return {
        "total_sessions": len(sessions),
        "guided_sessions": len(sessions) - open_count,
        "open_training_sessions": open_count,
        "total_minutes": total_minutes,
        "total_hours": round(total_minutes / 60, 1),
        "by_class_type": sorted(
            by_type.values(), key=lambda t: (-t["sessions"], -t["minutes"], t["class_type"].casefold())
        ),
        "monthly_sessions": {m: by_month[m]["sessions"] for m in sorted(by_month)},
        "most_active_month": {"month": top_month, "sessions": by_month[top_month]["sessions"]},
        "longest_weekly_streak": _longest_weekly_streak([s["start"] for s in sessions]),
    }


def get_wrapped_stats(db, user_id, now, tz=None, start=None, end=None):
    """Wrapped statistics for ``user_id`` from ``start`` up to ``now``, capped at ``end``.

    ``start``/``end`` are inclusive dates and default to July 1 - Dec 31, 2026.
    ``now`` is naive studio-local time; ``tz`` is the studio tzinfo used to read
    the UTC timestamps of move statuses and Bingo squares (see the module
    docstring). Unknown users get the empty result.
    """
    window = _window(start, end)
    start_date = window[0].date()
    end_date = max(min(now.date(), window[1].date()), start_date)
    period = {"start": start_date.isoformat(), "end": end_date.isoformat()}

    user = db.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        return _empty_stats(period)
    email = (user[0] or "").strip()

    stats = _empty_stats(period)
    sessions = _fetch_attended_sessions(db, email, now, window) if email else []
    if sessions:
        stats.update(_attendance_stats(sessions))
    stats.update(_polibrary_and_wishlist(db, user_id, tz, window))
    stats["bingo"] = _bingo(db, user_id, tz, window)
    return stats


def period_info(start, end):
    """Labels for the configured recap range (dates), used by the cards and the share image.

    edition: "2026", or "2026/27" when the range crosses New Year.
    since:   "July" when the range starts on the 1st, otherwise "15 July".
    months:  every calendar month the range touches, for the monthly bar chart.
    """
    edition = str(start.year) if start.year == end.year else f"{start.year}/{str(end.year)[-2:]}"
    since = calendar.month_name[start.month] if start.day == 1 else f"{start.day} {calendar.month_name[start.month]}"
    months = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append({"key": f"{year:04d}-{month:02d}", "abbr": calendar.month_abbr[month]})
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return {"edition": edition, "since": since, "months": months}


# Test data for the admin preview. Nothing here reads or writes the database.
SAMPLE_VARIANTS = ("full", "new", "empty")
_SAMPLE_TYPES = ("Spinning Pole", "Pole Sport", "Static Pole", "Open Training", "Pole Sport")


def sample_wrapped_stats(start, end, variant="full"):
    """Made-up statistics in the shape ``get_wrapped_stats`` returns.

    full:  a busy student, one session every three days across the whole range.
    new:   a new member, three sessions in the first fortnight and nothing else.
    empty: no activity at all.
    """
    period = {"start": start.isoformat(), "end": end.isoformat()}
    stats = _empty_stats(period)
    if variant == "empty":
        return stats
    span = (end - start).days
    offsets = [0, 3, 6] if variant == "new" else list(range(0, span + 1, 3))
    sessions = []
    for i, offset in enumerate(offsets):
        day = min(offset, span)
        sessions.append({
            "class_id": i + 1,
            "start": datetime.combine(start + timedelta(days=day), datetime.min.time()) + timedelta(hours=18),
            "minutes": 75 if i % 3 == 0 else 60,
            "class_type": _SAMPLE_TYPES[i % len(_SAMPLE_TYPES)],
        })
    stats.update(_attendance_stats(sessions))
    if variant == "full":
        stats["polibrary"] = {"moves_in_library": 80, "achieved_moves": 12, "both_sides_moves": 3, "achieved_in_period": 9}
        stats["wishlist"] = {"on_wishlist_now": 5, "achieved_from_wishlist": None}
        stats["bingo"] = {
            **stats["bingo"], "squares_done": 7, "squares_in_period": 7, "lines_done": 1, "lines_in_period": 1,
        }
    return stats


def summary_highlights(stats, limit=6):
    """Figures for the shareable summary image: [{"value", "label"}], at most ``limit``.

    Only claims the data supports and only figures that are worth showing (zeros
    and a one-week "streak" are left out). Counts only; nothing here identifies the
    student, and nothing is compared with other students.
    """
    items = []
    sessions = stats["total_sessions"]
    if sessions:
        items.append({"value": str(sessions), "label": "class" if sessions == 1 else "classes"})
    if stats["total_hours"] > 0:
        items.append({"value": f"{stats['total_hours']:g}", "label": "hours in class"})
    weeks = stats["longest_weekly_streak"]["weeks"]
    if weeks >= 2:
        items.append({"value": str(weeks), "label": "week streak"})
    busiest = stats["most_active_month"]
    if busiest:
        items.append({"value": calendar.month_name[int(busiest["month"][5:7])], "label": "busiest month"})
    achieved = stats["polibrary"]["achieved_moves"]
    if achieved:
        items.append({"value": str(achieved), "label": "move in your Pole Diary" if achieved == 1 else "moves in your Pole Diary"})
    squares = stats["bingo"]["squares_in_period"]
    if squares:
        items.append({"value": str(squares), "label": "Bingo square" if squares == 1 else "Bingo squares"})
    return items[:limit]
