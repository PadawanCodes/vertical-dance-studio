import os
import re
import sqlite3
import smtplib
import threading
import time
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage
from functools import wraps
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INTERMEDIARY_SURVEY_QUESTIONS = [
    {
        "title": "What do you think the name of the new studio is?",
        "subtitle": "We're curious what you're thinking about.",
        "placeholder": "Type your answer here…",
        "tone": "plum",
        "icon": "help",
    },
    {
        "title": "What do you wish to find in the new studio?",
        "subtitle": "Think classes, amenities, vibes, anything!",
        "placeholder": "Type your answer here…",
        "tone": "mustard",
        "icon": "sparkle",
    },
    {
        "title": "What has been missing from your pole workouts lately?",
        "subtitle": "We want to grow in the right way.",
        "placeholder": "Type your answer here…",
        "tone": "lilac",
        "icon": "star",
    },
    {
        "title": "What makes you show up at the studio everyday?",
        "subtitle": "We love what keeps you coming back.",
        "placeholder": "Type your answer here…",
        "tone": "olive",
        "icon": "heart",
    },
    {
        "title": "What makes a class feel truly worth it for you?",
        "subtitle": "Tell us what makes you leave happy.",
        "placeholder": "Type your answer here…",
        "tone": "plum",
        "icon": "sparkle",
    },
    {
        "title": "What makes you feel comfortable in a studio?",
        "subtitle": "Vibe, people, space, music — anything.",
        "placeholder": "Type your answer here…",
        "tone": "mustard",
        "icon": "heart",
    },
    {
        "title": "How many classes per week would you ideally attend?",
        "subtitle": "A realistic number works best.",
        "placeholder": "Type your answer here…",
        "tone": "lilac",
        "icon": "star",
    },
    {
        "title": "Anything you wish to tell us?",
        "subtitle": "Open floor — share whatever's on your mind.",
        "placeholder": "Type your answer here…",
        "tone": "mustard",
        "icon": "heart",
    },
]
DEFAULT_PRICE_OPTIONS = [
    ("First Class", "First class", 50, 1, "3 weeks", 1),
    ("One Class", "One class", 80, 1, "5 weeks", 2),
    ("Membership", "Membership class", 75, 1, "9 weeks", 3),
]
REQUIRED_MEMBERSHIP_OPTIONS = []
PRICE_AVAILABILITY_OPTIONS = ["1 day", "3 weeks", "5 weeks", "9 weeks", "13 weeks"]
DEFAULT_PRICE_AVAILABILITY = "5 weeks"
CLASS_ENROLLMENT_STATUSES = ["open", "closed"]
CLASS_TYPE_OPTIONS = ["Pole tricks & Flows", "Open training"]
CLASS_LEVEL_OPTIONS = ["beginner", "intermediate", "all levels"]
POLE_MOVE_CATEGORIES = [
    ("beginner", "Beginner"),
    ("intermediate", "Intermediate"),
    ("advanced", "Advanced"),
    ("transitions", "Transitions"),
    ("combos", "Combos"),
    ("dynamic_tricks", "Dynamic Tricks"),
]
COMBO_LEVEL_OPTIONS = ["beginner", "intermediate", "advanced"]
COMBO_SOURCE_CATEGORIES = ["beginner", "intermediate", "advanced", "dynamic_tricks"]
TRANSITION_SOURCE_CATEGORIES = ["beginner", "intermediate", "advanced"]
USER_EXPERIENCE_FIELDS = {
    "basic": [
        ("full_name", "Name"),
        ("email", "Email"),
        ("preferred_name", "I would like to be called by:"),
        ("pronouns", "Pronouns"),
        ("studio_start_date", "Start Date in Studio"),
        ("aerial_experience", "Aerial experience"),
        ("platform_start_date", "Platform Start Date"),
        ("has_injuries", "Any injuries?"),
        ("injuries_details", "If yes, add injuries details"),
        (
            "instructor_attention_notes",
            "Anything the instructors should be aware of / pay extra attention to?",
        ),
    ],
    "oracol": [
        ("spirit_animal", "🐆 Spirit animal:"),
        ("emotional_support_song", "🎶 Emotional support song:"),
        ("what_wanted_to_be_at_7", "💭 What did you want to be when you were 7?"),
        (
            "little_you_would_love_now",
            "🌟 What’s something little-you would absolutely love about you now?",
        ),
        ("pole_start_reason", "💌 What made you start pole?"),
        ("move_obsessed", "🔥 Move you’re currently obsessed with:"),
        ("move_humbles_weekly", "💔 Move that humbles you weekly:"),
        ("pre_class_ritual", "🍵 Pre-class ritual:"),
        ("post_class_ritual", "🍵 Post-class ritual:"),
        ("static_or_spin", "🌀 Static or spin?"),
        ("heels_or_barefoot", "👠 Heels or barefoot?"),
        ("freestyle_or_structured_combos", "🎵 Freestyle or structured combos?"),
        (
            "combo_builder_or_move_perfectionist",
            "🏗 Are you more of a combo-builder or a move-perfectionist?",
        ),
        (
            "before_difficult_move_whisper",
            "🌀 What do you whisper to yourself before that difficult move?",
        ),
        (
            "unexpected_pole_lesson",
            "🧩 What’s something unexpected pole has taught you?",
        ),
        ("older_self_message", "🌸 What would 80-year-old you tell you?"),
        ("feel_strongest_when", "💪 When do you feel the strongest?"),
        ("life_montage_song", "🎧 What song would play during your life montage?"),
        ("who_inspires_you_lately", "🌻 Who inspires you lately?"),
        (
            "what_pulls_you_forward",
            "🕊 What pulls you forward when everything feels heavy?",
        ),
        ("younger_self_thoughts", "💌 What would you tell your 10-year-old self?"),
    ],
}
PRONOUN_OPTIONS = {"she/her", "he/him", "they/them"}
ORACOL_USER_COLUMN_KEYS = {
    "spirit_animal",
    "emotional_support_song",
    "move_obsessed",
    "move_humbles_weekly",
    "post_class_ritual",
    "pole_start_reason",
    "younger_self_thoughts",
}


def normalize_windows_zip_paths():
    for name in os.listdir(BASE_DIR):
        if "\\" not in name:
            continue

        root = name.split("\\", 1)[0]
        if root not in {"templates", "static"}:
            continue

        source = os.path.join(BASE_DIR, name)
        relative_target = name.replace("\\", "/")
        target = os.path.join(BASE_DIR, relative_target)
        os.makedirs(os.path.dirname(target), exist_ok=True)

        if os.path.exists(target):
            os.remove(source)
        else:
            os.replace(source, target)


def resolve_db_path():
    configured = os.getenv("STUDIO_DB_PATH")
    if configured:
        configured_dir = os.path.dirname(configured)
        if configured_dir:
            os.makedirs(configured_dir, exist_ok=True)
        return configured

    if os.getenv("WEBSITE_SITE_NAME"):
        data_dir = "/home/data"
        os.makedirs(data_dir, exist_ok=True)
        return os.path.join(data_dir, "studio.db")

    return os.path.join(BASE_DIR, "studio.db")


def get_user_experience_field_defaults(section):
    return USER_EXPERIENCE_FIELDS.get(section, [])


def get_builtin_user_experience_keys(section):
    return {field_key for field_key, _ in USER_EXPERIENCE_FIELDS.get(section, [])}


def is_builtin_user_experience_field(section, field_key):
    return field_key in get_builtin_user_experience_keys(section)


def build_user_experience_field_key(db, section, label):
    base = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    if not base:
        base = "custom_field"

    candidate = base
    index = 2
    while db.execute(
        "SELECT 1 FROM user_experience_fields WHERE section = ? AND field_key = ?",
        (section, candidate),
    ).fetchone():
        candidate = f"{base}_{index}"
        index += 1
    return candidate


def ensure_user_experience_fields(db):
    for section, items in USER_EXPERIENCE_FIELDS.items():
        for index, (field_key, field_label) in enumerate(items):
            db.execute(
                """
                INSERT OR IGNORE INTO user_experience_fields (section, field_key, field_label, is_enabled, sort_order)
                VALUES (?, ?, ?, 1, ?)
                """,
                (section, field_key, field_label, index),
            )


def sync_oracol_user_experience_fields(db):
    expected = USER_EXPERIENCE_FIELDS.get("oracol", [])
    expected_keys = [field_key for field_key, _ in expected]
    expected_key_set = set(expected_keys)

    for index, (field_key, field_label) in enumerate(expected):
        db.execute(
            """
            UPDATE user_experience_fields
            SET field_label = ?,
                is_enabled = 1,
                sort_order = ?
            WHERE section = 'oracol' AND field_key = ?
            """,
            (field_label, index, field_key),
        )

    existing_rows = db.execute(
        "SELECT field_key FROM user_experience_fields WHERE section = 'oracol'"
    ).fetchall()
    keys_to_remove = [row["field_key"] for row in existing_rows if row["field_key"] not in expected_key_set]
    for field_key in keys_to_remove:
        db.execute(
            "DELETE FROM user_experience_fields WHERE section = 'oracol' AND field_key = ?",
            (field_key,),
        )
        db.execute(
            "DELETE FROM user_profile_custom_values WHERE section = 'oracol' AND field_key = ?",
            (field_key,),
        )


def get_user_experience_fields(db):
    rows = db.execute(
        """
        SELECT section, field_key, field_label, is_enabled, sort_order
        FROM user_experience_fields
        ORDER BY section ASC, sort_order ASC
        """
    ).fetchall()

    configured = {"basic": [], "oracol": []}
    for row in rows:
        row_dict = dict(row)
        row_dict["is_enabled"] = bool(row_dict["is_enabled"])
        section = row_dict["section"]
        if section not in configured:
            continue
        row_dict["is_builtin"] = is_builtin_user_experience_field(section, row_dict["field_key"])
        configured[section].append(row_dict)

    return configured


def get_enabled_user_experience_map(db, section):
    fields = get_user_experience_fields(db).get(section, [])
    return {
        item["field_key"]: item["field_label"]
        for item in fields
        if item.get("is_enabled")
    }


def move_field_after(fields, field_key, after_field_key):
    ordered = list(fields)
    field_index = next((index for index, item in enumerate(ordered) if item["field_key"] == field_key), None)
    anchor_index = next((index for index, item in enumerate(ordered) if item["field_key"] == after_field_key), None)
    if field_index is None or anchor_index is None:
        return ordered

    field_item = ordered.pop(field_index)
    anchor_index = next((index for index, item in enumerate(ordered) if item["field_key"] == after_field_key), None)
    if anchor_index is None:
        ordered.append(field_item)
        return ordered

    ordered.insert(anchor_index + 1, field_item)
    return ordered


def get_user_custom_values(db, user_id):
    rows = db.execute(
        """
        SELECT section, field_key, field_value
        FROM user_profile_custom_values
        WHERE user_id = ?
        """,
        (user_id,),
    ).fetchall()
    values = {"basic": {}, "oracol": {}}
    for row in rows:
        section = row["section"]
        if section not in values:
            continue
        values[section][row["field_key"]] = row["field_value"] or ""
    return values


def upsert_user_custom_values(db, user_id, section, values):
    for field_key, field_value in values.items():
        cleaned_value = (field_value or "").strip()
        if cleaned_value:
            db.execute(
                """
                INSERT INTO user_profile_custom_values (user_id, section, field_key, field_value)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, section, field_key) DO UPDATE SET field_value = excluded.field_value
                """,
                (user_id, section, field_key, cleaned_value),
            )
        else:
            db.execute(
                "DELETE FROM user_profile_custom_values WHERE user_id = ? AND section = ? AND field_key = ?",
                (user_id, section, field_key),
            )


DB_PATH = resolve_db_path()

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me")

_BOOTSTRAP_LOCK = threading.Lock()
_BOOTSTRAP_DONE = False
_WRITE_RATE_LOCK = threading.Lock()
_WRITE_RATE_BUCKETS = {}


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA busy_timeout = 10000")
        g.db.execute("PRAGMA journal_mode = WAL")
        g.db.execute("PRAGMA synchronous = NORMAL")
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS studio (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            owners TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS classes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            instructor TEXT NOT NULL,
            start_time TEXT NOT NULL,
            capacity INTEGER NOT NULL CHECK (capacity > 0),
            enrollment_status TEXT NOT NULL DEFAULT 'open',
            class_type TEXT NOT NULL DEFAULT 'Pole tricks & Flows',
            class_level TEXT NOT NULL DEFAULT 'all levels',
            planning_notes TEXT
        );

        CREATE TABLE IF NOT EXISTS class_open_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL,
            participant_name TEXT NOT NULL,
            participant_email TEXT NOT NULL,
            created_at TEXT NOT NULL,
            notified_at TEXT,
            UNIQUE(class_id, participant_email),
            FOREIGN KEY (class_id) REFERENCES classes(id)
        );

        CREATE TABLE IF NOT EXISTS announcements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
            membership_status TEXT NOT NULL DEFAULT 'not_active' CHECK (membership_status IN ('active', 'not_active')),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS enrollments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL,
            participant_name TEXT NOT NULL,
            participant_email TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('enrolled', 'waiting')),
            created_at TEXT NOT NULL,
            UNIQUE(class_id, participant_email),
            FOREIGN KEY (class_id) REFERENCES classes(id)
        );

        CREATE TABLE IF NOT EXISTS price_options (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL,
            amount_ron INTEGER NOT NULL CHECK (amount_ron >= 0),
            classes_count INTEGER NOT NULL DEFAULT 1 CHECK (classes_count > 0),
            availability_window TEXT NOT NULL DEFAULT '5 weeks',
            is_membership INTEGER NOT NULL DEFAULT 0 CHECK (is_membership IN (0, 1)),
            membership_start_date TEXT,
            membership_end_date TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS pole_moves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            combo_level TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            official_image_path TEXT
        );

        CREATE TABLE IF NOT EXISTS combo_move_items (
            combo_id INTEGER NOT NULL,
            move_id INTEGER NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (combo_id, move_id),
            FOREIGN KEY (combo_id) REFERENCES pole_moves(id),
            FOREIGN KEY (move_id) REFERENCES pole_moves(id)
        );

        CREATE TABLE IF NOT EXISTS enrollment_moves (
            enrollment_id INTEGER NOT NULL,
            pole_move_id INTEGER NOT NULL,
            PRIMARY KEY (enrollment_id, pole_move_id),
            FOREIGN KEY (enrollment_id) REFERENCES enrollments(id),
            FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id)
        );

        CREATE TABLE IF NOT EXISTS user_move_status (
            user_id INTEGER NOT NULL,
            pole_move_id INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('achieved', 'in_progress', 'wishlist')),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, pole_move_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id)
        );

        CREATE TABLE IF NOT EXISTS user_experience_fields (
            section TEXT NOT NULL CHECK (section IN ('basic', 'oracol')),
            field_key TEXT NOT NULL,
            field_label TEXT NOT NULL,
            is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
            sort_order INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (section, field_key)
        );

        CREATE TABLE IF NOT EXISTS user_profile_custom_values (
            user_id INTEGER NOT NULL,
            section TEXT NOT NULL CHECK (section IN ('basic', 'oracol')),
            field_key TEXT NOT NULL,
            field_value TEXT,
            PRIMARY KEY (user_id, section, field_key),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS user_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            price_option_id INTEGER,
            membership_name TEXT NOT NULL,
            availability_window TEXT NOT NULL,
            classes_count INTEGER NOT NULL CHECK (classes_count > 0),
            classes_used_offset INTEGER NOT NULL DEFAULT 0,
            start_date TEXT,
            end_date TEXT,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'past')),
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (price_option_id) REFERENCES price_options(id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memberships_one_active
        ON user_memberships(user_id)
        WHERE status = 'active';

        CREATE TABLE IF NOT EXISTS intermediary_survey_responses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            question_index INTEGER NOT NULL,
            answer TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS pole_move_photo_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pole_move_id INTEGER NOT NULL,
            user_id INTEGER,
            proposer_name TEXT,
            proposer_email TEXT,
            image_path TEXT NOT NULL,
            note TEXT,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            reviewed_by_user_id INTEGER,
            FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (reviewed_by_user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS pole_move_new_proposals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            proposer_name TEXT,
            proposer_email TEXT,
            move_name TEXT NOT NULL,
            category TEXT NOT NULL,
            image_path TEXT,
            note TEXT,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            reviewed_by_user_id INTEGER,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (reviewed_by_user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS late_drop_membership_charges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL,
            participant_email TEXT NOT NULL,
            price_option_id INTEGER NOT NULL,
            class_start_time TEXT NOT NULL,
            charged_at TEXT NOT NULL,
            UNIQUE(class_id, participant_email),
            FOREIGN KEY (class_id) REFERENCES classes(id),
            FOREIGN KEY (price_option_id) REFERENCES price_options(id)
        );

        CREATE INDEX IF NOT EXISTS idx_classes_start_time
        ON classes(start_time);

        CREATE INDEX IF NOT EXISTS idx_enrollments_class_status_created
        ON enrollments(class_id, status, created_at);

        CREATE INDEX IF NOT EXISTS idx_enrollments_email
        ON enrollments(participant_email);

        CREATE INDEX IF NOT EXISTS idx_enrollments_class_email
        ON enrollments(class_id, participant_email);

        CREATE INDEX IF NOT EXISTS idx_notifications_class_email
        ON class_open_notifications(class_id, participant_email);

        CREATE INDEX IF NOT EXISTS idx_announcements_created_at
        ON announcements(created_at);
        """
    )

    columns = {column["name"] for column in db.execute("PRAGMA table_info(enrollments)").fetchall()}
    if "price_ron" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN price_ron INTEGER")
    if "price_kind" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN price_kind TEXT")
    if "price_option_id" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN price_option_id INTEGER")
    if "paid_today" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN paid_today INTEGER NOT NULL DEFAULT 1")
    if "moves_notes" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN moves_notes TEXT")
    if "user_notes" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN user_notes TEXT")
    if "admin_notes" not in columns:
        db.execute("ALTER TABLE enrollments ADD COLUMN admin_notes TEXT")
        db.execute("UPDATE enrollments SET admin_notes = user_notes WHERE user_notes IS NOT NULL AND trim(user_notes) != ''")
    db.execute("UPDATE enrollments SET paid_today = 1 WHERE paid_today IS NULL OR paid_today NOT IN (0, 1)")

    membership_columns = {column["name"] for column in db.execute("PRAGMA table_info(user_memberships)").fetchall()}
    if "classes_used_offset" not in membership_columns:
        db.execute("ALTER TABLE user_memberships ADD COLUMN classes_used_offset INTEGER NOT NULL DEFAULT 0")
    db.execute("UPDATE user_memberships SET classes_used_offset = 0 WHERE classes_used_offset IS NULL OR classes_used_offset < 0")
    if "expiry_reminder_sent" not in membership_columns:
        db.execute("ALTER TABLE user_memberships ADD COLUMN expiry_reminder_sent INTEGER NOT NULL DEFAULT 0")

    announcement_columns = {column["name"] for column in db.execute("PRAGMA table_info(announcements)").fetchall()}
    if "sort_order" not in announcement_columns:
        db.execute("ALTER TABLE announcements ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
    announcement_rows = db.execute(
        "SELECT id FROM announcements ORDER BY datetime(created_at) ASC, id ASC"
    ).fetchall()
    for index, announcement_row in enumerate(announcement_rows, start=1):
        db.execute(
            "UPDATE announcements SET sort_order = ? WHERE id = ? AND (sort_order IS NULL OR sort_order = 0)",
            (index, announcement_row["id"]),
        )

    db.execute(
        """
        UPDATE enrollments
        SET price_ron = NULL,
            price_kind = NULL,
            price_option_id = NULL
        WHERE price_ron IS NOT NULL
          AND (price_ron < 0 OR price_ron >= 10000)
        """
    )

    class_columns = {column["name"] for column in db.execute("PRAGMA table_info(classes)").fetchall()}
    if "planning_notes" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN planning_notes TEXT")
    if "enrollment_status" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN enrollment_status TEXT NOT NULL DEFAULT 'open'")
    if "class_type" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN class_type TEXT NOT NULL DEFAULT 'Pole tricks & Flows'")
    if "class_level" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN class_level TEXT NOT NULL DEFAULT 'all levels'")
    class_status_placeholders = ",".join("?" for _ in CLASS_ENROLLMENT_STATUSES)
    db.execute(
        f"UPDATE classes SET enrollment_status = 'open' WHERE enrollment_status IS NULL OR enrollment_status NOT IN ({class_status_placeholders})",
        CLASS_ENROLLMENT_STATUSES,
    )
    class_type_placeholders = ",".join("?" for _ in CLASS_TYPE_OPTIONS)
    db.execute(
        f"UPDATE classes SET class_type = ? WHERE class_type IS NULL OR class_type NOT IN ({class_type_placeholders})",
        [CLASS_TYPE_OPTIONS[0], *CLASS_TYPE_OPTIONS],
    )
    class_level_placeholders = ",".join("?" for _ in CLASS_LEVEL_OPTIONS)
    db.execute(
        f"UPDATE classes SET class_level = ? WHERE class_level IS NULL OR class_level NOT IN ({class_level_placeholders})",
        [CLASS_LEVEL_OPTIONS[-1], *CLASS_LEVEL_OPTIONS],
    )

    price_columns = {column["name"] for column in db.execute("PRAGMA table_info(price_options)").fetchall()}
    if "name" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN name TEXT NOT NULL DEFAULT ''")
    if "classes_count" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN classes_count INTEGER NOT NULL DEFAULT 1")
    if "availability_window" not in price_columns:
        db.execute(
            "ALTER TABLE price_options ADD COLUMN availability_window TEXT NOT NULL DEFAULT '5 weeks'"
        )
    if "is_membership" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN is_membership INTEGER NOT NULL DEFAULT 0")
    if "membership_start_date" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN membership_start_date TEXT")
    if "membership_end_date" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN membership_end_date TEXT")
    db.execute("UPDATE price_options SET classes_count = 1 WHERE classes_count IS NULL OR classes_count <= 0")
    db.execute("UPDATE price_options SET name = label WHERE name IS NULL OR trim(name) = ''")
    db.execute("UPDATE price_options SET is_membership = 0 WHERE is_membership IS NULL OR is_membership NOT IN (0, 1)")
    db.execute("UPDATE price_options SET membership_start_date = NULL, membership_end_date = NULL WHERE is_membership = 0")
    placeholders = ",".join("?" for _ in PRICE_AVAILABILITY_OPTIONS)
    db.execute(
        f"UPDATE price_options SET availability_window = ? WHERE availability_window IS NULL OR availability_window NOT IN ({placeholders})",
        [DEFAULT_PRICE_AVAILABILITY, *PRICE_AVAILABILITY_OPTIONS],
    )

    move_columns = {column["name"] for column in db.execute("PRAGMA table_info(pole_moves)").fetchall()}
    if "combo_level" not in move_columns:
        db.execute("ALTER TABLE pole_moves ADD COLUMN combo_level TEXT")
    if "official_image_path" not in move_columns:
        db.execute("ALTER TABLE pole_moves ADD COLUMN official_image_path TEXT")
    combo_level_placeholders = ",".join("?" for _ in COMBO_LEVEL_OPTIONS)
    db.execute(
        f"UPDATE pole_moves SET combo_level = NULL WHERE combo_level IS NOT NULL AND lower(combo_level) NOT IN ({combo_level_placeholders})",
        COMBO_LEVEL_OPTIONS,
    )

    combo_item_columns = {column["name"] for column in db.execute("PRAGMA table_info(combo_move_items)").fetchall()}
    if "sort_order" not in combo_item_columns:
        db.execute("ALTER TABLE combo_move_items ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")

    combo_rows = db.execute(
        "SELECT combo_id, move_id FROM combo_move_items ORDER BY combo_id ASC, rowid ASC"
    ).fetchall()
    position_by_combo = {}
    for combo_row in combo_rows:
        combo_id = combo_row["combo_id"]
        position = position_by_combo.get(combo_id, 0)
        db.execute(
            "UPDATE combo_move_items SET sort_order = ? WHERE combo_id = ? AND move_id = ?",
            (position, combo_id, combo_row["move_id"]),
        )
        position_by_combo[combo_id] = position + 1

    user_columns = {column["name"] for column in db.execute("PRAGMA table_info(users)").fetchall()}
    if "role" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
    if "membership_status" not in user_columns:
        db.execute(
            "ALTER TABLE users ADD COLUMN membership_status TEXT NOT NULL DEFAULT 'not_active'"
        )
    if "studio_start_date" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN studio_start_date TEXT")
    if "preferred_name" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN preferred_name TEXT")
    if "aerial_experience" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN aerial_experience TEXT")
    if "pronouns" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN pronouns TEXT")
    if "favorite_color" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN favorite_color TEXT")
    if "favorite_song" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN favorite_song TEXT")
    if "favorite_pole_move" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN favorite_pole_move TEXT")
    if "spirit_animal" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN spirit_animal TEXT")
    if "emotional_support_song" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN emotional_support_song TEXT")
    if "move_obsessed" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN move_obsessed TEXT")
    if "move_humbles_weekly" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN move_humbles_weekly TEXT")
    if "signature_spin_energy" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN signature_spin_energy TEXT")
    if "pole_alter_ego_name" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN pole_alter_ego_name TEXT")
    if "post_class_ritual" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN post_class_ritual TEXT")
    if "pole_start_reason" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN pole_start_reason TEXT")
    if "younger_self_thoughts" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN younger_self_thoughts TEXT")
    if "share_oracol_with_others" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN share_oracol_with_others INTEGER NOT NULL DEFAULT 0")
    if "has_injuries" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN has_injuries INTEGER NOT NULL DEFAULT 0")
    if "injuries_details" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN injuries_details TEXT")
    if "instructor_attention_notes" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN instructor_attention_notes TEXT")
    db.execute("UPDATE users SET role = 'user' WHERE role IS NULL OR role NOT IN ('user', 'admin')")
    db.execute(
        "UPDATE users SET membership_status = 'not_active' WHERE membership_status IS NULL OR membership_status NOT IN ('active', 'not_active')"
    )
    db.execute(
        "UPDATE users SET share_oracol_with_others = 0 WHERE share_oracol_with_others IS NULL OR share_oracol_with_others NOT IN (0, 1)"
    )
    db.execute("UPDATE users SET has_injuries = 0 WHERE has_injuries IS NULL OR has_injuries NOT IN (0, 1)")
    pronoun_placeholders = ",".join("?" for _ in PRONOUN_OPTIONS)
    db.execute(
        f"UPDATE users SET pronouns = NULL WHERE pronouns IS NOT NULL AND lower(pronouns) NOT IN ({pronoun_placeholders})",
        tuple(PRONOUN_OPTIONS),
    )
    ensure_user_experience_fields(db)
    sync_oracol_user_experience_fields(db)
    preferred_field = db.execute(
        "SELECT sort_order FROM user_experience_fields WHERE section = 'basic' AND field_key = 'preferred_name'"
    ).fetchone()
    pronouns_field = db.execute(
        "SELECT sort_order FROM user_experience_fields WHERE section = 'basic' AND field_key = 'pronouns'"
    ).fetchone()
    if preferred_field and pronouns_field:
        preferred_order = int(preferred_field["sort_order"])
        target_pronouns_order = preferred_order + 1
        if int(pronouns_field["sort_order"]) != target_pronouns_order:
            db.execute(
                """
                UPDATE user_experience_fields
                SET sort_order = sort_order + 1
                WHERE section = 'basic'
                  AND field_key <> 'pronouns'
                  AND sort_order > ?
                """,
                (preferred_order,),
            )
            db.execute(
                "UPDATE user_experience_fields SET sort_order = ? WHERE section = 'basic' AND field_key = 'pronouns'",
                (target_pronouns_order,),
            )

    db.commit()


def seed_data():
    db = get_db()
    studio_count = db.execute("SELECT COUNT(*) FROM studio").fetchone()[0]
    if studio_count == 0:
        db.execute(
            "INSERT INTO studio (id, name, description, owners) VALUES (1, ?, ?, ?)",
            (
                "#pdschedule",
                "Vertical Dance Studio is focused on movement, strength, and creative expression for all levels.",
                "Ana Popescu, Darius Marin",
            ),
        )
    else:
        db.execute("UPDATE studio SET name = ? WHERE id = 1", ("#pdschedule",))

    class_count = db.execute("SELECT COUNT(*) FROM classes").fetchone()[0]
    if class_count == 0:
        now = datetime.now()
        samples = [
            (
                "Beginner Contemporary",
                "Introductory contemporary class focused on posture and body awareness.",
                "Ana",
                (now + timedelta(days=1, hours=18)).replace(minute=0, second=0, microsecond=0).isoformat(),
                12,
            ),
            (
                "Urban Choreo",
                "Intermediate choreography session with weekly combinations.",
                "Darius",
                (now + timedelta(days=2, hours=19)).replace(minute=0, second=0, microsecond=0).isoformat(),
                10,
            ),
            (
                "Stretch & Mobility",
                "Low-impact flexibility and recovery class.",
                "Elena",
                (now + timedelta(days=3, hours=17)).replace(minute=30, second=0, microsecond=0).isoformat(),
                14,
            ),
        ]
        db.executemany(
            "INSERT INTO classes (title, description, instructor, start_time, capacity) VALUES (?, ?, ?, ?, ?)",
            samples,
        )

    price_option_count = db.execute("SELECT COUNT(*) FROM price_options").fetchone()[0]
    if price_option_count == 0:
        db.executemany(
            "INSERT INTO price_options (name, label, amount_ron, classes_count, availability_window, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
            DEFAULT_PRICE_OPTIONS,
        )

    for name, label, amount_ron, classes_count, availability_window in REQUIRED_MEMBERSHIP_OPTIONS:
        exists = db.execute(
            "SELECT id FROM price_options WHERE lower(name) = lower(?) LIMIT 1",
            (name,),
        ).fetchone()
        if exists:
            continue

        next_sort_order = db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM price_options"
        ).fetchone()[0]
        db.execute(
            """
            INSERT INTO price_options
                (name, label, amount_ron, classes_count, availability_window, sort_order, is_membership)
            VALUES (?, ?, ?, ?, ?, ?, 1)
            """,
            (name, label, amount_ron, classes_count, availability_window, next_sort_order),
        )

    db.execute(
        "DELETE FROM price_options WHERE lower(name) = lower(?)",
        ("Firemsn Pass",),
    )

    admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "").strip()
    admin_full_name = os.getenv("ADMIN_FULL_NAME", "Studio Admin").strip() or "Studio Admin"
    if admin_email and admin_password:
        password_hash = generate_password_hash(admin_password)
        existing_by_email = db.execute(
            "SELECT id FROM users WHERE lower(email) = lower(?)",
            (admin_email,),
        ).fetchone()
        if existing_by_email:
            db.execute(
                "UPDATE users SET full_name = ?, password_hash = ?, role = 'admin' WHERE id = ?",
                (admin_full_name, password_hash, existing_by_email["id"]),
            )
        else:
            db.execute(
                "INSERT INTO users (full_name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'admin', ?)",
                (admin_full_name, admin_email, password_hash, datetime.utcnow().isoformat()),
            )

    db.commit()


def admin_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if session.get("role") != "admin":
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapper


def user_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if not session.get("user_id") or session.get("role") != "user":
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapper


def parse_class_time(start_time):
    return datetime.fromisoformat(start_time)


def get_current_time():
    timezone_name = (os.getenv("APP_TIMEZONE") or "Europe/Bucharest").strip() or "Europe/Bucharest"
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo(timezone_name)).replace(tzinfo=None)
        except Exception:
            pass
    return datetime.now()


def get_week_start_for_date(day_value):
    return day_value - timedelta(days=day_value.weekday())


def get_requested_week_start(value):
    candidate = (value or "").strip()
    if not candidate:
        return get_week_start_for_date(get_current_time().date())
    try:
        parsed = datetime.fromisoformat(candidate).date()
    except ValueError:
        return get_week_start_for_date(get_current_time().date())
    return get_week_start_for_date(parsed)


def schedule_redirect_response():
    week_start_raw = request.form.get("week_start") or request.args.get("week_start")
    if (week_start_raw or "").strip():
        week_start = get_requested_week_start(week_start_raw)
        return redirect(url_for("schedule", week_start=week_start.isoformat()))
    return redirect(url_for("schedule"))


def ensure_bootstrap_once():
    global _BOOTSTRAP_DONE
    if _BOOTSTRAP_DONE:
        return

    with _BOOTSTRAP_LOCK:
        if _BOOTSTRAP_DONE:
            return
        normalize_windows_zip_paths()
        init_db()
        seed_data()
        _BOOTSTRAP_DONE = True


def _write_rate_limit_identity():
    if session.get("user_id"):
        return f"user:{session.get('user_id')}"
    email_value = (session.get("user_email") or "").strip().lower()
    if email_value:
        return f"email:{email_value}"
    remote_addr = (request.remote_addr or "unknown").strip()
    user_agent = (request.headers.get("User-Agent") or "").strip()[:80]
    return f"ip:{remote_addr}|ua:{user_agent}"


def is_write_rate_limited(action_key):
    window_seconds_raw = os.getenv("WRITE_RATE_WINDOW_SECONDS", "10").strip()
    max_attempts_raw = os.getenv("WRITE_RATE_MAX_ATTEMPTS", "5").strip()
    try:
        window_seconds = max(1, int(window_seconds_raw))
    except ValueError:
        window_seconds = 10
    try:
        max_attempts = max(1, int(max_attempts_raw))
    except ValueError:
        max_attempts = 5

    now_ts = time.time()
    identity = _write_rate_limit_identity()
    bucket_key = f"{identity}:{action_key}"

    with _WRITE_RATE_LOCK:
        bucket = _WRITE_RATE_BUCKETS.get(bucket_key, [])
        bucket = [entry for entry in bucket if (now_ts - entry) <= window_seconds]
        if len(bucket) >= max_attempts:
            _WRITE_RATE_BUCKETS[bucket_key] = bucket
            return True
        bucket.append(now_ts)
        _WRITE_RATE_BUCKETS[bucket_key] = bucket
    return False


def generate_manual_participant_email(class_id, participant_name):
    normalized = re.sub(r"[^a-z0-9]+", "", participant_name.lower())
    slug = normalized[:24] if normalized else "participant"
    stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S%f")
    return f"manual+{class_id}.{slug}.{stamp}@local"


def is_class_in_past(class_item):
    return parse_class_time(class_item["start_time"]) < get_current_time()


def get_schedule_rows():
    db = get_db()
    rows = db.execute(
        """
        SELECT c.*,
               SUM(CASE WHEN e.status = 'enrolled' THEN 1 ELSE 0 END) AS enrolled_count,
               SUM(CASE WHEN e.status = 'waiting' THEN 1 ELSE 0 END) AS waiting_count
        FROM classes c
        LEFT JOIN enrollments e ON e.class_id = c.id
        GROUP BY c.id
        ORDER BY c.start_time ASC
        """
    ).fetchall()

    schedule = []
    now_value = get_current_time()
    for row in rows:
        enrolled = row["enrolled_count"] or 0
        waiting = row["waiting_count"] or 0
        spots_left = max(row["capacity"] - enrolled, 0)
        schedule.append(
            {
                **dict(row),
                "enrolled_count": enrolled,
                "waiting_count": waiting,
                "spots_left": spots_left,
                "is_full": spots_left == 0,
                "formatted_time": parse_class_time(row["start_time"]).strftime("%d.%m.%Y %H:%M"),
                "is_past": parse_class_time(row["start_time"]) < now_value,
                "is_open": row["enrollment_status"] == "open",
            }
        )
    return schedule


def get_announcements(db, limit=None):
    query = """
        SELECT id, title, body, sort_order, created_at
        FROM announcements
        ORDER BY sort_order DESC, datetime(created_at) DESC, id DESC
    """
    params = []
    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)

    rows = db.execute(query, params).fetchall()
    announcements = []
    for row in rows:
        item = dict(row)
        created_at_value = item.get("created_at")
        if created_at_value:
            try:
                item["created_label"] = datetime.fromisoformat(created_at_value).strftime("%d %b %Y · %H:%M")
            except ValueError:
                item["created_label"] = created_at_value
        else:
            item["created_label"] = ""
        announcements.append(item)
    return announcements


def get_valid_class_enrollment_status(value):
    candidate = (value or "").strip().lower()
    if candidate in CLASS_ENROLLMENT_STATUSES:
        return candidate
    return "open"


def get_valid_class_type(value):
    candidate = (value or "").strip()
    if candidate in CLASS_TYPE_OPTIONS:
        return candidate
    return CLASS_TYPE_OPTIONS[0]


def get_valid_class_level(value):
    candidate = (value or "").strip().lower()
    if candidate in CLASS_LEVEL_OPTIONS:
        return candidate
    return CLASS_LEVEL_OPTIONS[-1]


def _smtp_send(message):
    """Send an EmailMessage using configured SMTP settings. Returns silently on failure."""
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port_raw = os.getenv("SMTP_PORT", "587").strip()
    smtp_user = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user).strip()
    if not smtp_host or not smtp_from:
        return
    try:
        smtp_port = int(smtp_port_raw)
    except ValueError:
        smtp_port = 587
    message["From"] = smtp_from
    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"}
    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            if use_tls:
                server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(message)
    except Exception:
        pass


def send_last_class_used_email(user_name, user_email, membership_name):
    """Email the user when they've just used their last membership class."""
    message = EmailMessage()
    message["Subject"] = "Oops — you just used your last class! 🙄"
    message["To"] = user_email
    message.set_content(
        f"Hey {user_name}!\n\n"
        f"You've just used the last class of your \"{membership_name}\" membership.\n"
        "Your membership has now been marked as complete — hope it was worth every spin! 🌀\n\n"
        "When you're ready to come back (and we know you will be), "
        "you can grab a new membership from the studio. 💪\n\n"
        "Keep up the great work — see you soon!"
    )
    _smtp_send(message)


def send_expiry_reminder_email(user_name, user_email, membership_name, end_date, remaining_classes):
    """Email the user when their membership has 7 days or less left."""
    message = EmailMessage()
    message["Subject"] = f"Your membership expires in a week ⏰"
    message["To"] = user_email
    classes_note = (
        f"You still have {remaining_classes} class{'es' if remaining_classes != 1 else ''} left to use — make them count!"
        if remaining_classes > 0
        else "Make sure you've used everything you wanted!"
    )
    message.set_content(
        f"Hey {user_name}!\n\n"
        f"Just a heads-up: your \"{membership_name}\" membership is set to expire on {end_date}. "
        f"That's less than a week away! ⏳\n\n"
        f"{classes_note}\n\n"
        "See you at the studio!"
    )
    _smtp_send(message)


def send_drop_notification_email(dropper_name, dropper_email, class_item, hours_until_class, waiting_list):
    admin_email = os.getenv("ADMIN_EMAIL", "").strip()
    if not admin_email:
        return

    class_time_str = parse_class_time(class_item["start_time"]).strftime("%A, %d %b %Y at %H:%M")
    hours_str = f"{hours_until_class:.1f}".rstrip("0").rstrip(".")

    if waiting_list:
        waiting_lines = "\n".join(
            f"  {i + 1}. {row['participant_name']} ({row['participant_email']})"
            for i, row in enumerate(waiting_list)
        )
        waiting_section = f"Next on the waiting list:\n{waiting_lines}"
    else:
        waiting_section = "No one is currently on the waiting list."

    body = (
        f"{dropper_name} ({dropper_email}) has dropped out of:\n\n"
        f"  Class: {class_item['title']}\n"
        f"  Instructor: {class_item['instructor']}\n"
        f"  When: {class_time_str}\n"
        f"  Time until class: {hours_str} hour(s)\n\n"
        f"{waiting_section}"
    )

    message = EmailMessage()
    message["Subject"] = f"Drop-out: {dropper_name} left \"{class_item['title']}\" ({hours_str}h before)"
    message["To"] = admin_email
    message.set_content(body)
    _smtp_send(message)


def send_class_open_notification_email(recipient_name, recipient_email, class_item):
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port_raw = os.getenv("SMTP_PORT", "587").strip()
    smtp_user = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user).strip()

    if not smtp_host or not smtp_from:
        return False, "SMTP not configured"

    try:
        smtp_port = int(smtp_port_raw)
    except ValueError:
        smtp_port = 587

    message = EmailMessage()
    message["Subject"] = f"Class opened: {class_item['title']}"
    message["From"] = smtp_from
    message["To"] = recipient_email
    message.set_content(
        (
            f"Hi {recipient_name},\n\n"
            f"Good news — the class '{class_item['title']}' is now open for enrollments.\n"
            f"Instructor: {class_item['instructor']}\n"
            f"When: {parse_class_time(class_item['start_time']).strftime('%Y-%m-%d %H:%M')}\n\n"
            "Please check the schedule page to join.\n\n"
            "See you at the studio!"
        )
    )

    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"}
    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            if use_tls:
                server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(message)
    except Exception:
        return False, "SMTP send failed"

    return True, "sent"


def get_password_reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"])


def generate_password_reset_token(email):
    return get_password_reset_serializer().dumps((email or "").strip().lower(), salt="user-password-reset")


def verify_password_reset_token(token, max_age_seconds=3600):
    try:
        email = get_password_reset_serializer().loads(
            token,
            salt="user-password-reset",
            max_age=max_age_seconds,
        )
    except SignatureExpired:
        return None, "expired"
    except BadSignature:
        return None, "invalid"

    normalized_email = (email or "").strip().lower()
    if not normalized_email:
        return None, "invalid"
    return normalized_email, None


def send_password_reset_email(recipient_email, reset_url):
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port_raw = os.getenv("SMTP_PORT", "587").strip()
    smtp_user = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user).strip()

    if not smtp_host or not smtp_from:
        return False, "SMTP not configured"

    try:
        smtp_port = int(smtp_port_raw)
    except ValueError:
        smtp_port = 587

    message = EmailMessage()
    message["Subject"] = "Reset your #pdschedule password"
    message["From"] = smtp_from
    message["To"] = recipient_email
    message.set_content(
        (
            "Hi,\n\n"
            "We received a request to reset your #pdschedule password.\n"
            f"Use this link to set a new password: {reset_url}\n\n"
            "This link expires in 1 hour.\n"
            "If you didn't request this, you can safely ignore this email."
        )
    )

    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"}
    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
            if use_tls:
                server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(message)
    except Exception:
        return False, "SMTP send failed"

    return True, "sent"


def get_price_options():
    db = get_db()
    return db.execute(
        """
        SELECT
            id,
            name,
            label,
            amount_ron,
            classes_count,
            availability_window,
            is_membership,
            membership_start_date,
            membership_end_date,
            sort_order,
            ROUND(CAST(amount_ron AS REAL) / classes_count, 2) AS price_per_class_ron
        FROM price_options
        ORDER BY sort_order ASC, id ASC
        """
    ).fetchall()


def get_valid_price_availability(value):
    candidate = (value or "").strip()
    if candidate in PRICE_AVAILABILITY_OPTIONS:
        return candidate
    return None


def compute_membership_end_date(start_date_value, availability_window):
    match = re.fullmatch(r"(\d+)\s*(day|days|week|weeks)", (availability_window or "").strip().lower())
    if not match:
        return None

    amount = int(match.group(1))
    unit = match.group(2)
    days_to_add = amount if unit.startswith("day") else amount * 7
    return start_date_value + timedelta(days=days_to_add)


def compute_membership_classes_left(db, user_email, membership_row):
    total_classes = membership_row["classes_count"] or 0
    if total_classes <= 0:
        return 0, 0

    classes_used_offset = 0
    if "classes_used_offset" in membership_row.keys():
        classes_used_offset = membership_row["classes_used_offset"] or 0
    elif "id" in membership_row.keys() and membership_row["id"]:
        offset_row = db.execute(
            "SELECT classes_used_offset FROM user_memberships WHERE id = ?",
            (membership_row["id"],),
        ).fetchone()
        if offset_row:
            classes_used_offset = offset_row["classes_used_offset"] or 0
    if classes_used_offset < 0:
        classes_used_offset = 0
    if classes_used_offset > total_classes:
        classes_used_offset = total_classes

    date_filters = []
    params = [user_email, membership_row["price_option_id"]]
    if membership_row["start_date"]:
        date_filters.append("datetime(c.start_time) >= datetime(?)")
        params.append(membership_row["start_date"])
    if membership_row["end_date"]:
        date_filters.append("datetime(c.start_time) <= datetime(?)")
        params.append(membership_row["end_date"] + "T23:59:59")

    extra_filter_sql = ""
    if date_filters:
        extra_filter_sql = " AND " + " AND ".join(date_filters)

    used_classes = db.execute(
        f"""
        SELECT COUNT(*)
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
                WHERE e.participant_email = ? COLLATE NOCASE
          AND e.price_option_id = ?
          AND e.status = 'enrolled'
          {extra_filter_sql}
        """,
        params,
    ).fetchone()[0]

    penalty_filters = []
    penalty_params = [user_email, membership_row["price_option_id"]]
    if membership_row["start_date"]:
        penalty_filters.append("datetime(ldc.class_start_time) >= datetime(?)")
        penalty_params.append(membership_row["start_date"])
    if membership_row["end_date"]:
        penalty_filters.append("datetime(ldc.class_start_time) <= datetime(?)")
        penalty_params.append(membership_row["end_date"] + "T23:59:59")

    penalty_filter_sql = ""
    if penalty_filters:
        penalty_filter_sql = " AND " + " AND ".join(penalty_filters)

    late_drop_charges = db.execute(
        f"""
        SELECT COUNT(*)
        FROM late_drop_membership_charges ldc
                WHERE ldc.participant_email = ? COLLATE NOCASE
          AND ldc.price_option_id = ?
          {penalty_filter_sql}
        """,
        penalty_params,
    ).fetchone()[0]

    used_classes += late_drop_charges
    used_classes += classes_used_offset

    remaining_classes = total_classes - used_classes
    if remaining_classes < 0:
        remaining_classes = 0
    return remaining_classes, total_classes


def sync_user_membership_status(db, user_id):
    active_membership = db.execute(
        "SELECT 1 FROM user_memberships WHERE user_id = ? AND status = 'active' LIMIT 1",
        (user_id,),
    ).fetchone()
    db.execute(
        "UPDATE users SET membership_status = ? WHERE id = ?",
        ("active" if active_membership else "not_active", user_id),
    )


def expire_membership_if_exhausted(db, user_id, user_email):
    """Mark an active membership as 'past' when all classes have been used up."""
    active_membership = db.execute(
        """
        SELECT id, price_option_id, membership_name, availability_window,
               classes_count, classes_used_offset, start_date, end_date
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
        ORDER BY id DESC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    if not active_membership:
        return
    remaining, _ = compute_membership_classes_left(db, user_email, active_membership)
    if remaining == 0:
        db.execute(
            "UPDATE user_memberships SET status = 'past' WHERE id = ?",
            (active_membership["id"],),
        )
        sync_user_membership_status(db, user_id)


def get_pole_categories():
    return [{"key": key, "label": label} for key, label in POLE_MOVE_CATEGORIES]


ALLOWED_POLE_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def resolve_upload_root():
    configured = os.getenv("STUDIO_UPLOADS_PATH", "").strip()
    if configured:
        os.makedirs(configured, exist_ok=True)
        return configured
    configured_db = os.getenv("STUDIO_DB_PATH", "").strip()
    if configured_db:
        parent = os.path.dirname(configured_db)
        if parent:
            target = os.path.join(parent, "pole_move_uploads")
            os.makedirs(target, exist_ok=True)
            return target
    if os.getenv("WEBSITE_SITE_NAME"):
        target = "/home/data/pole_move_uploads"
    else:
        target = os.path.join(BASE_DIR, "uploads", "pole_move_uploads")
    os.makedirs(target, exist_ok=True)
    return target


UPLOAD_ROOT = resolve_upload_root()
MOVE_UPLOAD_DIR = os.path.join(UPLOAD_ROOT, "moves")
PROPOSAL_UPLOAD_DIR = os.path.join(UPLOAD_ROOT, "proposals")
os.makedirs(MOVE_UPLOAD_DIR, exist_ok=True)
os.makedirs(PROPOSAL_UPLOAD_DIR, exist_ok=True)


def is_allowed_pole_image(filename):
    if not filename:
        return False
    ext = os.path.splitext(filename)[1].lower()
    return ext in ALLOWED_POLE_IMAGE_EXTS


def save_pole_image(file_storage, move_id, proposal=False):
    if not file_storage or not file_storage.filename:
        raise ValueError("missing_file")
    if not is_allowed_pole_image(file_storage.filename):
        raise ValueError("invalid_extension")
    base_name = secure_filename(file_storage.filename) or "image"
    ext = os.path.splitext(base_name)[1].lower()
    prefix = "proposal" if proposal else "move"
    filename = f"{prefix}_{move_id}_{uuid.uuid4().hex}{ext}"
    target_dir = PROPOSAL_UPLOAD_DIR if proposal else MOVE_UPLOAD_DIR
    rel_dir = "proposals" if proposal else "moves"
    file_storage.save(os.path.join(target_dir, filename))
    return f"{rel_dir}/{filename}"


def build_move_image_url(relative_path):
    if not relative_path:
        return None
    normalized = relative_path.replace("\\", "/").strip("/")
    return url_for("pole_move_media", path=normalized)


@app.get("/media/pole-moves/<path:path>")
def pole_move_media(path):
    safe = (path or "").replace("\\", "/").strip("/")
    if not safe:
        abort(404)
    normalized = os.path.normpath(safe)
    if normalized.startswith("..") or os.path.isabs(normalized):
        abort(404)
    parent = os.path.dirname(normalized)
    name = os.path.basename(normalized)
    base_dir = os.path.join(UPLOAD_ROOT, parent) if parent else UPLOAD_ROOT
    if not os.path.isfile(os.path.join(base_dir, name)):
        abort(404)
    return send_from_directory(base_dir, name)


def get_pole_move_official_images():
    db = get_db()
    rows = db.execute(
        "SELECT id, official_image_path FROM pole_moves WHERE official_image_path IS NOT NULL"
    ).fetchall()
    return {row["id"]: build_move_image_url(row["official_image_path"]) for row in rows}


def get_pole_move_proposals(status=None):
    db = get_db()
    sql = """
        SELECT p.id, p.pole_move_id, p.user_id, p.proposer_name, p.proposer_email,
               p.image_path, p.note, p.status, p.created_at,
               m.name AS move_name, m.category AS move_category,
               m.official_image_path AS current_image_path
        FROM pole_move_photo_proposals p
        JOIN pole_moves m ON m.id = p.pole_move_id
    """
    params = []
    if status:
        sql += " WHERE p.status = ?"
        params.append(status)
    sql += " ORDER BY datetime(p.created_at) DESC, p.id DESC"
    rows = db.execute(sql, params).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["image_url"] = build_move_image_url(item["image_path"])
        item["current_image_url"] = build_move_image_url(item.get("current_image_path"))
        items.append(item)
    return items


@app.get("/polibrary")
def polibrary():
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next="/polibrary"))
    moves_by_category = get_pole_moves_by_category()
    images_by_move_id = get_pole_move_official_images()
    pending_by_move_id = {}
    if session.get("user_id"):
        db = get_db()
        rows = db.execute(
            "SELECT pole_move_id FROM pole_move_photo_proposals WHERE user_id = ? AND status = 'pending'",
            (session.get("user_id"),),
        ).fetchall()
        for row in rows:
            pending_by_move_id[row["pole_move_id"]] = True
    return render_template(
        "polibrary.html",
        pole_categories=get_pole_categories(),
        pole_moves_by_category=moves_by_category,
        images_by_move_id=images_by_move_id,
        pending_by_move_id=pending_by_move_id,
    )


@app.post("/polibrary/<int:move_id>/propose")
def polibrary_propose_photo(move_id):
    if not session.get("user_id"):
        return redirect(url_for("login", next="/polibrary"))
    db = get_db()
    move = db.execute("SELECT id, name FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        flash("Move not found.", "error")
        return redirect(url_for("polibrary"))
    file_storage = request.files.get("photo")
    note = (request.form.get("note") or "").strip()[:400] or None
    try:
        rel_path = save_pole_image(file_storage, move_id, proposal=True)
    except ValueError as exc:
        if str(exc) == "missing_file":
            flash("Choose a photo before submitting.", "error")
        else:
            flash("Please upload a JPG, PNG, GIF, or WEBP image.", "error")
        return redirect(url_for("polibrary"))
    db.execute(
        """
        INSERT INTO pole_move_photo_proposals
            (pole_move_id, user_id, proposer_name, proposer_email, image_path, note, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            move_id,
            session.get("user_id"),
            (session.get("user_name") or "").strip() or None,
            (session.get("user_email") or "").strip().lower() or None,
            rel_path,
            note,
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    flash(f"Photo proposed for {move['name']}. The studio team will review it.", "success")
    return redirect(url_for("polibrary"))


@app.post("/admin/polibrary/proposals/<int:proposal_id>/approve")
@admin_required
def admin_approve_pole_photo(proposal_id):
    db = get_db()
    proposal = db.execute(
        "SELECT id, pole_move_id, image_path, status FROM pole_move_photo_proposals WHERE id = ?",
        (proposal_id,),
    ).fetchone()
    if not proposal:
        flash("Proposal not found.", "error")
        return redirect(url_for("admin_pole_dictionary"))
    if proposal["status"] != "pending":
        flash("That proposal has already been decided.", "info")
        return redirect(url_for("admin_pole_dictionary"))
    now_iso = datetime.utcnow().isoformat()
    db.execute(
        "UPDATE pole_moves SET official_image_path = ? WHERE id = ?",
        (proposal["image_path"], proposal["pole_move_id"]),
    )
    db.execute(
        """
        UPDATE pole_move_photo_proposals
        SET status = 'approved', reviewed_at = ?, reviewed_by_user_id = ?
        WHERE id = ?
        """,
        (now_iso, session.get("admin_user_id") or session.get("user_id"), proposal_id),
    )
    db.execute(
        """
        UPDATE pole_move_photo_proposals
        SET status = 'rejected', reviewed_at = ?, reviewed_by_user_id = ?
        WHERE pole_move_id = ? AND id != ? AND status = 'pending'
        """,
        (now_iso, session.get("admin_user_id") or session.get("user_id"), proposal["pole_move_id"], proposal_id),
    )
    db.commit()
    flash("Photo approved and published.", "success")
    return redirect(request.form.get("return_to") or request.referrer or url_for("admin_polibrary_review"))


@app.post("/admin/polibrary/proposals/<int:proposal_id>/reject")
@admin_required
def admin_reject_pole_photo(proposal_id):
    db = get_db()
    updated = db.execute(
        """
        UPDATE pole_move_photo_proposals
        SET status = 'rejected', reviewed_at = ?, reviewed_by_user_id = ?
        WHERE id = ? AND status = 'pending'
        """,
        (datetime.utcnow().isoformat(), session.get("admin_user_id") or session.get("user_id"), proposal_id),
    ).rowcount
    db.commit()
    if updated:
        flash("Proposal rejected.", "info")
    else:
        flash("Proposal not found or already decided.", "error")
    return redirect(request.form.get("return_to") or request.referrer or url_for("admin_polibrary_review"))


@app.post("/polibrary/propose-move")
def polibrary_propose_move():
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next="/polibrary"))
    move_name = (request.form.get("move_name") or "").strip()[:200]
    category = (request.form.get("category") or "").strip()
    note = (request.form.get("note") or "").strip()[:400] or None
    valid_categories = {key for key, _ in POLE_MOVE_CATEGORIES}
    if not move_name:
        flash("Please enter a move name.", "error")
        return redirect(url_for("polibrary"))
    if category not in valid_categories:
        flash("Please choose a valid difficulty.", "error")
        return redirect(url_for("polibrary"))
    file_storage = request.files.get("photo")
    image_path = None
    if file_storage and file_storage.filename:
        try:
            image_path = save_pole_image(file_storage, 0, proposal=True)
        except ValueError:
            flash("Please upload a JPG, PNG, GIF, or WEBP image.", "error")
            return redirect(url_for("polibrary"))
    db = get_db()
    db.execute(
        """
        INSERT INTO pole_move_new_proposals
            (user_id, proposer_name, proposer_email, move_name, category, image_path, note, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            session.get("user_id"),
            (session.get("user_name") or "").strip() or None,
            (session.get("user_email") or "").strip().lower() or None,
            move_name,
            category,
            image_path,
            note,
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    flash(f"Thanks! \u201c{move_name}\u201d has been submitted for review.", "success")
    return redirect(url_for("polibrary"))


@app.post("/admin/polibrary/new-move-proposals/<int:proposal_id>/approve")
@admin_required
def admin_approve_new_move_proposal(proposal_id):
    db = get_db()
    proposal = db.execute(
        "SELECT id, move_name, category, image_path, status FROM pole_move_new_proposals WHERE id = ?",
        (proposal_id,),
    ).fetchone()
    if not proposal or proposal["status"] != "pending":
        flash("Proposal not found or already decided.", "error")
        return redirect(url_for("admin_polibrary_review"))
    # Insert into pole_moves
    max_sort = db.execute(
        "SELECT COALESCE(MAX(sort_order), 0) FROM pole_moves WHERE category = ?",
        (proposal["category"],),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO pole_moves (name, category, sort_order, official_image_path) VALUES (?, ?, ?, ?)",
        (proposal["move_name"], proposal["category"], max_sort + 1, proposal["image_path"]),
    )
    now_iso = datetime.utcnow().isoformat()
    db.execute(
        """
        UPDATE pole_move_new_proposals
        SET status = 'approved', reviewed_at = ?, reviewed_by_user_id = ?
        WHERE id = ?
        """,
        (now_iso, session.get("admin_user_id") or session.get("user_id"), proposal_id),
    )
    db.commit()
    flash(f"\u201c{proposal['move_name']}\u201d added to the Polibrary.", "success")
    return redirect(request.form.get("return_to") or url_for("admin_polibrary_review"))


@app.post("/admin/polibrary/new-move-proposals/<int:proposal_id>/reject")
@admin_required
def admin_reject_new_move_proposal(proposal_id):
    db = get_db()
    updated = db.execute(
        """
        UPDATE pole_move_new_proposals
        SET status = 'rejected', reviewed_at = ?, reviewed_by_user_id = ?
        WHERE id = ? AND status = 'pending'
        """,
        (datetime.utcnow().isoformat(), session.get("admin_user_id") or session.get("user_id"), proposal_id),
    ).rowcount
    db.commit()
    if updated:
        flash("Move proposal rejected.", "info")
    else:
        flash("Proposal not found or already decided.", "error")
    return redirect(request.form.get("return_to") or url_for("admin_polibrary_review"))


@app.get("/admin/polibrary")
@admin_required
def admin_polibrary_review():
    db = get_db()
    pending = get_pole_move_proposals(status="pending")
    approved = get_pole_move_proposals(status="approved")
    rejected = get_pole_move_proposals(status="rejected")
    new_move_pending = db.execute(
        """
        SELECT id, move_name, category, image_path, note, proposer_name, proposer_email, created_at
        FROM pole_move_new_proposals
        WHERE status = 'pending'
        ORDER BY datetime(created_at) ASC, id ASC
        """
    ).fetchall()
    new_move_pending_list = []
    for row in new_move_pending:
        item = dict(row)
        item["image_url"] = build_move_image_url(item["image_path"]) if item["image_path"] else None
        new_move_pending_list.append(item)
    return render_template(
        "admin_polibrary_review.html",
        active_admin_tab="polibrary",
        pending_proposals=pending,
        approved_proposals=approved[:30],
        rejected_proposals=rejected[:30],
        new_move_pending=new_move_pending_list,
        pole_categories=get_pole_categories(),
    )


@app.get("/admin/vibe-check")
@admin_required
def admin_vibe_check():
    db = get_db()
    rows = db.execute(
        """
        SELECT r.id, r.user_id, r.question_index, r.answer, r.created_at,
               u.full_name, u.email
        FROM intermediary_survey_responses r
        LEFT JOIN users u ON u.id = r.user_id
        ORDER BY datetime(r.created_at) DESC, r.id DESC
        """
    ).fetchall()
    responses_by_question = {index: [] for index, _ in enumerate(INTERMEDIARY_SURVEY_QUESTIONS)}
    responses_by_member = {}   # keyed by user_id (or "anon_<id>")
    responders = set()
    for row in rows:
        if row["question_index"] not in responses_by_question:
            continue
        try:
            created_label = datetime.fromisoformat(row["created_at"]).strftime("%d %b %Y · %H:%M")
        except ValueError:
            created_label = (row["created_at"] or "")[:16].replace("T", " ")
        entry = {
            "answer": row["answer"],
            "name": (row["full_name"] or row["email"] or "Member").strip(),
            "email": row["email"],
            "created_label": created_label,
            "question_index": row["question_index"],
        }
        responses_by_question[row["question_index"]].append(entry)
        responders.add(row["user_id"])
        member_key = row["user_id"] if row["user_id"] is not None else f"anon_{row['id']}"
        if member_key not in responses_by_member:
            responses_by_member[member_key] = {
                "name": entry["name"],
                "email": row["email"],
                "answers": [],
            }
        responses_by_member[member_key]["answers"].append(entry)
    questions_view = []
    for index, question in enumerate(INTERMEDIARY_SURVEY_QUESTIONS):
        questions_view.append(
            {
                "index": index,
                "title": question["title"],
                "subtitle": question["subtitle"],
                "responses": responses_by_question.get(index, []),
            }
        )
    # Sort members so those with most answers appear first
    members_view = sorted(
        responses_by_member.values(),
        key=lambda m: len(m["answers"]),
        reverse=True,
    )
    return render_template(
        "admin_vibe_check.html",
        active_admin_tab="vibe_check",
        questions=questions_view,
        members_view=members_view,
        total_responses=len(rows),
        total_responders=len(responders),
    )


def get_valid_pole_category(category_key):
    valid = {key for key, _label in POLE_MOVE_CATEGORIES}
    if category_key in valid:
        return category_key
    return POLE_MOVE_CATEGORIES[0][0]


def get_pole_moves_by_category():
    db = get_db()
    rows = db.execute(
        "SELECT id, name, category, combo_level, sort_order FROM pole_moves ORDER BY category ASC, sort_order ASC, id ASC"
    ).fetchall()

    combo_ids = [row["id"] for row in rows if row["category"] == "combos"]
    combo_details_by_id = {}
    if combo_ids:
        placeholders = ",".join("?" for _ in combo_ids)
        combo_rows = db.execute(
            f"""
            SELECT cm.combo_id, m.name
            FROM combo_move_items cm
            JOIN pole_moves m ON m.id = cm.move_id
            WHERE cm.combo_id IN ({placeholders})
            ORDER BY cm.combo_id ASC, cm.sort_order ASC, cm.move_id ASC
            """,
            combo_ids,
        ).fetchall()
        for combo_row in combo_rows:
            combo_details_by_id.setdefault(combo_row["combo_id"], []).append(combo_row["name"])

    grouped = {key: [] for key, _label in POLE_MOVE_CATEGORIES}
    for row in rows:
        move_item = dict(row)
        if move_item["category"] == "combos":
            move_item["combo_details"] = ", ".join(combo_details_by_id.get(move_item["id"], []))
        grouped.setdefault(move_item["category"], []).append(move_item)
    return grouped


def get_combo_source_moves_by_category():
    db = get_db()
    placeholders = ",".join("?" for _ in COMBO_SOURCE_CATEGORIES)
    rows = db.execute(
        f"SELECT id, name, category FROM pole_moves WHERE category IN ({placeholders}) ORDER BY category ASC, sort_order ASC, id ASC",
        COMBO_SOURCE_CATEGORIES,
    ).fetchall()
    grouped = {key: [] for key in COMBO_SOURCE_CATEGORIES}
    for row in rows:
        grouped.setdefault(row["category"], []).append(row)
    return grouped


def get_combo_details():
    db = get_db()
    combo_rows = db.execute(
        """
        SELECT
            c.id,
            c.name,
            c.category,
            c.combo_level,
            c.sort_order
        FROM pole_moves c
        WHERE c.category = 'combos'
        ORDER BY c.sort_order ASC, c.id ASC
        """
    ).fetchall()

    combo_ids = [row["id"] for row in combo_rows]
    moves_by_combo = {combo_id: [] for combo_id in combo_ids}
    if combo_ids:
        placeholders = ",".join("?" for _ in combo_ids)
        item_rows = db.execute(
            f"""
            SELECT cm.combo_id, cm.move_id, m.name
            FROM combo_move_items cm
            JOIN pole_moves m ON m.id = cm.move_id
            WHERE cm.combo_id IN ({placeholders})
            ORDER BY cm.combo_id ASC, cm.sort_order ASC, cm.move_id ASC
            """,
            combo_ids,
        ).fetchall()
        for item_row in item_rows:
            moves_by_combo.setdefault(item_row["combo_id"], []).append(item_row)

    combos = []
    for row in combo_rows:
        item = dict(row)
        combo_moves = moves_by_combo.get(item["id"], [])
        item["component_move_ids"] = [move_row["move_id"] for move_row in combo_moves]
        item["move_names"] = ", ".join(move_row["name"] for move_row in combo_moves) if combo_moves else "-"
        combos.append(item)
    return combos


def get_transition_source_moves_by_category():
    db = get_db()
    placeholders = ",".join("?" for _ in TRANSITION_SOURCE_CATEGORIES)
    rows = db.execute(
        f"SELECT id, name, category FROM pole_moves WHERE category IN ({placeholders}) ORDER BY category ASC, sort_order ASC, id ASC",
        TRANSITION_SOURCE_CATEGORIES,
    ).fetchall()
    grouped = {key: [] for key in TRANSITION_SOURCE_CATEGORIES}
    for row in rows:
        grouped.setdefault(row["category"], []).append(row)
    return grouped


def get_transition_details():
    db = get_db()
    transition_rows = db.execute(
        "SELECT id, name, category, sort_order FROM pole_moves WHERE category = 'transitions' ORDER BY sort_order ASC, id ASC"
    ).fetchall()

    transition_ids = [row["id"] for row in transition_rows]
    moves_by_transition = {t_id: [] for t_id in transition_ids}
    if transition_ids:
        placeholders = ",".join("?" for _ in transition_ids)
        item_rows = db.execute(
            f"""
            SELECT cm.combo_id, cm.move_id, m.name
            FROM combo_move_items cm
            JOIN pole_moves m ON m.id = cm.move_id
            WHERE cm.combo_id IN ({placeholders})
            ORDER BY cm.combo_id ASC, cm.sort_order ASC
            """,
            transition_ids,
        ).fetchall()
        for item_row in item_rows:
            moves_by_transition.setdefault(item_row["combo_id"], []).append(item_row)

    transitions = []
    for row in transition_rows:
        item = dict(row)
        t_moves = moves_by_transition.get(item["id"], [])
        item["component_move_ids"] = [m["move_id"] for m in t_moves]
        item["move_names"] = " → ".join(m["name"] for m in t_moves) if t_moves else "-"
        transitions.append(item)
    return transitions


def parse_combo_move_ids_ordered(form_data):
    raw_ordered = (form_data.get("move_ids_ordered", "") or "").strip()
    source_values = []
    if raw_ordered:
        source_values = [value.strip() for value in raw_ordered.split(",") if value.strip()]
    else:
        source_values = form_data.getlist("move_ids")

    ordered_ids = []
    for raw in source_values:
        try:
            move_id = int(raw)
        except ValueError:
            raise ValueError("invalid_combo_moves")
        if move_id not in ordered_ids:
            ordered_ids.append(move_id)
    return ordered_ids


def get_enrollments_with_moves(class_id):
    db = get_db()
    enrollments = db.execute(
        """
        SELECT *
        FROM enrollments
        WHERE class_id = ?
        ORDER BY CASE status WHEN 'enrolled' THEN 0 ELSE 1 END, created_at ASC
        """,
        (class_id,),
    ).fetchall()

    assignment_rows = db.execute(
        """
        SELECT em.enrollment_id, pm.id AS move_id, pm.name
        FROM enrollment_moves em
        JOIN pole_moves pm ON pm.id = em.pole_move_id
        WHERE em.enrollment_id IN (SELECT id FROM enrollments WHERE class_id = ?)
        ORDER BY pm.name ASC
        """,
        (class_id,),
    ).fetchall()

    assigned_by_enrollment = {}
    for row in assignment_rows:
        assigned_by_enrollment.setdefault(row["enrollment_id"], []).append(
            {"id": row["move_id"], "name": row["name"]}
        )

    enrollments_view = []
    for person in enrollments:
        assigned = assigned_by_enrollment.get(person["id"], [])
        person_dict = dict(person)
        created_at_value = (person_dict.get("created_at") or "").strip()
        if created_at_value:
            try:
                person_dict["registered_at_label"] = datetime.fromisoformat(created_at_value).strftime("%d.%m.%Y %H:%M:%S")
            except ValueError:
                person_dict["registered_at_label"] = created_at_value.replace("T", " ")[:19]
        else:
            person_dict["registered_at_label"] = "-"
        person_dict["assigned_move_ids"] = [item["id"] for item in assigned]
        person_dict["assigned_moves_text"] = ", ".join(item["name"] for item in assigned)
        enrollments_view.append(person_dict)

    return enrollments_view


@app.before_request
def bootstrap():
    ensure_bootstrap_once()


@app.after_request
def add_response_headers(response):
    if request.endpoint == "schedule" and request.method == "GET" and response.status_code == 200:
        cache_seconds_raw = os.getenv("SCHEDULE_PAGE_CACHE_SECONDS", "5").strip()
        try:
            cache_seconds = max(0, int(cache_seconds_raw))
        except ValueError:
            cache_seconds = 5

        if session.get("user_id"):
            response.headers["Cache-Control"] = (
                f"private, max-age={cache_seconds}, stale-while-revalidate=15"
            )
            response.headers["Vary"] = "Cookie"
        else:
            response.headers["Cache-Control"] = (
                f"public, max-age={cache_seconds}, stale-while-revalidate=15"
            )
    return response


@app.route("/")
def home():
    if not session.get("role"):
        return redirect(url_for("login", next="/"))
    return render_template("beta_home.html")


@app.route("/vibe-check")
def vibe_check():
    if not session.get("role"):
        return redirect(url_for("login", next="/vibe-check"))
    return render_template(
        "index.html",
        intermediary_survey_questions=INTERMEDIARY_SURVEY_QUESTIONS,
    )


@app.route("/schedule")
def schedule():
    if not session.get("role"):
        return redirect(url_for("login", next="/schedule"))
    week_start = get_requested_week_start(request.args.get("week_start", ""))
    week_end = week_start + timedelta(days=7)
    db = get_db()

    schedule_membership_classes_left = None
    if session.get("user_id") and session.get("role") == "user":
        db.execute(
            """
            UPDATE user_memberships
            SET status = 'past'
            WHERE user_id = ?
              AND status = 'active'
              AND end_date IS NOT NULL
              AND date(end_date) < date('now')
            """,
            (session.get("user_id"),),
        )
        sync_user_membership_status(db, session.get("user_id"))

        active_membership = db.execute(
            """
            SELECT id, price_option_id, membership_name, availability_window, classes_count, classes_used_offset, start_date, end_date
            FROM user_memberships
            WHERE user_id = ? AND status = 'active'
            ORDER BY id DESC
            LIMIT 1
            """,
            (session.get("user_id"),),
        ).fetchone()
        if active_membership:
            remaining_classes, total_classes = compute_membership_classes_left(
                db,
                session.get("user_email", ""),
                active_membership,
            )
            schedule_membership_classes_left = f"{remaining_classes}/{total_classes}"

        db.commit()

    user_participation_by_class = {}
    user_enrollment_id_by_class = {}
    user_notes_by_class = {}
    attendance_lists_by_class = {}
    if session.get("user_id") and session.get("role") == "user":
        user_enrollments = db.execute(
            """
            SELECT id, class_id, status, user_notes
            FROM enrollments
            WHERE participant_email = ? COLLATE NOCASE
            """,
            (session.get("user_email", ""),),
        ).fetchall()

        for row in user_enrollments:
            class_id = row["class_id"]
            status_value = row["status"]
            existing_status = user_participation_by_class.get(class_id)
            if existing_status == "enrolled":
                continue
            if status_value == "enrolled" or existing_status is None:
                user_participation_by_class[class_id] = status_value
                user_enrollment_id_by_class[class_id] = row["id"]
                user_notes_by_class[class_id] = row["user_notes"] or ""

        joined_class_ids = list(user_participation_by_class.keys())
        if joined_class_ids:
            placeholders = ",".join("?" for _ in joined_class_ids)
            attendance_rows = db.execute(
                f"""
                SELECT class_id, participant_name, participant_email, status
                FROM enrollments
                WHERE class_id IN ({placeholders})
                ORDER BY class_id ASC,
                         CASE status WHEN 'enrolled' THEN 0 ELSE 1 END,
                         created_at ASC
                """,
                joined_class_ids,
            ).fetchall()

            for row in attendance_rows:
                name_value = (row["participant_name"] or "").strip()
                email_value = (row["participant_email"] or "").strip()
                display_name = name_value or (email_value.split("@")[0] if email_value else "User")
                attendance_lists_by_class.setdefault(row["class_id"], []).append(
                    {"name": display_name, "status": row["status"]}
                )

    classes = [class_item for class_item in get_schedule_rows() if not class_item["is_past"]]
    classes = [
        class_item
        for class_item in classes
        if week_start <= parse_class_time(class_item["start_time"]).date() < week_end
    ]

    classes_by_day = {}
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        classes_by_day[day.isoformat()] = []

    now_value = get_current_time()
    for class_item in classes:
        class_start = parse_class_time(class_item["start_time"])
        day_key = class_start.date().isoformat()
        item = dict(class_item)
        item["time_label"] = class_start.strftime("%H:%M")
        item["date_time_label"] = class_start.strftime("%d.%m.%Y %H:%M")
        user_status = user_participation_by_class.get(item["id"])
        user_enrollment_id = user_enrollment_id_by_class.get(item["id"])
        item["user_participation_status"] = user_status
        item["can_view_attendance_list"] = user_status in {"enrolled", "waiting"}
        item["attendance_list"] = attendance_lists_by_class.get(item["id"], [])
        item["user_enrollment_id"] = user_enrollment_id
        item["user_note"] = user_notes_by_class.get(item["id"], "")
        item["can_drop"] = bool(user_enrollment_id) and (class_start - now_value) > timedelta(hours=4)
        classes_by_day.setdefault(day_key, []).append(item)

    week_days = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        week_days.append(
            {
                "date": day,
                "key": day.isoformat(),
                "weekday_label": day.strftime("%a"),
                "date_label": day.strftime("%d %b"),
                "classes": classes_by_day.get(day.isoformat(), []),
            }
        )

    previous_week = (week_start - timedelta(days=7)).isoformat()
    next_week = (week_start + timedelta(days=7)).isoformat()

    return render_template(
        "schedule.html",
        week_days=week_days,
        week_start=week_start,
        previous_week=previous_week,
        next_week=next_week,
        schedule_membership_classes_left=schedule_membership_classes_left,
    )


@app.post("/classes/<int:class_id>/join")
def join_class(class_id):
    if session.get("role") == "admin":
        flash("Admins cannot join classes from the schedule view.", "error")
        return schedule_redirect_response()

    if session.get("user_id") and session.get("role") == "user":
        name = (session.get("user_name") or "").strip()
        email = (session.get("user_email") or "").strip().lower()
    else:
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()

    if not name or not email:
        flash("Please provide both name and email.", "error")
        return schedule_redirect_response()

    if is_write_rate_limited(f"join:{class_id}"):
        flash("Too many booking attempts in a short time. Please wait a few seconds and try again.", "error")
        return schedule_redirect_response()

    db = get_db()
    status = None
    try:
        db.execute("BEGIN IMMEDIATE")

        selected_class = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
        if not selected_class:
            db.rollback()
            flash("Class not found.", "error")
            return schedule_redirect_response()

        if is_class_in_past(selected_class):
            db.rollback()
            flash("Past classes cannot be joined.", "error")
            return schedule_redirect_response()

        if selected_class["enrollment_status"] != "open":
            db.rollback()
            flash("This class is currently closed for enrollments.", "error")
            return schedule_redirect_response()

        existing = db.execute(
            "SELECT id FROM enrollments WHERE class_id = ? AND participant_email = ? COLLATE NOCASE",
            (class_id, email),
        ).fetchone()
        if existing:
            db.rollback()
            flash("You are already registered for this class.", "info")
            return schedule_redirect_response()

        enrolled_count = db.execute(
            "SELECT COUNT(*) FROM enrollments WHERE class_id = ? AND status = 'enrolled'",
            (class_id,),
        ).fetchone()[0]
        status = "enrolled" if enrolled_count < selected_class["capacity"] else "waiting"

        membership_price_option_id = None
        if session.get("user_id") and session.get("role") == "user":
            db.execute(
                """
                UPDATE user_memberships
                SET status = 'past'
                WHERE user_id = ?
                  AND status = 'active'
                  AND end_date IS NOT NULL
                  AND date(end_date) < date('now')
                """,
                (session.get("user_id"),),
            )
            sync_user_membership_status(db, session.get("user_id"))
            active_membership = db.execute(
                """
                SELECT price_option_id
                FROM user_memberships
                WHERE user_id = ? AND status = 'active'
                ORDER BY id DESC
                LIMIT 1
                """,
                (session.get("user_id"),),
            ).fetchone()
            if active_membership:
                membership_price_option_id = active_membership["price_option_id"]

        db.execute(
            """
            INSERT INTO enrollments (class_id, participant_name, participant_email, status, created_at, price_option_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (class_id, name, email, status, datetime.utcnow().isoformat(), membership_price_option_id),
        )
        db.commit()
    except sqlite3.Error:
        db.rollback()
        flash("Could not complete registration right now. Please try again.", "error")
        return schedule_redirect_response()

    if session.get("user_id") and session.get("role") == "user" and membership_price_option_id:
        # Post-enrollment membership notifications (non-blocking) — must run BEFORE
        # expire_membership_if_exhausted, because that marks the membership 'past',
        # making it invisible to an 'active'-only query afterwards.
        if status == "enrolled":
            try:
                pre_expire_mem = db.execute(
                    """
                    SELECT id, membership_name, classes_count, classes_used_offset,
                           start_date, end_date, expiry_reminder_sent, price_option_id
                    FROM user_memberships
                    WHERE user_id = ? AND status = 'active'
                    ORDER BY id DESC LIMIT 1
                    """,
                    (session.get("user_id"),),
                ).fetchone()
                if pre_expire_mem:
                    remaining, _ = compute_membership_classes_left(db, email, pre_expire_mem)
                    user_name = (session.get("user_name") or email).strip()
                    # 1) Last class used — remaining is 0 after this booking
                    if remaining == 0:
                        send_last_class_used_email(user_name, email, pre_expire_mem["membership_name"])
                    # 2) Expiry in ≤7 days (send once per membership)
                    elif pre_expire_mem["end_date"] and not pre_expire_mem["expiry_reminder_sent"]:
                        days_left = (datetime.fromisoformat(pre_expire_mem["end_date"]).date() - datetime.utcnow().date()).days
                        if days_left <= 7:
                            send_expiry_reminder_email(
                                user_name, email,
                                pre_expire_mem["membership_name"],
                                pre_expire_mem["end_date"],
                                remaining,
                            )
                            db.execute(
                                "UPDATE user_memberships SET expiry_reminder_sent = 1 WHERE id = ?",
                                (pre_expire_mem["id"],),
                            )
                            db.commit()
            except Exception:
                pass

        expire_membership_if_exhausted(db, session.get("user_id"), email)
        db.commit()

    if status == "enrolled":
        flash("You are enrolled in the class.", "success")
    else:
        flash("Class is full. You were added to the waiting list.", "info")
    return schedule_redirect_response()


@app.post("/classes/<int:class_id>/notify")
def request_class_open_notification(class_id):
    if is_write_rate_limited(f"notify:{class_id}"):
        flash("Too many notification requests in a short time. Please wait a few seconds and try again.", "error")
        return schedule_redirect_response()

    db = get_db()
    selected_class = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not selected_class:
        flash("Class not found.", "error")
        return schedule_redirect_response()

    if selected_class["enrollment_status"] == "open":
        flash("This class is already open. You can join now.", "info")
        return schedule_redirect_response()

    if session.get("user_id") and session.get("role") == "user":
        participant_name = (session.get("user_name") or "").strip()
        participant_email = (session.get("user_email") or "").strip().lower()
    else:
        participant_name = request.form.get("name", "").strip()
        participant_email = request.form.get("email", "").strip().lower()

    if not participant_name or not participant_email:
        flash("Please provide both name and email for notifications.", "error")
        return schedule_redirect_response()

    existing = db.execute(
        "SELECT id FROM class_open_notifications WHERE class_id = ? AND participant_email = ? COLLATE NOCASE",
        (class_id, participant_email),
    ).fetchone()
    if existing:
        flash("You are already on the notification list for this class.", "info")
        return schedule_redirect_response()

    db.execute(
        """
        INSERT INTO class_open_notifications (class_id, participant_name, participant_email, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (class_id, participant_name, participant_email, datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("You will be notified by email when this class opens.", "success")
    return schedule_redirect_response()


@app.route("/user/register", methods=["GET", "POST"])
def user_register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not full_name or not email or not password:
            flash("Name, email, and password are required.", "error")
            return redirect(url_for("user_register"))

        if len(password) < 6:
            flash("Password must have at least 6 characters.", "error")
            return redirect(url_for("user_register"))

        db = get_db()
        existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            flash("An account with this email already exists.", "error")
            return redirect(url_for("user_register"))

        db.execute(
            "INSERT INTO users (full_name, email, password_hash, role, membership_status, created_at) VALUES (?, ?, ?, 'user', 'not_active', ?)",
            (full_name, email, generate_password_hash(password), datetime.utcnow().isoformat()),
        )
        db.commit()

        user = db.execute("SELECT id, full_name, email FROM users WHERE email = ?", (email,)).fetchone()
        clear_admin_session()
        session["user_id"] = user["id"]
        session["user_name"] = user["full_name"]
        session["user_email"] = user["email"]
        session["role"] = "user"
        flash("Account created successfully.", "success")
        return redirect(url_for("user_account"))

    return render_template("user_register.html")


def clear_user_session():
    session.pop("user_id", None)
    session.pop("user_name", None)
    session.pop("user_email", None)
    if session.get("role") == "user":
        session.pop("role", None)


def clear_admin_session():
    session.pop("admin_user_id", None)
    session.pop("admin_name", None)
    session.pop("admin_email", None)
    session.pop("is_admin", None)
    if session.get("role") == "admin":
        session.pop("role", None)


def safe_next_path(default_endpoint):
    next_path = request.form.get("next") or request.args.get("next")
    if next_path and next_path.startswith("/"):
        return next_path
    return url_for(default_endpoint)


def user_has_enabled_community(db, user_id):
    if not user_id:
        return False
    row = db.execute(
        "SELECT share_oracol_with_others FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    return bool(row and row["share_oracol_with_others"])


def get_user_membership_header_summary(db, user_id, user_email):
    if not user_id:
        return None

    active_membership = db.execute(
        """
                SELECT id, membership_name, price_option_id, classes_count, classes_used_offset, start_date, end_date
        FROM user_memberships
        WHERE user_id = ?
          AND status = 'active'
          AND (end_date IS NULL OR date(end_date) >= date('now'))
        ORDER BY id DESC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    if not active_membership:
        return None

    remaining_classes, total_classes = compute_membership_classes_left(
        db,
        user_email or "",
        active_membership,
    )
    return f"{active_membership['membership_name']} · {remaining_classes}/{total_classes} classes left"


@app.context_processor
def inject_navigation_flags():
    show_community_nav = False
    header_membership_summary = None
    polibrary_pending_count = 0
    if session.get("role") == "user" and session.get("user_id"):
        db = get_db()
        show_community_nav = user_has_enabled_community(db, session.get("user_id"))
        header_membership_summary = get_user_membership_header_summary(
            db,
            session.get("user_id"),
            session.get("user_email"),
        )
    if session.get("role") == "admin":
        db = get_db()
        row = db.execute(
            "SELECT COUNT(*) AS cnt FROM pole_move_photo_proposals WHERE status = 'pending'"
        ).fetchone()
        new_row = db.execute(
            "SELECT COUNT(*) AS cnt FROM pole_move_new_proposals WHERE status = 'pending'"
        ).fetchone()
        polibrary_pending_count = (row["cnt"] if row else 0) + (new_row["cnt"] if new_row else 0)
    return {
        "show_community_nav": show_community_nav,
        "header_membership_summary": header_membership_summary,
        "polibrary_pending_count": polibrary_pending_count,
    }


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")

        email = identifier.lower()
        db = get_db()
        user = db.execute(
            "SELECT id, full_name, email, password_hash, role FROM users WHERE lower(email) = lower(?)",
            (email,),
        ).fetchone()

        if (
            not user
            or not check_password_hash(user["password_hash"], password)
        ):
            flash("Invalid email or password.", "error")
            return redirect(url_for("login", next=request.form.get("next", "")))

        clear_user_session()
        clear_admin_session()

        if user["role"] == "admin":
            session["is_admin"] = True
            session["role"] = "admin"
            session["admin_user_id"] = user["id"]
            session["admin_name"] = user["full_name"]
            session["admin_email"] = user["email"]
            flash("Logged in as girlboss, another day another slay!", "success")
            return redirect(safe_next_path("admin_dashboard"))

        session["user_id"] = user["id"]
        session["user_name"] = user["full_name"]
        session["user_email"] = user["email"]
        session["role"] = "user"
        flash("Logged in successfully.", "success")
        return redirect(safe_next_path("user_account"))

    return render_template(
        "login.html",
        next_path=request.args.get("next", ""),
    )


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if email:
            db = get_db()
            user = db.execute(
                "SELECT id, email, role FROM users WHERE lower(email) = lower(?)",
                (email,),
            ).fetchone()
            if user and user["role"] == "user":
                token = generate_password_reset_token(user["email"])
                reset_url = url_for("reset_password", token=token, _external=True)
                send_password_reset_email(user["email"], reset_url)

        flash("If an account exists, a reset link has been sent.", "info")
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    email, token_error = verify_password_reset_token(token)
    if token_error:
        flash("This reset link is invalid or expired. Please request a new one.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(password) < 6:
            flash("Password must have at least 6 characters.", "error")
            return redirect(url_for("reset_password", token=token))

        if password != confirm_password:
            flash("Password confirmation does not match.", "error")
            return redirect(url_for("reset_password", token=token))

        db = get_db()
        user = db.execute(
            "SELECT id, role FROM users WHERE lower(email) = lower(?)",
            (email,),
        ).fetchone()
        if not user or user["role"] != "user":
            flash("This reset link is invalid or expired. Please request a new one.", "error")
            return redirect(url_for("forgot_password"))

        db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(password), user["id"]),
        )
        db.commit()
        flash("Password reset successful. You can now sign in.", "success")
        return redirect(url_for("login"))

    return render_template("reset_password.html")


@app.get("/logout")
def logout():
    clear_user_session()
    clear_admin_session()
    return redirect(url_for("home"))


@app.post("/intermediary-survey/submit")
def submit_intermediary_survey():
    if not session.get("user_id"):
        return redirect(url_for("login", next="/"))
    answers_collected = []
    for index, question in enumerate(INTERMEDIARY_SURVEY_QUESTIONS):
        raw = (request.form.get(f"q{index}") or "").strip()
        if raw:
            answers_collected.append((index, raw[:2000]))
    if not answers_collected:
        flash("Please answer at least one question before submitting.", "error")
        return redirect(url_for("home"))
    db = get_db()
    now_iso = datetime.utcnow().isoformat()
    db.executemany(
        """
        INSERT INTO intermediary_survey_responses (user_id, question_index, answer, created_at)
        VALUES (?, ?, ?, ?)
        """,
        [(session.get("user_id"), index, answer, now_iso) for index, answer in answers_collected],
    )
    db.commit()
    flash("Thank you! Your answers are saved.", "success")
    return redirect(url_for("home"))


@app.get("/user/login")
def user_login():
    return redirect(url_for("login"))


@app.get("/admin/login")
def admin_login():
    return redirect(url_for("login", next=request.args.get("next", "")))


@app.get("/user/logout")
def user_logout():
    return redirect(url_for("logout"))


@app.get("/user/account")
@user_required
def user_account():
    db = get_db()
    active_tab = request.args.get("tab", "info").strip()
    if active_tab not in {"info", "membership", "dictionary", "classes"}:
        active_tab = "info"
    info_view = request.args.get("info_view", "basic").strip()
    if info_view not in {"basic", "oracol"}:
        info_view = "basic"

    user_profile = db.execute(
        "SELECT id, full_name, email, created_at, studio_start_date, preferred_name, aerial_experience, pronouns, favorite_color, favorite_song, favorite_pole_move, has_injuries, injuries_details, instructor_attention_notes, spirit_animal, emotional_support_song, move_obsessed, move_humbles_weekly, signature_spin_energy, pole_alter_ego_name, post_class_ritual, pole_start_reason, younger_self_thoughts, share_oracol_with_others FROM users WHERE id = ?",
        (session.get("user_id"),),
    ).fetchone()
    if not user_profile:
        clear_user_session()
        flash("Your account could not be found. Please log in again.", "error")
        return redirect(url_for("login"))

    platform_start_label = "-"
    created_at_raw = user_profile["created_at"]
    if created_at_raw:
        try:
            platform_start_label = datetime.fromisoformat(created_at_raw).strftime("%Y-%m-%d")
        except ValueError:
            platform_start_label = created_at_raw

    db.execute(
        """
        UPDATE user_memberships
        SET status = 'past'
        WHERE user_id = ?
          AND status = 'active'
          AND end_date IS NOT NULL
          AND date(end_date) < date('now')
        """,
        (session.get("user_id"),),
    )
    sync_user_membership_status(db, session.get("user_id"))
    db.commit()

    active_membership = db.execute(
        """
        SELECT id, price_option_id, membership_name, availability_window, classes_count, classes_used_offset, start_date, end_date
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
        ORDER BY id DESC
        LIMIT 1
        """,
        (session.get("user_id"),),
    ).fetchone()

    active_membership_classes_left = None
    if active_membership:
        remaining_classes, total_classes = compute_membership_classes_left(
            db,
            session.get("user_email", ""),
            active_membership,
        )
        active_membership_classes_left = f"{remaining_classes}/{total_classes}"

    past_memberships = db.execute(
        """
        SELECT membership_name, availability_window, classes_count, start_date, end_date
        FROM user_memberships
        WHERE user_id = ? AND status = 'past'
        ORDER BY COALESCE(end_date, '9999-12-31') DESC, id DESC
        """,
        (session.get("user_id"),),
    ).fetchall()

    membership_options = [
        option
        for option in get_price_options()
        if option["is_membership"] and (option["name"] or "").strip().lower() != "firemsn pass"
    ]

    enrollment_rows = db.execute(
        """
        SELECT e.id, c.id AS class_id, c.title, c.start_time, e.status, e.user_notes
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.participant_email = ? COLLATE NOCASE
        ORDER BY c.start_time ASC
        """,
        (session.get("user_email", ""),),
    ).fetchall()

    upcoming_enrollments = []
    past_enrollments = []
    now_value = get_current_time()
    for row in enrollment_rows:
        item = dict(row)
        class_start = parse_class_time(row["start_time"])
        item["formatted_time"] = class_start.strftime("%Y-%m-%d %H:%M")
        if class_start < now_value:
            past_enrollments.append(item)
        else:
            item["can_drop"] = (class_start - now_value) > timedelta(hours=4)
            upcoming_enrollments.append(item)

    attendance_lists_by_class = {}
    upcoming_class_ids = [item["class_id"] for item in upcoming_enrollments]
    if upcoming_class_ids:
        placeholders = ",".join("?" for _ in upcoming_class_ids)
        attendance_rows = db.execute(
            f"""
            SELECT class_id, participant_name, participant_email, status
            FROM enrollments
            WHERE class_id IN ({placeholders})
            ORDER BY class_id ASC,
                     CASE status WHEN 'enrolled' THEN 0 ELSE 1 END,
                     created_at ASC
            """,
            upcoming_class_ids,
        ).fetchall()

        for row in attendance_rows:
            name_value = (row["participant_name"] or "").strip()
            email_value = (row["participant_email"] or "").strip()
            display_name = name_value or (email_value.split("@")[0] if email_value else "User")
            attendance_lists_by_class.setdefault(row["class_id"], []).append(
                {
                    "name": display_name,
                    "status": "Enrolled" if row["status"] == "enrolled" else "Waiting",
                }
            )

    for item in upcoming_enrollments:
        item["attendance_list"] = attendance_lists_by_class.get(item["class_id"], [])

    moves_by_category = get_pole_moves_by_category()
    status_rows = db.execute(
        "SELECT pole_move_id, status FROM user_move_status WHERE user_id = ?",
        (session.get("user_id"),),
    ).fetchall()
    move_status_map = {row["pole_move_id"]: row["status"] for row in status_rows}

    status_lists = {"achieved": [], "in_progress": [], "wishlist": []}
    for category_key, _label in POLE_MOVE_CATEGORIES:
        for move in moves_by_category.get(category_key, []):
            status = move_status_map.get(move["id"])
            if status in status_lists:
                status_lists[status].append(move)

    diary_stats = []
    for category_key, category_label in POLE_MOVE_CATEGORIES:
        if category_key not in {"beginner", "intermediate", "advanced", "dynamic_tricks"}:
            continue
        category_moves = moves_by_category.get(category_key, [])
        total_moves = len(category_moves)
        achieved_moves = sum(1 for move in category_moves if move_status_map.get(move["id"]) == "achieved")
        percentage = round((achieved_moves * 100 / total_moves), 1) if total_moves > 0 else 0
        diary_stats.append(
            {
                "key": category_key,
                "label": category_label,
                "achieved": achieved_moves,
                "total": total_moves,
                "percentage": percentage,
            }
        )

    user_experience_fields = get_user_experience_fields(db)
    basic_fields = [
        item for item in user_experience_fields.get("basic", []) if item.get("is_enabled")
    ]
    basic_fields = move_field_after(basic_fields, "preferred_name", "email")
    basic_fields = move_field_after(basic_fields, "pronouns", "preferred_name")
    oracol_fields = [
        item for item in user_experience_fields.get("oracol", []) if item.get("is_enabled")
    ]
    custom_values = get_user_custom_values(db, session.get("user_id"))

    return render_template(
        "user_account.html",
        active_user_tab=active_tab,
        info_view=info_view,
        user_profile=user_profile,
        platform_start_label=platform_start_label,
        upcoming_enrollments=upcoming_enrollments,
        past_enrollments=past_enrollments,
        pole_categories=get_pole_categories(),
        pole_moves_by_category=moves_by_category,
        move_status_map=move_status_map,
        status_lists=status_lists,
        diary_stats=diary_stats,
        ux_basic_fields=basic_fields,
        ux_oracol_fields=oracol_fields,
        ux_basic_custom_values=custom_values.get("basic", {}),
        ux_oracol_custom_values=custom_values.get("oracol", {}),
        ux_basic_has_injuries=any(item["field_key"] == "has_injuries" for item in basic_fields),
        ux_basic_builtin_keys=get_builtin_user_experience_keys("basic"),
        ux_oracol_builtin_keys=get_builtin_user_experience_keys("oracol"),
        active_membership=active_membership,
        active_membership_classes_left=active_membership_classes_left,
        past_memberships=past_memberships,
        membership_options=membership_options,
    )


@app.get("/community")
def community():
    db = get_db()
    role = session.get("role")
    if role == "admin":
        pass
    elif role == "user" and session.get("user_id"):
        user_id = session.get("user_id")
        if not user_has_enabled_community(db, user_id):
            flash("Enable 'Share with others' in Oracol to access Community.", "info")
            return redirect(url_for("user_account", tab="info", info_view="oracol"))
    else:
        return redirect(url_for("login", next=request.path))

    user_experience_fields = get_user_experience_fields(db)
    oracol_fields = [
        item for item in user_experience_fields.get("oracol", []) if item.get("is_enabled")
    ]

    shared_users = db.execute(
        """
        SELECT id,
               full_name,
               preferred_name,
               spirit_animal,
               emotional_support_song,
               move_obsessed,
               move_humbles_weekly,
               signature_spin_energy,
               pole_alter_ego_name,
               post_class_ritual,
               pole_start_reason,
               younger_self_thoughts,
               email
        FROM users
        WHERE share_oracol_with_others = 1
        """
    ).fetchall()

    def _safe_display_name_sort_key(row):
        preferred_name = "" if row["preferred_name"] is None else str(row["preferred_name"]).strip()
        full_name = "" if row["full_name"] is None else str(row["full_name"]).strip()
        email_value = "" if row["email"] is None else str(row["email"]).strip()
        return (preferred_name or full_name or email_value).lower()

    shared_users = sorted(shared_users, key=_safe_display_name_sort_key)

    shared_user_ids = [row["id"] for row in shared_users]
    custom_values_by_user = {}
    if shared_user_ids:
        placeholders = ",".join("?" for _ in shared_user_ids)
        custom_rows = db.execute(
            f"""
            SELECT user_id, field_key, field_value
            FROM user_profile_custom_values
            WHERE section = 'oracol'
              AND user_id IN ({placeholders})
            """,
            shared_user_ids,
        ).fetchall()
        for row in custom_rows:
            custom_values_by_user.setdefault(row["user_id"], {})[row["field_key"]] = row["field_value"] or ""

    community_entries = []
    for user_row in shared_users:
        preferred_name = user_row["preferred_name"]
        full_name = user_row["full_name"]
        preferred_name_text = "" if preferred_name is None else str(preferred_name).strip()
        full_name_text = "" if full_name is None else str(full_name).strip()
        display_name = preferred_name_text or full_name_text or "User"
        values = []
        for field in oracol_fields:
            field_key = field["field_key"]
            if field_key in ORACOL_USER_COLUMN_KEYS and field_key in user_row.keys():
                raw_value = user_row[field_key] if field_key in user_row.keys() else ""
            else:
                raw_value = custom_values_by_user.get(user_row["id"], {}).get(field_key, "")

            cleaned_value = "" if raw_value is None else str(raw_value).strip()
            if cleaned_value:
                values.append({"label": field["field_label"], "value": cleaned_value})

        preview = values[0]["value"] if values else "No Oracol details yet."
        if len(preview) > 80:
            preview = f"{preview[:80].rstrip()}…"

        community_entries.append(
            {
                "display_name": display_name,
                "preview": preview,
                "values": values,
            }
        )

    return render_template(
        "community.html",
        community_entries=community_entries,
    )


@app.get("/account-preview")
@user_required
def account_preview():
    active_nav = (request.args.get("active_nav") or "account").strip().lower()
    if active_nav not in {"home", "schedule", "account", "community"}:
        active_nav = "account"

    active_account_tab = (request.args.get("active_account_tab") or "info").strip().lower()
    if active_account_tab not in {"info", "membership", "dictionary", "classes"}:
        active_account_tab = "info"

    active_subtab = (request.args.get("active_subtab") or "oracol").strip().lower()
    if active_subtab not in {"basic", "oracol"}:
        active_subtab = "oracol"

    return render_template(
        "account.html",
        user_name=session.get("user_name") or session.get("user_email") or "User",
        active_nav=active_nav,
        active_account_tab=active_account_tab,
        active_subtab=active_subtab,
    )


@app.post("/user/profile/basic")
@user_required
def update_user_profile_basic():
    db = get_db()
    enabled_basic = set(get_enabled_user_experience_map(db, "basic").keys())
    current_user = db.execute(
        "SELECT studio_start_date, preferred_name, aerial_experience, pronouns, has_injuries, injuries_details, instructor_attention_notes FROM users WHERE id = ?",
        (session.get("user_id"),),
    ).fetchone()
    if not current_user:
        flash("User not found.", "error")
        return redirect(url_for("login"))

    studio_start_date = (
        request.form.get("studio_start_date", "").strip()
        if "studio_start_date" in enabled_basic
        else (current_user["studio_start_date"] or "")
    )
    preferred_name = (
        request.form.get("preferred_name", "").strip()
        if "preferred_name" in enabled_basic
        else (current_user["preferred_name"] or "")
    )
    aerial_experience = (
        request.form.get("aerial_experience", "").strip()
        if "aerial_experience" in enabled_basic
        else (current_user["aerial_experience"] or "")
    )
    pronouns = (
        request.form.get("pronouns", "").strip().lower()
        if "pronouns" in enabled_basic
        else ((current_user["pronouns"] or "").strip().lower())
    )
    has_injuries = (
        request.form.get("has_injuries", "").strip() == "yes"
        if "has_injuries" in enabled_basic
        else bool(current_user["has_injuries"])
    )
    injuries_details = (
        request.form.get("injuries_details", "").strip()
        if "injuries_details" in enabled_basic
        else (current_user["injuries_details"] or "")
    )
    instructor_attention_notes = (
        request.form.get("instructor_attention_notes", "").strip()
        if "instructor_attention_notes" in enabled_basic
        else (current_user["instructor_attention_notes"] or "")
    )

    if "studio_start_date" in enabled_basic and studio_start_date:
        try:
            datetime.fromisoformat(studio_start_date)
        except ValueError:
            flash("Please provide a valid studio start date.", "error")
            return redirect(url_for("user_account", tab="info", info_view="basic"))

    if "has_injuries" in enabled_basic and "injuries_details" in enabled_basic and has_injuries and not injuries_details:
        flash("Please add injury details when selecting yes.", "error")
        return redirect(url_for("user_account", tab="info", info_view="basic"))

    if "pronouns" in enabled_basic and pronouns and pronouns not in PRONOUN_OPTIONS:
        flash("Please choose a valid pronoun option.", "error")
        return redirect(url_for("user_account", tab="info", info_view="basic"))

    if "injuries_details" in enabled_basic and not has_injuries:
        injuries_details = ""

    db.execute(
        "UPDATE users SET studio_start_date = ?, preferred_name = ?, aerial_experience = ?, pronouns = ?, has_injuries = ?, injuries_details = ?, instructor_attention_notes = ? WHERE id = ?",
        (
            studio_start_date if studio_start_date else None,
            preferred_name if preferred_name else None,
            aerial_experience if aerial_experience else None,
            pronouns if pronouns else None,
            1 if has_injuries else 0,
            injuries_details if injuries_details else None,
            instructor_attention_notes if instructor_attention_notes else None,
            session.get("user_id"),
        ),
    )

    custom_payload = {}
    for field in get_user_experience_fields(db).get("basic", []):
        field_key = field["field_key"]
        if field_key not in enabled_basic:
            continue
        if is_builtin_user_experience_field("basic", field_key):
            continue
        custom_payload[field_key] = request.form.get(f"custom__basic__{field_key}", "")
    upsert_user_custom_values(db, session.get("user_id"), "basic", custom_payload)

    db.commit()
    flash("Basic info updated.", "success")
    return redirect(url_for("user_account", tab="info", info_view="basic"))


@app.post("/user/profile/oracol")
@user_required
def update_user_profile_oracol():
    db = get_db()
    enabled_oracol = set(get_enabled_user_experience_map(db, "oracol").keys())
    oracol_column_keys = sorted(ORACOL_USER_COLUMN_KEYS)
    select_columns = ", ".join(oracol_column_keys + ["share_oracol_with_others"])
    current_user = db.execute(
        f"SELECT {select_columns} FROM users WHERE id = ?",
        (session.get("user_id"),),
    ).fetchone()
    if not current_user:
        flash("User not found.", "error")
        return redirect(url_for("login"))

    column_values = {}
    for field_key in oracol_column_keys:
        if field_key in enabled_oracol:
            column_values[field_key] = request.form.get(field_key, "").strip()
        else:
            column_values[field_key] = current_user[field_key] or ""

    share_oracol_with_others = request.form.get("share_oracol_with_others", "") == "1"

    db.execute(
        f"UPDATE users SET {', '.join(f'{field_key} = ?' for field_key in oracol_column_keys)}, share_oracol_with_others = ? WHERE id = ?",
        tuple(
            column_values[field_key] if column_values[field_key] else None
            for field_key in oracol_column_keys
        )
        + (1 if share_oracol_with_others else 0, session.get("user_id")),
    )

    custom_payload = {}
    for field in get_user_experience_fields(db).get("oracol", []):
        field_key = field["field_key"]
        if field_key not in enabled_oracol:
            continue
        if field_key in ORACOL_USER_COLUMN_KEYS:
            continue
        custom_payload[field_key] = request.form.get(f"custom__oracol__{field_key}", "")
    upsert_user_custom_values(db, session.get("user_id"), "oracol", custom_payload)

    db.commit()
    flash("Oracol updated.", "success")
    return redirect(url_for("user_account", tab="info", info_view="oracol"))


@app.get("/admin/user-experience")
@admin_required
def admin_user_experience():
    db = get_db()
    field_config = get_user_experience_fields(db)
    return render_template(
        "admin_user_experience.html",
        active_admin_tab="members",
        active_admin_subtab="user_experience",
        basic_fields=field_config.get("basic", []),
        oracol_fields=field_config.get("oracol", []),
        basic_builtin_keys=get_builtin_user_experience_keys("basic"),
        oracol_builtin_keys=get_builtin_user_experience_keys("oracol"),
    )


@app.post("/admin/user-experience")
@admin_required
def admin_update_user_experience():
    db = get_db()
    ensure_user_experience_fields(db)
    action = (request.form.get("action", "") or "").strip()

    if action == "add_basic":
        new_basic_label = request.form.get("new_field_label_basic", "").strip()
        if not new_basic_label:
            flash("Please enter a label before adding a Basic Info field.", "error")
            return redirect(url_for("admin_user_experience"))

        new_key = build_user_experience_field_key(db, "basic", new_basic_label)
        next_sort = db.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM user_experience_fields WHERE section = 'basic'"
        ).fetchone()[0]
        db.execute(
            """
            INSERT INTO user_experience_fields (section, field_key, field_label, is_enabled, sort_order)
            VALUES ('basic', ?, ?, 1, ?)
            """,
            (new_key, new_basic_label, next_sort),
        )
        db.commit()
        flash("Basic Info field added.", "success")
        return redirect(url_for("admin_user_experience"))

    if action == "add_oracol":
        new_oracol_label = request.form.get("new_field_label_oracol", "").strip()
        if not new_oracol_label:
            flash("Please enter a label before adding an Oracol field.", "error")
            return redirect(url_for("admin_user_experience"))

        new_key = build_user_experience_field_key(db, "oracol", new_oracol_label)
        next_sort = db.execute(
            "SELECT COALESCE(MAX(sort_order), -1) + 1 FROM user_experience_fields WHERE section = 'oracol'"
        ).fetchone()[0]
        db.execute(
            """
            INSERT INTO user_experience_fields (section, field_key, field_label, is_enabled, sort_order)
            VALUES ('oracol', ?, ?, 1, ?)
            """,
            (new_key, new_oracol_label, next_sort),
        )
        db.commit()
        flash("Oracol field added.", "success")
        return redirect(url_for("admin_user_experience"))

    if action == "delete_field":
        delete_section = (request.form.get("delete_section", "") or "").strip()
        delete_field_key = (request.form.get("delete_field_key", "") or "").strip()

        if delete_section not in {"basic", "oracol"} or not delete_field_key:
            flash("Invalid field delete request.", "error")
            return redirect(url_for("admin_user_experience"))

        exists = db.execute(
            "SELECT field_key FROM user_experience_fields WHERE section = ? AND field_key = ?",
            (delete_section, delete_field_key),
        ).fetchone()
        if not exists:
            flash("Field not found.", "error")
            return redirect(url_for("admin_user_experience"))

        if is_builtin_user_experience_field(delete_section, delete_field_key):
            db.execute(
                """
                UPDATE user_experience_fields
                SET is_enabled = 0
                WHERE section = ? AND field_key = ?
                """,
                (delete_section, delete_field_key),
            )
        else:
            db.execute(
                "DELETE FROM user_experience_fields WHERE section = ? AND field_key = ?",
                (delete_section, delete_field_key),
            )
            db.execute(
                "DELETE FROM user_profile_custom_values WHERE section = ? AND field_key = ?",
                (delete_section, delete_field_key),
            )

        db.commit()
        flash("Field removed.", "success")
        return redirect(url_for("admin_user_experience"))

    field_config = get_user_experience_fields(db)

    for section in ("basic", "oracol"):
        section_fields = field_config.get(section, [])
        for index, field in enumerate(section_fields):
            field_key = field["field_key"]
            label_form_key = f"label__{section}__{field_key}"
            enabled_form_key = f"enabled__{section}__{field_key}"
            remove_form_key = f"remove__{section}__{field_key}"
            order_form_key = f"order__{section}__{field_key}"
            custom_label = request.form.get(label_form_key, "").strip()
            remove_requested = request.form.get(remove_form_key) == "on"
            sort_order_raw = request.form.get(order_form_key, "").strip()
            try:
                sort_order = int(sort_order_raw)
            except ValueError:
                sort_order = index

            if remove_requested:
                if is_builtin_user_experience_field(section, field_key):
                    db.execute(
                        """
                        UPDATE user_experience_fields
                        SET is_enabled = 0
                        WHERE section = ? AND field_key = ?
                        """,
                        (section, field_key),
                    )
                else:
                    db.execute(
                        "DELETE FROM user_experience_fields WHERE section = ? AND field_key = ?",
                        (section, field_key),
                    )
                    db.execute(
                        "DELETE FROM user_profile_custom_values WHERE section = ? AND field_key = ?",
                        (section, field_key),
                    )
                continue

            db.execute(
                """
                UPDATE user_experience_fields
                SET field_label = ?, is_enabled = ?, sort_order = ?
                WHERE section = ? AND field_key = ?
                """,
                (
                    custom_label if custom_label else field["field_label"],
                    1 if request.form.get(enabled_form_key) == "on" else 0,
                    sort_order,
                    section,
                    field_key,
                ),
            )

    db.commit()
    flash("User experience fields updated.", "success")
    return redirect(url_for("admin_user_experience"))


@app.post("/user/moves/<int:move_id>/status")
@user_required
def update_user_move_status(move_id):
    new_status = request.form.get("status", "").strip()
    valid_statuses = {"achieved", "in_progress", "wishlist", "none"}
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in (
        request.headers.get("Accept") or ""
    )

    def json_response(message, status_code, ok=False):
        return jsonify({"ok": ok, "message": message}), status_code

    if new_status not in valid_statuses:
        if wants_json:
            return json_response("Invalid move status.", 400)
        flash("Invalid move status.", "error")
        return redirect(url_for("user_account", tab="dictionary"))

    db = get_db()
    move = db.execute("SELECT id FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        if wants_json:
            return json_response("Move not found.", 404)
        flash("Move not found.", "error")
        return redirect(url_for("user_account", tab="dictionary"))

    if new_status == "none":
        db.execute(
            "DELETE FROM user_move_status WHERE user_id = ? AND pole_move_id = ?",
            (session.get("user_id"), move_id),
        )
    else:
        db.execute(
            """
            INSERT INTO user_move_status (user_id, pole_move_id, status, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, pole_move_id)
            DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at
            """,
            (session.get("user_id"), move_id, new_status, datetime.utcnow().isoformat()),
        )

    db.commit()
    if wants_json:
        return jsonify(
            {
                "ok": True,
                "status": new_status,
                "label": (new_status or "none").replace("_", " ").title(),
            }
        )
    flash("Move status updated.", "success")
    return redirect(url_for("user_account", tab="dictionary"))


@app.post("/user/enrollments/<int:enrollment_id>/drop")
@user_required
def drop_user_class(enrollment_id):
    if is_write_rate_limited(f"drop:{enrollment_id}"):
        flash("Too many drop attempts in a short time. Please wait a few seconds and try again.", "error")
        source = (request.form.get("source") or "").strip().lower()
        week_start = (request.form.get("week_start") or "").strip()
        if source == "schedule":
            if week_start:
                return redirect(url_for("schedule", week_start=week_start))
            return redirect(url_for("schedule"))
        return redirect(url_for("user_account", tab="classes"))

    db = get_db()
    source = (request.form.get("source") or "").strip().lower()
    week_start = (request.form.get("week_start") or "").strip()

    def redirect_after_drop():
        if source == "schedule":
            if week_start:
                return redirect(url_for("schedule", week_start=week_start))
            return redirect(url_for("schedule"))
        return redirect(url_for("user_account", tab="classes"))

    enrollment = db.execute(
        "SELECT e.id, e.class_id, e.participant_email, e.status, e.price_option_id, c.start_time FROM enrollments e JOIN classes c ON c.id = e.class_id WHERE e.id = ?",
        (enrollment_id,),
    ).fetchone()
    if not enrollment:
        flash("Class enrollment not found.", "error")
        return redirect_after_drop()

    if enrollment["participant_email"].lower() != (session.get("user_email") or "").lower():
        flash("You can only drop your own classes.", "error")
        return redirect_after_drop()

    now_value = get_current_time()

    if parse_class_time(enrollment["start_time"]) < now_value:
        flash("Past classes are read-only.", "error")
        return redirect_after_drop()

    class_start = parse_class_time(enrollment["start_time"])
    dropped_within_4_hours = (class_start - now_value) <= timedelta(hours=4)

    charged_membership = False
    if dropped_within_4_hours and enrollment["status"] == "enrolled":
        charge_price_option_id = enrollment["price_option_id"]
        if not charge_price_option_id and session.get("user_id"):
            class_day = parse_class_time(enrollment["start_time"]).date().isoformat()
            fallback_membership = db.execute(
                """
                SELECT price_option_id
                FROM user_memberships
                WHERE user_id = ?
                  AND price_option_id IS NOT NULL
                  AND (start_date IS NULL OR date(start_date) <= date(?))
                  AND (end_date IS NULL OR date(end_date) >= date(?))
                ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, id DESC
                LIMIT 1
                """,
                (session.get("user_id"), class_day, class_day),
            ).fetchone()
            if fallback_membership:
                charge_price_option_id = fallback_membership["price_option_id"]

        if charge_price_option_id:
            db.execute(
                """
                INSERT OR IGNORE INTO late_drop_membership_charges
                (class_id, participant_email, price_option_id, class_start_time, charged_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    enrollment["class_id"],
                    enrollment["participant_email"],
                    charge_price_option_id,
                    enrollment["start_time"],
                    datetime.utcnow().isoformat(),
                ),
            )
            charged_membership = True

    db.execute("DELETE FROM enrollment_moves WHERE enrollment_id = ?", (enrollment_id,))
    db.execute("DELETE FROM enrollments WHERE id = ?", (enrollment_id,))
    db.commit()
    if charged_membership and session.get("user_id"):
        expire_membership_if_exhausted(db, session.get("user_id"), enrollment["participant_email"])
        db.commit()

    # After a non-late drop (or any drop), the deleted enrollment may restore classes
    # to a membership that was previously auto-expired due to exhaustion. Re-activate
    # it if it still has classes left and hasn't passed its end date.
    if session.get("user_id"):
        user_id = session.get("user_id")
        user_email = enrollment["participant_email"]
        has_active = db.execute(
            "SELECT 1 FROM user_memberships WHERE user_id = ? AND status = 'active'",
            (user_id,),
        ).fetchone()
        if not has_active:
            past_mem = db.execute(
                """
                SELECT id, price_option_id, membership_name, availability_window,
                       classes_count, classes_used_offset, start_date, end_date
                FROM user_memberships
                WHERE user_id = ? AND status = 'past'
                  AND (end_date IS NULL OR date(end_date) >= date('now'))
                ORDER BY id DESC
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
            if past_mem:
                remaining, _ = compute_membership_classes_left(db, user_email, past_mem)
                if remaining > 0:
                    db.execute(
                        "UPDATE user_memberships SET status = 'active' WHERE id = ?",
                        (past_mem["id"],),
                    )
                    sync_user_membership_status(db, user_id)
                    db.commit()

    # Send admin drop-out notification (non-blocking)
    try:
        class_item_full = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
        dropper_user = db.execute(
            "SELECT full_name FROM users WHERE lower(email) = lower(?)", (enrollment["participant_email"],)
        ).fetchone()
        dropper_name = dropper_user["full_name"] if dropper_user else enrollment["participant_email"]
        hours_until = (class_start - now_value).total_seconds() / 3600
        waiting = db.execute(
            """
            SELECT participant_name, participant_email
            FROM enrollments
            WHERE class_id = ? AND status = 'waiting'
            ORDER BY created_at ASC
            """,
            (enrollment["class_id"],),
        ).fetchall()
        send_drop_notification_email(
            dropper_name, enrollment["participant_email"],
            class_item_full, hours_until, waiting,
        )
    except Exception:
        pass

    if dropped_within_4_hours and enrollment["status"] == "enrolled" and charged_membership:
        flash("You were removed from the class. Because this was less than 4 hours before start, 1 membership class was consumed.", "info")
    elif dropped_within_4_hours and enrollment["status"] == "enrolled":
        flash("You were removed from the class. Late-drop membership charge could not be linked automatically for this enrollment.", "error")
    else:
        flash("You were removed from the class attendance list.", "info")
    return redirect_after_drop()


@app.post("/user/enrollments/<int:enrollment_id>/notes")
@user_required
def update_user_enrollment_notes(enrollment_id):
    db = get_db()
    notes_value = (request.form.get("user_notes") or "").strip()
    source = (request.form.get("source") or "").strip().lower()
    week_start = (request.form.get("week_start") or "").strip()
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in (
        request.headers.get("Accept") or ""
    )

    if is_write_rate_limited(f"notes:{enrollment_id}"):
        if wants_json:
            return jsonify({"ok": False, "message": "Too many note updates in a short time. Please wait a few seconds."}), 429
        flash("Too many note updates in a short time. Please wait a few seconds.", "error")
        if source == "schedule":
            if week_start:
                return redirect(url_for("schedule", week_start=week_start))
            return redirect(url_for("schedule"))
        return redirect(url_for("user_account", tab="classes"))

    def redirect_after_save():
        if source == "schedule":
            if week_start:
                return redirect(url_for("schedule", week_start=week_start))
            return redirect(url_for("schedule"))
        return redirect(url_for("user_account", tab="classes"))

    if len(notes_value) > 1200:
        if wants_json:
            return jsonify({"ok": False, "message": "Notes are too long."}), 400
        flash("Notes are too long.", "error")
        return redirect_after_save()

    enrollment = db.execute(
        """
        SELECT e.id, e.participant_email, c.start_time
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.id = ?
        """,
        (enrollment_id,),
    ).fetchone()
    if not enrollment:
        if wants_json:
            return jsonify({"ok": False, "message": "Enrollment not found."}), 404
        flash("Class enrollment not found.", "error")
        return redirect_after_save()

    if (enrollment["participant_email"] or "").lower() != (session.get("user_email") or "").lower():
        if wants_json:
            return jsonify({"ok": False, "message": "You can only update your own notes."}), 403
        flash("You can only update your own notes.", "error")
        return redirect_after_save()

    class_start = parse_class_time(enrollment["start_time"])
    if class_start < datetime.now():
        if wants_json:
            return jsonify({"ok": False, "message": "You can only edit notes for upcoming classes."}), 400
        flash("You can only edit notes for upcoming classes.", "error")
        return redirect_after_save()

    db.execute(
        "UPDATE enrollments SET user_notes = ? WHERE id = ?",
        (notes_value if notes_value else None, enrollment_id),
    )
    db.commit()

    if wants_json:
        return jsonify({"ok": True, "user_notes": notes_value})

    flash("Notes saved.", "success")
    return redirect_after_save()


@app.get("/admin/logout")
def admin_logout():
    return redirect(url_for("logout"))


@app.route("/admin", methods=["GET", "POST"])
@admin_required
def admin_dashboard():
    db = get_db()
    if request.method == "POST":
        description = request.form.get("description", "").strip()
        owners = request.form.get("owners", "").strip()
        db.execute(
            "UPDATE studio SET description = ?, owners = ? WHERE id = 1",
            (description, owners),
        )
        db.commit()
        flash("Studio information updated.", "success")
        return redirect(url_for("admin_dashboard"))

    studio = db.execute("SELECT * FROM studio WHERE id = 1").fetchone()
    announcements = get_announcements(db)
    return render_template(
        "admin_studio.html",
        studio=studio,
        announcements=announcements,
        active_admin_tab="studio",
    )


@app.post("/admin/announcements/add")
@admin_required
def admin_add_announcement():
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    if not title or not body:
        flash("Announcement title and text are required.", "error")
        return redirect(f"{url_for('admin_dashboard')}#announcements")

    db = get_db()
    next_sort_order = db.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM announcements"
    ).fetchone()[0]
    db.execute(
        "INSERT INTO announcements (title, body, sort_order, created_at) VALUES (?, ?, ?, ?)",
        (title, body, next_sort_order, datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Announcement added.", "success")
    return redirect(f"{url_for('admin_dashboard')}#announcements")


@app.post("/admin/announcements/<int:announcement_id>/edit")
@admin_required
def admin_edit_announcement(announcement_id):
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    if not title or not body:
        flash("Announcement title and text are required.", "error")
        return redirect(f"{url_for('admin_dashboard')}#announcements")

    db = get_db()
    updated_rows = db.execute(
        "UPDATE announcements SET title = ?, body = ? WHERE id = ?",
        (title, body, announcement_id),
    ).rowcount
    db.commit()
    if updated_rows:
        flash("Announcement updated.", "success")
    else:
        flash("Announcement not found.", "error")
    return redirect(f"{url_for('admin_dashboard')}#announcements")


@app.post("/admin/announcements/<int:announcement_id>/move")
@admin_required
def admin_move_announcement(announcement_id):
    direction = (request.form.get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        flash("Invalid move direction.", "error")
        return redirect(f"{url_for('admin_dashboard')}#announcements")

    db = get_db()
    announcements = db.execute(
        """
        SELECT id, sort_order, created_at
        FROM announcements
        ORDER BY sort_order DESC, datetime(created_at) DESC, id DESC
        """
    ).fetchall()
    announcement_ids = [row["id"] for row in announcements]
    if announcement_id not in announcement_ids:
        flash("Announcement not found.", "error")
        return redirect(f"{url_for('admin_dashboard')}#announcements")

    current_index = announcement_ids.index(announcement_id)
    if direction == "up":
        if current_index == 0:
            flash("Announcement is already at the top.", "info")
            return redirect(f"{url_for('admin_dashboard')}#announcements")
        swap_index = current_index - 1
    else:
        if current_index == len(announcements) - 1:
            flash("Announcement is already at the bottom.", "info")
            return redirect(f"{url_for('admin_dashboard')}#announcements")
        swap_index = current_index + 1

    current_item = announcements[current_index]
    swap_item = announcements[swap_index]
    db.execute("UPDATE announcements SET sort_order = ? WHERE id = ?", (swap_item["sort_order"], current_item["id"]))
    db.execute("UPDATE announcements SET sort_order = ? WHERE id = ?", (current_item["sort_order"], swap_item["id"]))
    db.commit()
    flash("Announcement order updated.", "success")
    return redirect(f"{url_for('admin_dashboard')}#announcements")


@app.post("/admin/announcements/<int:announcement_id>/delete")
@admin_required
def admin_delete_announcement(announcement_id):
    db = get_db()
    deleted_rows = db.execute(
        "DELETE FROM announcements WHERE id = ?",
        (announcement_id,),
    ).rowcount
    db.commit()
    if deleted_rows:
        flash("Announcement deleted.", "info")
    else:
        flash("Announcement not found.", "error")
    return redirect(f"{url_for('admin_dashboard')}#announcements")


@app.get("/admin/price-options")
@admin_required
def admin_price_options():
    db = get_db()

    expiring_soon = db.execute(
        """
        SELECT u.full_name, um.end_date, um.membership_name
        FROM user_memberships um
        JOIN users u ON u.id = um.user_id
        WHERE um.status = 'active'
          AND um.end_date IS NOT NULL
          AND date(um.end_date) >= date('now')
          AND date(um.end_date) <= date('now', '+7 days')
        ORDER BY um.end_date ASC
        """
    ).fetchall()

    recently_activated = db.execute(
        """
        SELECT u.full_name, um.created_at, um.membership_name
        FROM user_memberships um
        JOIN users u ON u.id = um.user_id
        WHERE um.status = 'active'
          AND date(um.created_at) >= date('now', '-7 days')
        ORDER BY um.created_at DESC
        """
    ).fetchall()

    membership_stats = db.execute(
        """
        SELECT membership_name, COUNT(*) AS count
        FROM user_memberships
        WHERE status = 'active'
        GROUP BY membership_name
        ORDER BY count DESC, membership_name ASC
        """
    ).fetchall()

    return render_template(
        "admin_price_options.html",
        price_options=get_price_options(),
        availability_options=PRICE_AVAILABILITY_OPTIONS,
        expiring_soon=expiring_soon,
        recently_activated=recently_activated,
        membership_stats=membership_stats,
        active_admin_tab="memberships",
    )


@app.get("/admin/pole-dictionary")
@admin_required
def admin_pole_dictionary():
    category = get_valid_pole_category(request.args.get("category", "").strip())
    edit_combo_id = request.args.get("edit_combo_id", "").strip()
    edit_transition_id = request.args.get("edit_transition_id", "").strip()
    moves_by_category = get_pole_moves_by_category()
    labels = {key: label for key, label in POLE_MOVE_CATEGORIES}
    combo_source_moves_by_category = get_combo_source_moves_by_category() if category == "combos" else {}
    combo_source_categories = [
        {"key": key, "label": labels.get(key, key)} for key in COMBO_SOURCE_CATEGORIES
    ]
    transition_source_moves_by_category = get_transition_source_moves_by_category() if category == "transitions" else {}
    transition_source_categories = [
        {"key": key, "label": labels.get(key, key)} for key in TRANSITION_SOURCE_CATEGORIES
    ]
    if category == "combos":
        moves = get_combo_details()
    elif category == "transitions":
        moves = get_transition_details()
    else:
        moves = moves_by_category.get(category, [])
    edit_combo = None
    if category == "combos" and edit_combo_id.isdigit():
        target_id = int(edit_combo_id)
        edit_combo = next((item for item in moves if item["id"] == target_id), None)
    edit_transition = None
    if category == "transitions" and edit_transition_id.isdigit():
        target_id = int(edit_transition_id)
        edit_transition = next((item for item in moves if item["id"] == target_id), None)
    pending_photo_proposals = get_pole_move_proposals(status="pending")
    images_by_move_id = get_pole_move_official_images()
    return render_template(
        "admin_pole_dictionary.html",
        active_admin_tab="pole_dictionary",
        pole_categories=get_pole_categories(),
        active_dictionary_tab=category,
        active_dictionary_label=labels.get(category, category),
        moves=moves,
        edit_combo=edit_combo,
        combo_levels=COMBO_LEVEL_OPTIONS,
        combo_source_categories=combo_source_categories,
        combo_source_moves_by_category=combo_source_moves_by_category,
        edit_transition=edit_transition,
        transition_source_categories=transition_source_categories,
        transition_source_moves_by_category=transition_source_moves_by_category,
        pending_photo_proposals=pending_photo_proposals,
        images_by_move_id=images_by_move_id,
    )


def _stats_leaderboards(db):
    top_attendees = db.execute(
        """
        SELECT COALESCE(u.full_name, e.participant_name) AS name,
               lower(e.participant_email) AS email,
               COUNT(*) AS count
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        LEFT JOIN users u ON lower(u.email) = lower(e.participant_email)
        WHERE e.status = 'enrolled' AND datetime(c.start_time) < datetime('now')
        GROUP BY lower(e.participant_email)
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    waiting_list_warriors = db.execute(
        """
        SELECT COALESCE(u.full_name, e.participant_name) AS name,
               lower(e.participant_email) AS email,
               COUNT(*) AS count
        FROM enrollments e
        LEFT JOIN users u ON lower(u.email) = lower(e.participant_email)
        WHERE e.status = 'waiting'
        GROUP BY lower(e.participant_email)
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    early_birds = db.execute(
        """
        WITH ranked AS (
            SELECT participant_email, participant_name,
                   ROW_NUMBER() OVER (PARTITION BY class_id ORDER BY created_at ASC) AS rn
            FROM enrollments
            WHERE status = 'enrolled'
        )
        SELECT COALESCE(u.full_name, r.participant_name) AS name,
               lower(r.participant_email) AS email,
               COUNT(*) AS count
        FROM ranked r
        LEFT JOIN users u ON lower(u.email) = lower(r.participant_email)
        WHERE r.rn <= 3
        GROUP BY lower(r.participant_email)
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    hard_workers = db.execute(
        """
        SELECT u.full_name AS name, u.email, COUNT(*) AS count
        FROM user_move_status ums
        JOIN users u ON u.id = ums.user_id
        WHERE ums.status = 'in_progress'
        GROUP BY ums.user_id
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    top_achievers = db.execute(
        """
        SELECT u.full_name AS name, u.email, COUNT(*) AS count
        FROM user_move_status ums
        JOIN users u ON u.id = ums.user_id
        WHERE ums.status = 'achieved'
        GROUP BY ums.user_id
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    longest_streaks = db.execute(
        """
        WITH class_order AS (
            SELECT id,
                   ROW_NUMBER() OVER (ORDER BY start_time ASC) AS rn
            FROM classes
            WHERE datetime(start_time) < datetime('now')
        ),
        user_attendances AS (
            SELECT lower(e.participant_email) AS email,
                   COALESCE(u.full_name, e.participant_name) AS name,
                   co.rn,
                   co.rn - ROW_NUMBER() OVER (
                       PARTITION BY lower(e.participant_email)
                       ORDER BY co.rn ASC
                   ) AS grp
            FROM enrollments e
            JOIN class_order co ON co.id = e.class_id
            LEFT JOIN users u ON lower(u.email) = lower(e.participant_email)
            WHERE e.status = 'enrolled'
        ),
        streaks AS (
            SELECT email, name, grp, COUNT(*) AS streak_len
            FROM user_attendances
            GROUP BY email, grp
        )
        SELECT email, name, MAX(streak_len) AS longest_streak
        FROM streaks
        GROUP BY email
        ORDER BY longest_streak DESC
        LIMIT 8
        """
    ).fetchall()
    most_achieved_moves_beginner = db.execute(
        """
        SELECT pm.name, COUNT(*) AS count
        FROM user_move_status ums
        JOIN pole_moves pm ON pm.id = ums.pole_move_id
        WHERE ums.status = 'achieved' AND pm.category = 'beginner'
        GROUP BY ums.pole_move_id
        ORDER BY count DESC
        LIMIT 10
        """
    ).fetchall()
    most_achieved_moves_intermediate = db.execute(
        """
        SELECT pm.name, COUNT(*) AS count
        FROM user_move_status ums
        JOIN pole_moves pm ON pm.id = ums.pole_move_id
        WHERE ums.status = 'achieved' AND pm.category = 'intermediate'
        GROUP BY ums.pole_move_id
        ORDER BY count DESC
        LIMIT 10
        """
    ).fetchall()
    most_achieved_moves_advanced = db.execute(
        """
        SELECT pm.name, COUNT(*) AS count
        FROM user_move_status ums
        JOIN pole_moves pm ON pm.id = ums.pole_move_id
        WHERE ums.status = 'achieved' AND pm.category = 'advanced'
        GROUP BY ums.pole_move_id
        ORDER BY count DESC
        LIMIT 10
        """
    ).fetchall()
    most_wanted_moves = db.execute(
        """
        SELECT pm.name, pm.category, COUNT(*) AS count
        FROM user_move_status ums
        JOIN pole_moves pm ON pm.id = ums.pole_move_id
        WHERE ums.status = 'wishlist'
        GROUP BY ums.pole_move_id
        ORDER BY count DESC
        LIMIT 10
        """
    ).fetchall()
    dreamers = db.execute(
        """
        SELECT u.full_name, u.email, COUNT(*) AS wishlist_count
        FROM user_move_status ums
        JOIN users u ON u.id = ums.user_id
        WHERE ums.status = 'wishlist'
        GROUP BY ums.user_id
        ORDER BY wishlist_count DESC
        LIMIT 10
        """
    ).fetchall()
    popular_moves_30d = db.execute(
        """
        SELECT pm.name, pm.category, COUNT(*) AS count
        FROM enrollment_moves em
        JOIN enrollments e ON e.id = em.enrollment_id
        JOIN classes c ON c.id = e.class_id
        JOIN pole_moves pm ON pm.id = em.pole_move_id
        WHERE datetime(c.start_time) >= datetime('now', '-30 days')
          AND datetime(c.start_time) < datetime('now')
        GROUP BY pm.id
        ORDER BY count DESC
        LIMIT 8
        """
    ).fetchall()
    return dict(
        top_attendees=top_attendees,
        waiting_list_warriors=waiting_list_warriors,
        early_birds=early_birds,
        hard_workers=hard_workers,
        top_achievers=top_achievers,
        longest_streaks=longest_streaks,
        most_achieved_moves_beginner=most_achieved_moves_beginner,
        most_achieved_moves_intermediate=most_achieved_moves_intermediate,
        most_achieved_moves_advanced=most_achieved_moves_advanced,
        most_wanted_moves=most_wanted_moves,
        dreamers=dreamers,
        popular_moves_30d=popular_moves_30d,
    )


@app.get("/stats")
@user_required
def user_stats():
    db = get_db()
    return render_template(
        "admin_stats.html",
        show_overview=False,
        show_admin_tabs=False,
        **_stats_leaderboards(db),
    )


@app.get("/admin/stats")
@admin_required
def admin_stats():
    db = get_db()

    # ── Overall numbers ──────────────────────────────────────────────────────
    total_classes_held = db.execute(
        "SELECT COUNT(*) FROM classes WHERE datetime(start_time) < datetime('now')"
    ).fetchone()[0]

    total_attendances = db.execute(
        """
        SELECT COUNT(*) FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.status = 'enrolled' AND datetime(c.start_time) < datetime('now')
        """
    ).fetchone()[0]

    total_unique_attendees = db.execute(
        """
        SELECT COUNT(DISTINCT lower(e.participant_email)) FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.status = 'enrolled' AND datetime(c.start_time) < datetime('now')
        """
    ).fetchone()[0]

    total_moves_achieved = db.execute(
        "SELECT COUNT(*) FROM user_move_status WHERE status = 'achieved'"
    ).fetchone()[0]

    return render_template(
        "admin_stats.html",
        show_overview=True,
        show_admin_tabs=True,
        total_classes_held=total_classes_held,
        total_attendances=total_attendances,
        total_unique_attendees=total_unique_attendees,
        total_moves_achieved=total_moves_achieved,
        active_admin_tab="stats",
        **_stats_leaderboards(db),
    )


@app.get("/admin/users")
@admin_required
def admin_users():
    db = get_db()
    users = db.execute(
        """
        SELECT id,
               full_name,
               email,
               role,
               membership_status,
               created_at,
               studio_start_date,
               preferred_name,
               aerial_experience,
               pronouns,
               has_injuries,
               injuries_details,
               instructor_attention_notes,
               spirit_animal,
               emotional_support_song,
               move_obsessed,
               move_humbles_weekly,
               signature_spin_energy,
               pole_alter_ego_name,
               post_class_ritual,
               pole_start_reason,
               younger_self_thoughts
        FROM users
        ORDER BY created_at DESC
        """
    ).fetchall()
    field_config = get_user_experience_fields(db)

    custom_rows = db.execute(
        """
        SELECT user_id, section, field_key, field_value
        FROM user_profile_custom_values
        """
    ).fetchall()
    custom_values_by_user = {}
    for row in custom_rows:
        user_id = row["user_id"]
        section = row["section"]
        field_key = row["field_key"]
        custom_values_by_user.setdefault(user_id, {"basic": {}, "oracol": {}})
        if section not in {"basic", "oracol"}:
            continue
        custom_values_by_user[user_id][section][field_key] = row["field_value"] or ""

    diary_rows = db.execute(
        """
        SELECT ums.user_id, ums.status, pm.name
        FROM user_move_status ums
        JOIN pole_moves pm ON pm.id = ums.pole_move_id
        ORDER BY pm.name ASC
        """
    ).fetchall()
    pole_diary_by_user = {}
    for row in diary_rows:
        status = row["status"]
        if status not in {"achieved", "in_progress", "wishlist"}:
            continue
        pole_diary_by_user.setdefault(
            row["user_id"],
            {"achieved": [], "in_progress": [], "wishlist": []},
        )[status].append(row["name"])

    membership_options = db.execute(
        """
        SELECT id, name, availability_window, classes_count
        FROM price_options
        WHERE is_membership = 1
          AND lower(name) != 'firemsn pass'
        ORDER BY sort_order ASC, id ASC
        """
    ).fetchall()

    active_membership_rows = db.execute(
        """
        SELECT id, user_id, price_option_id, membership_name, availability_window, classes_count, classes_used_offset, start_date, end_date
        FROM user_memberships
        WHERE status = 'active'
        """
    ).fetchall()
    active_membership_by_user = {row["user_id"]: row for row in active_membership_rows}
    total_members = len(users)
    total_active_memberships = len(active_membership_rows)

    classes_left_by_user = {}
    classes_left_numeric_by_user = {}
    for membership in active_membership_rows:
        user_row = next((user for user in users if user["id"] == membership["user_id"]), None)
        if not user_row:
            continue
        remaining_classes, total_classes = compute_membership_classes_left(db, user_row["email"], membership)
        classes_left_by_user[membership["user_id"]] = f"{remaining_classes}/{total_classes}"
        classes_left_numeric_by_user[membership["user_id"]] = remaining_classes

    return render_template(
        "admin_users.html",
        users=users,
        basic_fields=field_config.get("basic", []),
        oracol_fields=field_config.get("oracol", []),
        custom_values_by_user=custom_values_by_user,
        pole_diary_by_user=pole_diary_by_user,
        membership_options=membership_options,
        active_membership_by_user=active_membership_by_user,
        classes_left_by_user=classes_left_by_user,
        classes_left_numeric_by_user=classes_left_numeric_by_user,
        total_members=total_members,
        total_active_memberships=total_active_memberships,
        basic_builtin_keys=get_builtin_user_experience_keys("basic"),
        oracol_builtin_keys=get_builtin_user_experience_keys("oracol"),
        active_admin_tab="members",
    )


@app.post("/admin/users/<int:user_id>/membership/assign")
@admin_required
def admin_assign_user_membership(user_id):
    membership_option_raw = request.form.get("membership_option_id", "").strip()
    start_date_raw = request.form.get("start_date", "").strip()
    classes_left_raw = request.form.get("classes_left", "").strip()

    if not membership_option_raw.isdigit():
        flash("Please choose a membership option.", "error")
        return redirect(url_for("admin_users"))

    if not start_date_raw:
        flash("Start date is required.", "error")
        return redirect(url_for("admin_users"))

    try:
        start_date = datetime.fromisoformat(start_date_raw)
    except ValueError:
        flash("Start date must be valid.", "error")
        return redirect(url_for("admin_users"))

    membership_option_id = int(membership_option_raw)
    db = get_db()

    user = db.execute("SELECT id, email FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_users"))

    membership_option = db.execute(
        """
        SELECT id, name, availability_window, classes_count
        FROM price_options
        WHERE id = ? AND is_membership = 1
        """,
        (membership_option_id,),
    ).fetchone()
    if not membership_option:
        flash("Membership option not found.", "error")
        return redirect(url_for("admin_users"))

    classes_left = membership_option["classes_count"]
    if classes_left_raw:
        if not classes_left_raw.isdigit():
            flash("Classes left must be a number.", "error")
            return redirect(url_for("admin_users"))
        classes_left = int(classes_left_raw)
        if classes_left <= 0:
            flash("Classes left must be greater than 0.", "error")
            return redirect(url_for("admin_users"))
        if classes_left > membership_option["classes_count"]:
            flash(
                f"Classes left cannot be greater than membership total ({membership_option['classes_count']}).",
                "error",
            )
            return redirect(url_for("admin_users"))

    classes_used_offset = membership_option["classes_count"] - classes_left

    db.execute(
        """
        UPDATE user_memberships
        SET status = 'past'
        WHERE user_id = ?
          AND status = 'active'
          AND end_date IS NOT NULL
          AND date(end_date) < date('now')
        """,
        (user_id,),
    )

    existing_active = db.execute(
        "SELECT id FROM user_memberships WHERE user_id = ? AND status = 'active' LIMIT 1",
        (user_id,),
    ).fetchone()
    if existing_active:
        flash("Cannot add a new membership because the user already has an active membership.", "error")
        db.commit()
        return redirect(url_for("admin_users"))

    end_date_value = compute_membership_end_date(start_date, membership_option["availability_window"])
    if not end_date_value:
        flash("Could not calculate membership end date from availability.", "error")
        return redirect(url_for("admin_users"))

    end_date_raw = end_date_value.date().isoformat()

    db.execute(
        """
        INSERT INTO user_memberships (
            user_id,
            price_option_id,
            membership_name,
            availability_window,
            classes_count,
            classes_used_offset,
            start_date,
            end_date,
            status,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
        """,
        (
            user_id,
            membership_option["id"],
            membership_option["name"],
            membership_option["availability_window"],
            membership_option["classes_count"],
            classes_used_offset,
            start_date_raw,
            end_date_raw,
            datetime.utcnow().isoformat(),
        ),
    )
    sync_user_membership_status(db, user_id)

    # Backfill price_option_id on future enrollments that have no membership linked yet
    db.execute(
        """
        UPDATE enrollments
        SET price_option_id = ?
        WHERE price_option_id IS NULL
          AND lower(participant_email) = lower(?)
          AND class_id IN (
              SELECT id FROM classes
              WHERE datetime(start_time) >= datetime('now')
          )
        """,
        (membership_option["id"], user["email"]),
    )

    db.commit()

    flash("Active membership assigned.", "success")
    return redirect(url_for("admin_users"))


@app.post("/admin/users/<int:user_id>/membership/edit")
@admin_required
def admin_edit_user_membership(user_id):
    membership_option_raw = request.form.get("membership_option_id", "").strip()
    start_date_raw = request.form.get("start_date", "").strip()
    classes_left_raw = request.form.get("classes_left", "").strip()

    if not membership_option_raw.isdigit():
        flash("Please choose a membership option.", "error")
        return redirect(url_for("admin_users"))

    if not start_date_raw:
        flash("Start date is required.", "error")
        return redirect(url_for("admin_users"))

    try:
        start_date = datetime.fromisoformat(start_date_raw)
    except ValueError:
        flash("Start date must be valid.", "error")
        return redirect(url_for("admin_users"))

    membership_option_id = int(membership_option_raw)
    db = get_db()

    user = db.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_users"))

    active_membership = db.execute(
        """
        SELECT id
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
        ORDER BY id DESC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    if not active_membership:
        flash("User has no active membership to edit.", "error")
        return redirect(url_for("admin_users"))

    membership_option = db.execute(
        """
        SELECT id, name, availability_window, classes_count
        FROM price_options
        WHERE id = ? AND is_membership = 1
        """,
        (membership_option_id,),
    ).fetchone()
    if not membership_option:
        flash("Membership option not found.", "error")
        return redirect(url_for("admin_users"))

    classes_left = membership_option["classes_count"]
    if classes_left_raw:
        if not classes_left_raw.isdigit():
            flash("Classes left must be a number.", "error")
            return redirect(url_for("admin_users"))
        classes_left = int(classes_left_raw)
        if classes_left <= 0:
            flash("Classes left must be greater than 0.", "error")
            return redirect(url_for("admin_users"))
        if classes_left > membership_option["classes_count"]:
            flash(
                f"Classes left cannot be greater than membership total ({membership_option['classes_count']}).",
                "error",
            )
            return redirect(url_for("admin_users"))

    end_date_value = compute_membership_end_date(start_date, membership_option["availability_window"])
    if not end_date_value:
        flash("Could not calculate membership end date from availability.", "error")
        return redirect(url_for("admin_users"))

    classes_used_offset = membership_option["classes_count"] - classes_left
    end_date_raw = end_date_value.date().isoformat()

    db.execute(
        """
        UPDATE user_memberships
        SET price_option_id = ?,
            membership_name = ?,
            availability_window = ?,
            classes_count = ?,
            classes_used_offset = ?,
            start_date = ?,
            end_date = ?
        WHERE id = ?
        """,
        (
            membership_option["id"],
            membership_option["name"],
            membership_option["availability_window"],
            membership_option["classes_count"],
            classes_used_offset,
            start_date_raw,
            end_date_raw,
            active_membership["id"],
        ),
    )
    sync_user_membership_status(db, user_id)
    db.commit()

    flash("Active membership updated.", "success")
    return redirect(url_for("admin_users"))


@app.get("/admin/users/<int:user_id>/memberships")
@admin_required
def admin_user_memberships(user_id):
    db = get_db()
    user = db.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        return jsonify({"error": "User not found"}), 404
    rows = db.execute(
        """
        SELECT id, membership_name, classes_count, classes_used_offset,
               start_date, end_date, status, created_at, availability_window
        FROM user_memberships
        WHERE user_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (user_id,),
    ).fetchall()
    memberships = []
    for row in rows:
        memberships.append({
            "id": row["id"],
            "name": row["membership_name"],
            "classes_count": row["classes_count"],
            "classes_used_offset": row["classes_used_offset"],
            "classes_remaining": row["classes_count"] - row["classes_used_offset"],
            "start_date": (row["start_date"] or "")[:10],
            "end_date": (row["end_date"] or "")[:10],
            "status": row["status"],
            "created_at": (row["created_at"] or "")[:16].replace("T", " "),
            "availability_window": row["availability_window"],
        })
    return jsonify({"memberships": memberships})


@app.get("/admin/users/<int:user_id>/attendance-history")
@admin_required
def admin_user_attendance_history(user_id):
    db = get_db()
    user = db.execute("SELECT id, email FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        return jsonify({"error": "User not found"}), 404

    now_iso = datetime.utcnow().isoformat()

    rows = db.execute(
        """
        SELECT c.id AS class_id, c.title, c.start_time, c.instructor, e.status
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE lower(e.participant_email) = lower(?)
        ORDER BY c.start_time ASC
        """,
        (user["email"],),
    ).fetchall()

    past = []
    upcoming = []
    for row in rows:
        entry = {
            "title": row["title"],
            "start_time": row["start_time"].replace("T", " ")[:16] if row["start_time"] else "-",
            "instructor": row["instructor"] or "-",
            "status": row["status"],
        }
        if row["start_time"] and row["start_time"] < now_iso:
            past.append(entry)
        else:
            upcoming.append(entry)

    past.reverse()  # most recent first
    return jsonify({"past": past, "upcoming": upcoming})


@app.post("/admin/users/<int:user_id>/membership/delete")
@admin_required
def admin_delete_user_membership(user_id):
    db = get_db()
    user = db.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_users"))

    user_email = db.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
    deleted_rows = db.execute(
        "DELETE FROM user_memberships WHERE user_id = ? AND status = 'active'",
        (user_id,),
    ).rowcount
    if deleted_rows and user_email:
        db.execute(
            """
            UPDATE enrollments SET price_option_id = NULL
            WHERE lower(participant_email) = lower(?)
              AND class_id IN (
                SELECT id FROM classes WHERE datetime(start_time) >= datetime('now')
              )
            """,
            (user_email["email"],),
        )
    sync_user_membership_status(db, user_id)
    db.commit()

    if deleted_rows:
        flash("Active membership deleted.", "success")
    else:
        flash("User has no active membership to delete.", "info")
    return redirect(url_for("admin_users"))


@app.post("/admin/users/add")
@admin_required
def admin_add_user():
    full_name = request.form.get("full_name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    membership_status = request.form.get("membership_status", "").strip()

    if not full_name or not email or not password:
        flash("Name, email, and password are required.", "error")
        return redirect(url_for("admin_users"))

    if len(password) < 6:
        flash("Password must have at least 6 characters.", "error")
        return redirect(url_for("admin_users"))

    if membership_status not in {"active", "not_active"}:
        flash("Please choose a valid membership status.", "error")
        return redirect(url_for("admin_users"))

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE lower(email) = lower(?)", (email,)).fetchone()
    if existing:
        flash("A user with this email already exists.", "error")
        return redirect(url_for("admin_users"))

    db.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, membership_status, created_at)
        VALUES (?, ?, ?, 'user', ?, ?)
        """,
        (full_name, email, generate_password_hash(password), membership_status, datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("User added successfully.", "success")
    return redirect(url_for("admin_users"))


@app.post("/admin/users/<int:user_id>/promote")
@admin_required
def admin_promote_user(user_id):
    db = get_db()
    user = db.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_users"))

    if user["role"] == "admin":
        flash("User is already an admin.", "info")
        return redirect(url_for("admin_users"))

    db.execute("UPDATE users SET role = 'admin' WHERE id = ?", (user_id,))
    db.commit()
    flash("User promoted to admin.", "success")
    return redirect(url_for("admin_users"))


@app.post("/admin/users/<int:user_id>/demote")
@admin_required
def admin_demote_user(user_id):
    db = get_db()
    user = db.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_users"))

    if user["role"] != "admin":
        flash("User is not an admin.", "info")
        return redirect(url_for("admin_users"))

    if session.get("admin_user_id") == user_id:
        flash("You cannot demote your own active admin account.", "error")
        return redirect(url_for("admin_users"))

    admin_count = db.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
    if admin_count <= 1:
        flash("At least one admin account must remain.", "error")
        return redirect(url_for("admin_users"))

    db.execute("UPDATE users SET role = 'user' WHERE id = ?", (user_id,))
    db.commit()
    flash("Admin role removed.", "info")
    return redirect(url_for("admin_users"))


@app.post("/admin/users/<int:user_id>/delete")
@admin_required
def admin_delete_user(user_id):
    db = get_db()
    user = db.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_users"))

    if session.get("admin_user_id") == user_id:
        flash("You cannot delete your own active admin account.", "error")
        return redirect(url_for("admin_users"))

    if user["role"] == "admin":
        admin_count = db.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
        if admin_count <= 1:
            flash("At least one admin account must remain.", "error")
            return redirect(url_for("admin_users"))

    db.execute("DELETE FROM user_profile_custom_values WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM user_memberships WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()
    flash("User deleted.", "info")
    return redirect(url_for("admin_users"))


@app.post("/admin/pole-dictionary/add")
@admin_required
def add_pole_move():
    category = get_valid_pole_category(request.form.get("category", "").strip())

    if category == "transitions":
        db = get_db()
        try:
            move_1_id = int((request.form.get("move_1_id", "") or "").strip())
            move_2_id = int((request.form.get("move_2_id", "") or "").strip())
        except (ValueError, TypeError):
            flash("Please select both moves for the transition.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))
        if move_1_id == move_2_id:
            flash("A transition must consist of two different moves.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))
        placeholders = ",".join("?" for _ in TRANSITION_SOURCE_CATEGORIES)
        valid_moves = db.execute(
            f"SELECT id, name FROM pole_moves WHERE id IN (?, ?) AND category IN ({placeholders})",
            [move_1_id, move_2_id, *TRANSITION_SOURCE_CATEGORIES],
        ).fetchall()
        if len(valid_moves) != 2:
            flash("Both moves must be selected from beginner/intermediate/advanced.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))
        move_name_by_id = {row["id"]: row["name"] for row in valid_moves}
        transition_name = f"{move_name_by_id[move_1_id]} \u2192 {move_name_by_id[move_2_id]}"
        next_sort = db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM pole_moves WHERE category = ?",
            (category,),
        ).fetchone()[0]
        cursor = db.execute(
            "INSERT INTO pole_moves (name, category, sort_order) VALUES (?, ?, ?)",
            (transition_name, category, next_sort),
        )
        transition_id = cursor.lastrowid
        db.executemany(
            "INSERT INTO combo_move_items (combo_id, move_id, sort_order) VALUES (?, ?, ?)",
            [(transition_id, move_1_id, 0), (transition_id, move_2_id, 1)],
        )
        db.commit()
        flash("Transition added.", "success")
        return redirect(url_for("admin_pole_dictionary", category=category))

    name = request.form.get("name", "").strip()
    if not name:
        flash("Move name is required.", "error")
        return redirect(url_for("admin_pole_dictionary", category=category))

    db = get_db()
    existing_name = db.execute(
        "SELECT id FROM pole_moves WHERE lower(trim(name)) = lower(trim(?)) LIMIT 1",
        (name,),
    ).fetchone()
    if existing_name:
        flash("A move with this name already exists.", "error")
        return redirect(url_for("admin_pole_dictionary", category=category))

    if category == "combos":
        combo_level = (request.form.get("combo_level", "") or "").strip().lower()
        if combo_level not in COMBO_LEVEL_OPTIONS:
            flash("Please choose a valid combo level.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))

        try:
            unique_move_ids = parse_combo_move_ids_ordered(request.form)
        except ValueError:
            flash("Invalid combo moves selection.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))

        if not unique_move_ids:
            flash("Please choose at least one move for the combo.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))
        if len(unique_move_ids) > 20:
            flash("A combo can include at most 20 moves.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))

        placeholders = ",".join("?" for _ in unique_move_ids)
        valid_rows = db.execute(
            f"SELECT id FROM pole_moves WHERE id IN ({placeholders}) AND category IN ({','.join('?' for _ in COMBO_SOURCE_CATEGORIES)})",
            [*unique_move_ids, *COMBO_SOURCE_CATEGORIES],
        ).fetchall()
        if {row["id"] for row in valid_rows} != set(unique_move_ids):
            flash("Combo moves must be selected from beginner/intermediate/advanced/dynamic tricks.", "error")
            return redirect(url_for("admin_pole_dictionary", category=category))

        next_sort = db.execute(
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM pole_moves WHERE category = ?",
            (category,),
        ).fetchone()[0]
        cursor = db.execute(
            "INSERT INTO pole_moves (name, category, combo_level, sort_order) VALUES (?, ?, ?, ?)",
            (name, category, combo_level, next_sort),
        )
        combo_id = cursor.lastrowid
        db.executemany(
            "INSERT INTO combo_move_items (combo_id, move_id, sort_order) VALUES (?, ?, ?)",
            [(combo_id, move_id, index) for index, move_id in enumerate(unique_move_ids)],
        )
        db.commit()
        flash("Combo added.", "success")
        return redirect(url_for("admin_pole_dictionary", category=category))

    next_sort = db.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM pole_moves WHERE category = ?",
        (category,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO pole_moves (name, category, sort_order) VALUES (?, ?, ?)",
        (name, category, next_sort),
    )
    db.commit()
    flash("Pole move added.", "success")
    return redirect(url_for("admin_pole_dictionary", category=category))


@app.post("/admin/pole-dictionary/<int:move_id>/update")
@admin_required
def update_pole_move(move_id):
    category = get_valid_pole_category(request.form.get("category", "").strip())
    db = get_db()
    move = db.execute("SELECT id, category FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        flash("Move not found.", "error")
        return redirect(url_for("admin_pole_dictionary", category=category))

    if move["category"] == "transitions":
        try:
            move_1_id = int((request.form.get("move_1_id", "") or "").strip())
            move_2_id = int((request.form.get("move_2_id", "") or "").strip())
        except (ValueError, TypeError):
            flash("Please select both moves for the transition.", "error")
            return redirect(url_for("admin_pole_dictionary", category="transitions"))
        if move_1_id == move_2_id:
            flash("A transition must consist of two different moves.", "error")
            return redirect(url_for("admin_pole_dictionary", category="transitions"))
        placeholders = ",".join("?" for _ in TRANSITION_SOURCE_CATEGORIES)
        valid_moves = db.execute(
            f"SELECT id, name FROM pole_moves WHERE id IN (?, ?) AND category IN ({placeholders})",
            [move_1_id, move_2_id, *TRANSITION_SOURCE_CATEGORIES],
        ).fetchall()
        if len(valid_moves) != 2:
            flash("Both moves must be selected from beginner/intermediate/advanced.", "error")
            return redirect(url_for("admin_pole_dictionary", category="transitions"))
        move_name_by_id = {row["id"]: row["name"] for row in valid_moves}
        transition_name = f"{move_name_by_id[move_1_id]} \u2192 {move_name_by_id[move_2_id]}"
        db.execute("UPDATE pole_moves SET name = ? WHERE id = ?", (transition_name, move_id))
        db.execute("DELETE FROM combo_move_items WHERE combo_id = ?", (move_id,))
        db.executemany(
            "INSERT INTO combo_move_items (combo_id, move_id, sort_order) VALUES (?, ?, ?)",
            [(move_id, move_1_id, 0), (move_id, move_2_id, 1)],
        )
        db.commit()
        flash("Transition updated.", "success")
        return redirect(url_for("admin_pole_dictionary", category="transitions"))

    name = request.form.get("name", "").strip()
    if not name:
        flash("Move name is required.", "error")
        return redirect(url_for("admin_pole_dictionary", category=category))

    if move["category"] == "combos":
        combo_level = (request.form.get("combo_level", "") or "").strip().lower()
        if combo_level not in COMBO_LEVEL_OPTIONS:
            flash("Please choose a valid combo level.", "error")
            return redirect(url_for("admin_pole_dictionary", category="combos"))

        try:
            unique_move_ids = parse_combo_move_ids_ordered(request.form)
        except ValueError:
            flash("Invalid combo moves selection.", "error")
            return redirect(url_for("admin_pole_dictionary", category="combos"))

        if not unique_move_ids:
            flash("Please choose at least one move for the combo.", "error")
            return redirect(url_for("admin_pole_dictionary", category="combos"))
        if len(unique_move_ids) > 20:
            flash("A combo can include at most 20 moves.", "error")
            return redirect(url_for("admin_pole_dictionary", category="combos"))

        placeholders = ",".join("?" for _ in unique_move_ids)
        valid_rows = db.execute(
            f"SELECT id FROM pole_moves WHERE id IN ({placeholders}) AND category IN ({','.join('?' for _ in COMBO_SOURCE_CATEGORIES)})",
            [*unique_move_ids, *COMBO_SOURCE_CATEGORIES],
        ).fetchall()
        if {row["id"] for row in valid_rows} != set(unique_move_ids):
            flash("Combo moves must be selected from beginner/intermediate/advanced/dynamic tricks.", "error")
            return redirect(url_for("admin_pole_dictionary", category="combos"))

        db.execute("UPDATE pole_moves SET name = ?, combo_level = ? WHERE id = ?", (name, combo_level, move_id))
        db.execute("DELETE FROM combo_move_items WHERE combo_id = ?", (move_id,))
        db.executemany(
            "INSERT INTO combo_move_items (combo_id, move_id, sort_order) VALUES (?, ?, ?)",
            [(move_id, source_move_id, index) for index, source_move_id in enumerate(unique_move_ids)],
        )
        db.commit()
        flash("Combo updated.", "success")
        return redirect(url_for("admin_pole_dictionary", category="combos"))

    db.execute("UPDATE pole_moves SET name = ? WHERE id = ?", (name, move_id))
    db.commit()
    flash("Pole move updated.", "success")
    return redirect(url_for("admin_pole_dictionary", category=category))


@app.post("/admin/pole-dictionary/<int:move_id>/delete")
@admin_required
def delete_pole_move(move_id):
    category = get_valid_pole_category(request.form.get("category", "").strip())
    db = get_db()
    move = db.execute("SELECT id, category FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        flash("Move not found.", "error")
        return redirect(url_for("admin_pole_dictionary", category=category))

    if move["category"] in ("combos", "transitions"):
        db.execute("DELETE FROM combo_move_items WHERE combo_id = ?", (move_id,))

    db.execute("DELETE FROM combo_move_items WHERE move_id = ?", (move_id,))
    db.execute("DELETE FROM enrollment_moves WHERE pole_move_id = ?", (move_id,))
    db.execute("DELETE FROM pole_moves WHERE id = ?", (move_id,))
    db.commit()
    flash("Pole move deleted.", "info")
    return redirect(url_for("admin_pole_dictionary", category=category))


@app.get("/admin/classes")
@admin_required
def admin_classes():
    classes = get_schedule_rows()
    upcoming_classes = [class_item for class_item in classes if not class_item["is_past"]]
    past_classes = sorted(
        [class_item for class_item in classes if class_item["is_past"]],
        key=lambda class_item: parse_class_time(class_item["start_time"]),
        reverse=True,
    )

    past_class_months = []
    seen_month_keys = set()
    for class_item in past_classes:
        class_start = parse_class_time(class_item["start_time"])
        month_key = class_start.strftime("%Y-%m")
        if month_key in seen_month_keys:
            continue
        seen_month_keys.add(month_key)
        past_class_months.append({"key": month_key, "label": class_start.strftime("%B %Y")})

    selected_past_month = (request.args.get("past_month") or "all").strip()
    valid_month_keys = {item["key"] for item in past_class_months}
    if selected_past_month != "all" and selected_past_month not in valid_month_keys:
        selected_past_month = "all"

    selected_past_month_label = "All months"
    if selected_past_month != "all":
        selected_past_month_label = next(
            (
                item["label"]
                for item in past_class_months
                if item["key"] == selected_past_month
            ),
            "Selected month",
        )
        past_classes = [
            class_item
            for class_item in past_classes
            if parse_class_time(class_item["start_time"]).strftime("%Y-%m") == selected_past_month
        ]

    return render_template(
        "admin_classes.html",
        upcoming_classes=upcoming_classes,
        past_classes=past_classes,
        past_class_months=past_class_months,
        selected_past_month=selected_past_month,
        selected_past_month_label=selected_past_month_label,
        active_admin_tab="classes",
    )


@app.get("/admin/class-planning")
@admin_required
def admin_class_planning():
    classes = get_schedule_rows()
    upcoming_classes = [class_item for class_item in classes if not class_item["is_past"]]
    return render_template(
        "admin_class_planning.html",
        upcoming_classes=upcoming_classes,
        active_admin_tab="classes",
        active_admin_subtab="class_planning",
    )


@app.get("/admin/class-calculator")
@admin_required
def admin_class_calculator():
    db = get_db()
    classes = get_schedule_rows()
    class_total_rows = db.execute(
        """
        SELECT class_id,
               COALESCE(SUM(CASE WHEN paid_today = 1 THEN COALESCE(price_ron, 0) ELSE 0 END), 0) AS class_total
        FROM enrollments
        GROUP BY class_id
        """
    ).fetchall()
    class_totals_by_id = {row["class_id"]: row["class_total"] or 0 for row in class_total_rows}

    for class_item in classes:
        class_item["class_total"] = class_totals_by_id.get(class_item["id"], 0)

    upcoming_classes = [class_item for class_item in classes if not class_item["is_past"]]
    past_classes = [class_item for class_item in classes if class_item["is_past"]]
    return render_template(
        "admin_class_calculator.html",
        upcoming_classes=upcoming_classes,
        past_classes=past_classes,
        active_admin_tab="classes",
        active_admin_subtab="class_calculator",
    )


@app.get("/admin/classes/<int:class_id>/calculator")
@admin_required
def admin_class_calculator_detail(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_class_calculator"))

    enrollments_view = get_enrollments_with_moves(class_id)
    price_options = get_price_options()
    class_total = sum((person["price_ron"] or 0) for person in enrollments_view if person.get("paid_today"))

    participant_emails = {
        (person["participant_email"] or "").strip().lower()
        for person in enrollments_view
        if person.get("participant_email")
        and not (
            person["participant_email"].startswith("manual+")
            and person["participant_email"].endswith("@local")
        )
    }
    membership_by_email = {}
    if participant_emails:
        placeholders = ",".join("?" for _ in participant_emails)
        membership_rows = db.execute(
            f"SELECT lower(email) AS email_key, membership_status FROM users WHERE lower(email) IN ({placeholders})",
            list(participant_emails),
        ).fetchall()
        membership_by_email = {row["email_key"]: row["membership_status"] for row in membership_rows}

    for person in enrollments_view:
        email = (person.get("participant_email") or "").strip().lower()
        if email.startswith("manual+") and email.endswith("@local"):
            person["membership_status_display"] = "guest"
        else:
            membership = membership_by_email.get(email)
            if membership == "active":
                person["membership_status_display"] = "active"
            elif membership == "not_active":
                person["membership_status_display"] = "not active"
            else:
                person["membership_status_display"] = "-"

    return render_template(
        "class_calculator.html",
        class_item=class_item,
        enrollments=enrollments_view,
        price_options=price_options,
        class_total=class_total,
        active_admin_tab="classes",
        active_admin_subtab="class_calculator",
    )


@app.get("/admin/classes/<int:class_id>/plan")
@admin_required
def admin_plan_class(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_class_planning"))

    if is_class_in_past(class_item):
        flash("Past classes cannot be planned.", "error")
        return redirect(url_for("admin_class_planning"))

    enrollments = get_enrollments_with_moves(class_id)
    participant_emails = {
        (person.get("participant_email") or "").strip().lower()
        for person in enrollments
        if person.get("participant_email")
        and not (
            person["participant_email"].startswith("manual+")
            and person["participant_email"].endswith("@local")
        )
    }

    user_id_by_email = {}
    if participant_emails:
        placeholders = ",".join("?" for _ in participant_emails)
        user_rows = db.execute(
            f"SELECT id, lower(email) AS email_key FROM users WHERE lower(email) IN ({placeholders})",
            list(participant_emails),
        ).fetchall()
        user_id_by_email = {row["email_key"]: row["id"] for row in user_rows}

    diary_by_user_id = {}
    if user_id_by_email:
        user_ids = list(user_id_by_email.values())
        placeholders = ",".join("?" for _ in user_ids)
        diary_rows = db.execute(
            f"""
            SELECT ums.user_id, ums.status, pm.name
            FROM user_move_status ums
            JOIN pole_moves pm ON pm.id = ums.pole_move_id
            WHERE ums.user_id IN ({placeholders})
            ORDER BY pm.name ASC
            """,
            user_ids,
        ).fetchall()

        for row in diary_rows:
            diary_by_user_id.setdefault(
                row["user_id"],
                {"achieved": [], "in_progress": [], "wishlist": []},
            )[row["status"]].append(row["name"])

    for person in enrollments:
        email_key = (person.get("participant_email") or "").strip().lower()
        user_id = user_id_by_email.get(email_key)
        person["pole_diary"] = diary_by_user_id.get(
            user_id,
            {"achieved": [], "in_progress": [], "wishlist": []},
        )

    return render_template(
        "class_planning.html",
        class_item=class_item,
        enrollments=enrollments,
        pole_categories=get_pole_categories(),
        pole_moves_by_category=get_pole_moves_by_category(),
        active_admin_tab="classes",
        active_admin_subtab="class_planning",
    )


@app.post("/admin/classes/<int:class_id>/plan/notes")
@admin_required
def update_class_planning_notes(class_id):
    notes = request.form.get("planning_notes", "").strip()
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_class_planning"))

    if is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(url_for("admin_class_planning"))

    db.execute("UPDATE classes SET planning_notes = ? WHERE id = ?", (notes if notes else None, class_id))
    db.commit()
    flash("Class notes updated.", "success")
    return redirect(url_for("admin_plan_class", class_id=class_id))


@app.post("/admin/price-options/add")
@admin_required
def add_price_option():
    name = request.form.get("name", "").strip()
    label = request.form.get("label", "").strip()
    amount_raw = request.form.get("amount_ron", "").strip()
    classes_count_raw = request.form.get("classes_count", "").strip()
    availability_window = get_valid_price_availability(request.form.get("availability_window", ""))
    is_membership = request.form.get("is_membership") == "on"

    if not name:
        flash("Membership name is required.", "error")
        return redirect(url_for("admin_price_options"))

    if not label:
        flash("Membership description is required.", "error")
        return redirect(url_for("admin_price_options"))

    try:
        amount_ron = int(amount_raw)
        if amount_ron < 0:
            raise ValueError
    except ValueError:
        flash("Price option amount must be a non-negative integer.", "error")
        return redirect(url_for("admin_price_options"))

    try:
        classes_count = int(classes_count_raw)
        if classes_count <= 0:
            raise ValueError
    except ValueError:
        flash("Number of classes must be a positive integer.", "error")
        return redirect(url_for("admin_price_options"))

    if not availability_window:
        flash("Please choose a valid availability window.", "error")
        return redirect(url_for("admin_price_options"))

    db = get_db()
    next_sort = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM price_options").fetchone()[0]
    db.execute(
        """
        INSERT INTO price_options (
            name,
            label,
            amount_ron,
            classes_count,
            availability_window,
            is_membership,
            sort_order
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            name,
            label,
            amount_ron,
            classes_count,
            availability_window,
            1 if is_membership else 0,
            next_sort,
        ),
    )
    db.commit()
    flash("Price option added.", "success")
    return redirect(url_for("admin_price_options"))


@app.post("/admin/price-options/<int:option_id>/update")
@admin_required
def update_price_option(option_id):
    name = request.form.get("name", "").strip()
    label = request.form.get("label", "").strip()
    amount_raw = request.form.get("amount_ron", "").strip()
    classes_count_raw = request.form.get("classes_count", "").strip()
    availability_window = get_valid_price_availability(request.form.get("availability_window", ""))
    is_membership = request.form.get("is_membership") == "on"

    if not name:
        flash("Membership name is required.", "error")
        return redirect(url_for("admin_price_options"))

    if not label:
        flash("Membership description is required.", "error")
        return redirect(url_for("admin_price_options"))

    try:
        amount_ron = int(amount_raw)
        if amount_ron < 0:
            raise ValueError
    except ValueError:
        flash("Price option amount must be a non-negative integer.", "error")
        return redirect(url_for("admin_price_options"))

    try:
        classes_count = int(classes_count_raw)
        if classes_count <= 0:
            raise ValueError
    except ValueError:
        flash("Number of classes must be a positive integer.", "error")
        return redirect(url_for("admin_price_options"))

    if not availability_window:
        flash("Please choose a valid availability window.", "error")
        return redirect(url_for("admin_price_options"))

    db = get_db()
    existing = db.execute("SELECT id FROM price_options WHERE id = ?", (option_id,)).fetchone()
    if not existing:
        flash("Price option not found.", "error")
        return redirect(url_for("admin_price_options"))

    db.execute(
        """
        UPDATE price_options
        SET name = ?,
            label = ?,
            amount_ron = ?,
            classes_count = ?,
            availability_window = ?,
            is_membership = ?
        WHERE id = ?
        """,
        (
            name,
            label,
            amount_ron,
            classes_count,
            availability_window,
            1 if is_membership else 0,
            option_id,
        ),
    )
    db.commit()
    flash("Price option updated.", "success")
    return redirect(url_for("admin_price_options"))


@app.post("/admin/price-options/<int:option_id>/delete")
@admin_required
def delete_price_option(option_id):
    db = get_db()
    existing = db.execute("SELECT id FROM price_options WHERE id = ?", (option_id,)).fetchone()
    if not existing:
        flash("Price option not found.", "error")
        return redirect(url_for("admin_price_options"))

    db.execute("UPDATE enrollments SET price_option_id = NULL WHERE price_option_id = ?", (option_id,))
    db.execute("DELETE FROM price_options WHERE id = ?", (option_id,))
    db.commit()
    flash("Price option deleted.", "info")
    return redirect(url_for("admin_price_options"))


@app.route("/admin/classes/new", methods=["GET", "POST"])
@admin_required
def admin_new_class():
    if request.method == "POST":
        return save_class()
    return render_template(
        "class_form.html",
        title="Add Class",
        class_item=None,
        class_type_options=CLASS_TYPE_OPTIONS,
        class_level_options=CLASS_LEVEL_OPTIONS,
        active_admin_tab="classes",
    )


@app.route("/admin/classes/<int:class_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_class(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_classes"))

    if is_class_in_past(class_item):
        flash("Past classes cannot be edited.", "error")
        return redirect(url_for("admin_classes"))

    if request.method == "POST":
        return save_class(class_id)

    return render_template(
        "class_form.html",
        title="Edit Class",
        class_item=class_item,
        class_type_options=CLASS_TYPE_OPTIONS,
        class_level_options=CLASS_LEVEL_OPTIONS,
        active_admin_tab="classes",
    )


@app.post("/admin/classes/<int:class_id>/delete")
@admin_required
def admin_delete_class(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_classes"))

    if is_class_in_past(class_item):
        flash("Past classes cannot be deleted.", "error")
        return redirect(url_for("admin_classes"))

    enrollment_ids = db.execute("SELECT id FROM enrollments WHERE class_id = ?", (class_id,)).fetchall()
    if enrollment_ids:
        placeholders = ",".join("?" for _ in enrollment_ids)
        db.execute(
            f"DELETE FROM enrollment_moves WHERE enrollment_id IN ({placeholders})",
            [row["id"] for row in enrollment_ids],
        )

    db.execute("DELETE FROM enrollments WHERE class_id = ?", (class_id,))
    db.execute("DELETE FROM classes WHERE id = ?", (class_id,))
    db.commit()
    flash("Class deleted.", "info")
    return redirect(url_for("admin_classes"))


@app.get("/admin/classes/<int:class_id>/attendance")
@admin_required
def admin_attendance(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_dashboard"))

    enrollments_view = get_enrollments_with_moves(class_id)

    # For enrollments missing price_option_id, fall back to the user's current active membership
    emails_missing = [
        p["participant_email"] for p in enrollments_view if not p.get("price_option_id")
    ]
    if emails_missing:
        placeholders = ",".join("?" for _ in emails_missing)
        fallback_rows = db.execute(
            f"""
            SELECT lower(u.email) AS email, um.price_option_id
            FROM users u
            JOIN user_memberships um ON um.user_id = u.id
            WHERE um.status = 'active'
              AND lower(u.email) IN ({placeholders})
            ORDER BY um.id DESC
            """,
            [e.lower() for e in emails_missing],
        ).fetchall()
        fallback_map = {}
        for row in fallback_rows:
            if row["email"] not in fallback_map:
                fallback_map[row["email"]] = row["price_option_id"]
        for person in enrollments_view:
            if not person.get("price_option_id"):
                person["price_option_id"] = fallback_map.get(
                    (person["participant_email"] or "").lower()
                )

    available_users = db.execute(
        """
        SELECT u.id, u.full_name, u.email, u.membership_status
        FROM users u
        WHERE u.role = 'user'
          AND lower(u.email) NOT IN (
            SELECT lower(e.participant_email)
            FROM enrollments e
            WHERE e.class_id = ?
          )
        ORDER BY u.full_name ASC, u.email ASC
        """,
        (class_id,),
    ).fetchall()
    class_total = sum((person["price_ron"] or 0) for person in enrollments_view)
    is_past_class = is_class_in_past(class_item)
    price_options_by_id = {option["id"]: dict(option) for option in get_price_options()}

    # Build membership name + classes-left info for each enrolled person
    membership_info_by_email = {}
    emails_with_membership = [
        (person["participant_email"] or "").lower()
        for person in enrollments_view
        if person.get("price_option_id")
    ]
    if emails_with_membership:
        placeholders2 = ",".join("?" for _ in emails_with_membership)
        membership_rows = db.execute(
            f"""
            SELECT lower(u.email) AS email, um.id, um.price_option_id,
                   um.start_date, um.end_date, um.classes_used_offset,
                   po.name AS membership_name, po.classes_count
            FROM users u
            JOIN user_memberships um ON um.user_id = u.id
            JOIN price_options po ON po.id = um.price_option_id
            WHERE um.status = 'active'
              AND lower(u.email) IN ({placeholders2})
            ORDER BY um.id DESC
            """,
            emails_with_membership,
        ).fetchall()
        seen = set()
        for row in membership_rows:
            email = row["email"]
            if email in seen:
                continue
            seen.add(email)
            remaining, _ = compute_membership_classes_left(db, email, row)
            membership_info_by_email[email] = {
                "name": row["membership_name"],
                "classes_left": remaining,
            }
    return render_template(
        "class_attendance.html",
        class_item=class_item,
        enrollments=enrollments_view,
        available_users=available_users,
        price_options_by_id=price_options_by_id,
        membership_info_by_email=membership_info_by_email,
        class_total=class_total,
        is_past_class=is_past_class,
        active_admin_tab="classes",
    )


@app.post("/admin/classes/<int:class_id>/participants/add")
@admin_required
def admin_add_participant(class_id):
    add_mode = request.form.get("add_mode", "existing").strip()
    existing_user_id_raw = request.form.get("existing_user_id", "").strip()
    participant_name = request.form.get("participant_name", "").strip()

    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_classes"))

    if is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(url_for("admin_attendance", class_id=class_id))

    enrolled_count = db.execute(
        "SELECT COUNT(*) FROM enrollments WHERE class_id = ? AND status = 'enrolled'",
        (class_id,),
    ).fetchone()[0]
    status = "enrolled" if enrolled_count < class_item["capacity"] else "waiting"

    if add_mode == "existing":
        if not existing_user_id_raw:
            flash("Please choose an existing user.", "error")
            return redirect(url_for("admin_attendance", class_id=class_id))

        try:
            existing_user_id = int(existing_user_id_raw)
        except ValueError:
            flash("Invalid user selection.", "error")
            return redirect(url_for("admin_attendance", class_id=class_id))

        user = db.execute(
            "SELECT id, full_name, email FROM users WHERE id = ? AND role = 'user'",
            (existing_user_id,),
        ).fetchone()
        if not user:
            flash("Selected user not found.", "error")
            return redirect(url_for("admin_attendance", class_id=class_id))

        duplicate_user = db.execute(
            "SELECT id FROM enrollments WHERE class_id = ? AND participant_email = ? COLLATE NOCASE",
            (class_id, user["email"]),
        ).fetchone()
        if duplicate_user:
            flash("This user is already in the attendance list.", "info")
            return redirect(url_for("admin_attendance", class_id=class_id))

        participant_name = user["full_name"]
        participant_email = user["email"]

        # Look up user's active membership to pre-fill price_option_id on the enrollment
        active_membership = db.execute(
            """
            SELECT price_option_id FROM user_memberships
            WHERE user_id = ? AND status = 'active'
            ORDER BY id DESC LIMIT 1
            """,
            (existing_user_id,),
        ).fetchone()
        membership_price_option_id = active_membership["price_option_id"] if active_membership else None
    else:
        if not participant_name:
            flash("Participant name is required.", "error")
            return redirect(url_for("admin_attendance", class_id=class_id))

        duplicate_name = db.execute(
            "SELECT id FROM enrollments WHERE class_id = ? AND lower(participant_name) = lower(?)",
            (class_id, participant_name),
        ).fetchone()
        if duplicate_name:
            flash("A participant with this name is already in the attendance list.", "info")
            return redirect(url_for("admin_attendance", class_id=class_id))

        participant_email = generate_manual_participant_email(class_id, participant_name)
        membership_price_option_id = None

    db.execute(
        """
        INSERT INTO enrollments (class_id, participant_name, participant_email, status, created_at, price_option_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (class_id, participant_name, participant_email, status, datetime.utcnow().isoformat(), membership_price_option_id),
    )
    db.commit()

    if status == "enrolled":
        flash("Participant added to attendance.", "success")
    else:
        flash("Class is full. Participant added to waiting list.", "info")
    return redirect(url_for("admin_attendance", class_id=class_id))


@app.post("/admin/enrollment/<int:enrollment_id>/price")
@admin_required
def update_enrollment_price(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT id, class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(url_for("admin_dashboard"))

    source = request.form.get("source", "attendance").strip()

    def _redirect_target():
        if source == "calculator":
            return redirect(url_for("admin_class_calculator_detail", class_id=enrollment["class_id"]))
        return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))

    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
    if source != "calculator" and class_item and is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return _redirect_target()

    price_option_id_raw = request.form.get("price_option_id", "").strip()
    paid_today = 1 if request.form.get("paid_today") == "on" else 0

    if not price_option_id_raw or price_option_id_raw == "none":
        price_option_id = None
        price_ron = 0
        price_kind = "none"
    else:
        try:
            price_option_id = int(price_option_id_raw)
        except ValueError:
            flash("Invalid price option.", "error")
            return _redirect_target()

        selected = db.execute(
            "SELECT id, amount_ron FROM price_options WHERE id = ?",
            (price_option_id,),
        ).fetchone()
        if not selected:
            flash("Selected price option no longer exists.", "error")
            return _redirect_target()

        price_ron = selected["amount_ron"]
        price_kind = f"option:{selected['id']}"

    db.execute(
        "UPDATE enrollments SET price_ron = ?, price_kind = ?, price_option_id = ?, paid_today = ? WHERE id = ?",
        (price_ron, price_kind, price_option_id, paid_today, enrollment_id),
    )
    db.commit()
    flash("Price updated.", "success")
    return _redirect_target()


@app.post("/admin/enrollment/<int:enrollment_id>/moves")
@admin_required
def update_enrollment_moves(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT id, class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(url_for("admin_classes"))

    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
    if class_item and is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))

    source = request.form.get("source", "attendance").strip()
    move_ids_raw = request.form.getlist("move_ids")
    move_ids = []
    for move_id_raw in move_ids_raw:
        try:
            move_ids.append(int(move_id_raw))
        except ValueError:
            flash("Invalid move selection.", "error")
            if source == "plan":
                return redirect(url_for("admin_plan_class", class_id=enrollment["class_id"]))
            return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))

    if move_ids:
        placeholders = ",".join("?" for _ in move_ids)
        valid_rows = db.execute(
            f"SELECT id, name FROM pole_moves WHERE id IN ({placeholders})",
            move_ids,
        ).fetchall()
        valid_ids = {row["id"] for row in valid_rows}
        if valid_ids != set(move_ids):
            flash("One or more selected moves are invalid.", "error")
            if source == "plan":
                return redirect(url_for("admin_plan_class", class_id=enrollment["class_id"]))
            return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))
    else:
        valid_rows = []

    db.execute("DELETE FROM enrollment_moves WHERE enrollment_id = ?", (enrollment_id,))
    if move_ids:
        db.executemany(
            "INSERT INTO enrollment_moves (enrollment_id, pole_move_id) VALUES (?, ?)",
            [(enrollment_id, move_id) for move_id in move_ids],
        )

    assigned_moves_text = ", ".join(row["name"] for row in sorted(valid_rows, key=lambda row: row["name"]))
    db.execute(
        "UPDATE enrollments SET moves_notes = ? WHERE id = ?",
        (assigned_moves_text if assigned_moves_text else None, enrollment_id),
    )
    db.commit()
    flash("Moves updated.", "success")
    if source == "plan":
        return redirect(url_for("admin_plan_class", class_id=enrollment["class_id"]))
    return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))


@app.post("/admin/enrollment/<int:enrollment_id>/admin-notes")
@admin_required
def update_enrollment_admin_notes(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT id, class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(url_for("admin_classes"))

    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
    if class_item and is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))

    notes = (request.form.get("admin_notes") or request.form.get("user_notes") or "").strip()
    db.execute(
        "UPDATE enrollments SET admin_notes = ? WHERE id = ?",
        (notes if notes else None, enrollment_id),
    )
    db.commit()
    flash("Admin notes updated.", "success")
    return redirect(url_for("admin_plan_class", class_id=enrollment["class_id"]))


@app.post("/admin/enrollment/<int:enrollment_id>/user-notes")
@admin_required
def update_enrollment_user_notes(enrollment_id):
    return update_enrollment_admin_notes(enrollment_id)


@app.post("/admin/enrollment/<int:enrollment_id>/promote")
@admin_required
def promote_waiting(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT * FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment or enrollment["status"] != "waiting":
        flash("Waiting list participant not found.", "error")
        return redirect(url_for("admin_dashboard"))

    class_id = enrollment["class_id"]
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if class_item and is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(url_for("admin_attendance", class_id=class_id))

    enrolled_count = db.execute(
        "SELECT COUNT(*) FROM enrollments WHERE class_id = ? AND status = 'enrolled'",
        (class_id,),
    ).fetchone()[0]

    if enrolled_count >= class_item["capacity"]:
        flash("No free spots available in this class.", "error")
        return redirect(url_for("admin_attendance", class_id=class_id))

    # If the enrollment is missing a price_option_id (e.g. person joined waiting list
    # while not logged in), fill it in from their active membership so the class counts
    # against their remaining classes.
    if not enrollment["price_option_id"]:
        user_row = db.execute(
            "SELECT u.id FROM users u WHERE lower(u.email) = lower(?) AND u.role = 'user'",
            (enrollment["participant_email"],),
        ).fetchone()
        if user_row:
            active_membership = db.execute(
                "SELECT price_option_id FROM user_memberships WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
                (user_row["id"],),
            ).fetchone()
            if active_membership:
                db.execute(
                    "UPDATE enrollments SET status = 'enrolled', price_option_id = ? WHERE id = ?",
                    (active_membership["price_option_id"], enrollment_id),
                )
                db.commit()
                flash("Participant moved from waiting list to enrolled.", "success")
                return redirect(url_for("admin_attendance", class_id=class_id))

    db.execute("UPDATE enrollments SET status = 'enrolled' WHERE id = ?", (enrollment_id,))
    db.commit()
    flash("Participant moved from waiting list to enrolled.", "success")
    return redirect(url_for("admin_attendance", class_id=class_id))


@app.post("/admin/enrollment/<int:enrollment_id>/delete")
@admin_required
def delete_enrollment(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(url_for("admin_dashboard"))

    class_id = enrollment["class_id"]
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if class_item and is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(url_for("admin_attendance", class_id=class_id))

    db.execute("DELETE FROM enrollment_moves WHERE enrollment_id = ?", (enrollment_id,))
    db.execute("DELETE FROM enrollments WHERE id = ?", (enrollment_id,))
    db.commit()
    flash("Participant removed from attendance list.", "info")
    return redirect(url_for("admin_attendance", class_id=class_id))


def save_class(class_id=None):
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    instructor = request.form.get("instructor", "").strip()
    start_time = request.form.get("start_time", "").strip()
    capacity_raw = request.form.get("capacity", "").strip()
    enrollment_status = get_valid_class_enrollment_status(request.form.get("enrollment_status", "open"))
    class_type = get_valid_class_type(request.form.get("class_type", ""))
    class_level = get_valid_class_level(request.form.get("class_level", ""))

    if not all([title, instructor, start_time, capacity_raw]):
        flash("Title, instructor, start time and capacity are required.", "error")
        return redirect(request.url)

    try:
        capacity = int(capacity_raw)
        if capacity <= 0:
            raise ValueError
        datetime.fromisoformat(start_time)
    except ValueError:
        flash("Please provide a valid date/time and positive capacity.", "error")
        return redirect(request.url)

    db = get_db()
    previous_status = None
    existing_class = None
    if class_id is not None:
        existing_class = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
        if not existing_class:
            flash("Class not found.", "error")
            return redirect(url_for("admin_classes"))
        previous_status = existing_class["enrollment_status"]

    if class_id is None:
        db.execute(
            """
            INSERT INTO classes (title, description, instructor, start_time, capacity, enrollment_status, class_type, class_level)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, description or "", instructor, start_time, capacity, enrollment_status, class_type, class_level),
        )
        flash("Class created.", "success")
    else:
        db.execute(
            """
            UPDATE classes
            SET title = ?, description = ?, instructor = ?, start_time = ?, capacity = ?, enrollment_status = ?, class_type = ?, class_level = ?
            WHERE id = ?
            """,
            (title, description or "", instructor, start_time, capacity, enrollment_status, class_type, class_level, class_id),
        )
        flash("Class updated.", "success")

    db.commit()

    if class_id is not None and previous_status == "closed" and enrollment_status == "open":
        class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
        pending_notifications = db.execute(
            "SELECT id, participant_name, participant_email FROM class_open_notifications WHERE class_id = ? AND notified_at IS NULL",
            (class_id,),
        ).fetchall()
        sent_count = 0
        for row in pending_notifications:
            sent, _reason = send_class_open_notification_email(
                row["participant_name"],
                row["participant_email"],
                class_item,
            )
            if sent:
                db.execute(
                    "UPDATE class_open_notifications SET notified_at = ? WHERE id = ?",
                    (datetime.utcnow().isoformat(), row["id"]),
                )
                sent_count += 1
        if pending_notifications:
            if sent_count > 0:
                flash(f"Sent {sent_count} class-open notification email(s).", "success")
            if sent_count < len(pending_notifications):
                flash(
                    "Some notification emails were not sent. Configure SMTP settings in app environment.",
                    "error",
                )
            db.commit()

    return redirect(url_for("admin_classes"))


if __name__ == "__main__":
    app.run(debug=True)
