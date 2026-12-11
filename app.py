import calendar
import os
import json
import re
import shutil
import sqlite3
import smtplib
import threading
import time
import uuid
from datetime import date as _date, datetime, timedelta
from urllib.parse import urlparse
from email.message import EmailMessage
from functools import wraps
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

from flask import Flask, abort, flash, g, has_app_context, has_request_context, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from wrapped_stats import SAMPLE_VARIANTS, get_wrapped_stats, period_info, sample_wrapped_stats, summary_highlights
from wrapped_vibe import get_vibe

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PRICE_OPTIONS = [
    ("First Class", "First class", 50, 1, "3 weeks", 1),
    ("One Class", "One class", 80, 1, "5 weeks", 2),
    ("Membership", "Membership class", 75, 1, "9 weeks", 3),
]
REQUIRED_MEMBERSHIP_OPTIONS = []
PRICE_AVAILABILITY_OPTIONS = ["1 day", "3 weeks", "5 weeks", "9 weeks", "13 weeks"]
DEAL_AVAILABILITY_OPTIONS = ["1 day", "3 days", "1 week", "2 weeks", "1 month", "Open ended"]
DEFAULT_PRICE_AVAILABILITY = "5 weeks"
CLASS_ENROLLMENT_STATUSES = ["open", "closed"]
CLASS_TYPE_OPTIONS = ["Pole Sport", "Open Training"]
CLASS_LEVEL_OPTIONS = ["beginner", "high beginner", "intermediate", "high intermediate", "all levels"]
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
MOVE_PHOTO_PROPOSAL_STATUSES = ["pending", "approved", "rejected"]
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_MOVE_IMAGE_SIZE_BYTES = 6 * 1024 * 1024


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


def resolve_upload_root():
    configured = os.getenv("STUDIO_UPLOADS_PATH", "").strip()
    if configured:
        os.makedirs(configured, exist_ok=True)
        return configured

    configured_db_path = os.getenv("STUDIO_DB_PATH", "").strip()
    if configured_db_path:
        configured_db_dir = os.path.dirname(configured_db_path)
        if configured_db_dir:
            upload_root = os.path.join(configured_db_dir, "pole_move_uploads")
            os.makedirs(upload_root, exist_ok=True)
            return upload_root

    if os.getenv("WEBSITE_SITE_NAME"):
        upload_root = "/home/data/pole_move_uploads"
    else:
        upload_root = os.path.join(BASE_DIR, "uploads", "pole_move_uploads")
    os.makedirs(upload_root, exist_ok=True)
    return upload_root


UPLOAD_ROOT = resolve_upload_root()
MOVE_UPLOAD_DIR = os.path.join(UPLOAD_ROOT, "moves")
PROPOSAL_UPLOAD_DIR = os.path.join(UPLOAD_ROOT, "proposals")
os.makedirs(MOVE_UPLOAD_DIR, exist_ok=True)
os.makedirs(PROPOSAL_UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY", "dev-secret-change-me")
app.config["MAX_CONTENT_LENGTH"] = MAX_MOVE_IMAGE_SIZE_BYTES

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


def _allow_instructor_role(db):
    """Older databases only accept the roles user and admin. Relax that rule so members can be made instructors.

    Uses SQLite's documented in-place way of loosening a CHECK constraint: no table copy and no data change.
    """
    row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
    old_rule = "CHECK (role IN ('user', 'admin'))"
    if not row or old_rule not in (row["sql"] or ""):
        return
    try:
        db.commit()
        version = db.execute("PRAGMA schema_version").fetchone()[0]
        db.execute("PRAGMA writable_schema = ON")
        db.execute(
            "UPDATE sqlite_master SET sql = replace(sql, ?, ?) WHERE type='table' AND name='users'",
            (old_rule, "CHECK (role IN ('user', 'admin', 'instructor'))"),
        )
        db.execute(f"PRAGMA schema_version = {int(version) + 1}")
        db.execute("PRAGMA writable_schema = OFF")
        db.commit()
    except sqlite3.Error:
        # Another worker got there first, or this SQLite build blocks schema edits; leave the table as it is.
        try:
            db.execute("PRAGMA writable_schema = OFF")
        except sqlite3.Error:
            pass


def init_db():
    db = get_db()
    # Member photos used to be "proposals"; the table is renamed before the schema script runs.
    _old_photos = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='move_photo_proposals'").fetchone()
    _new_photos = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='move_photos'").fetchone()
    if _old_photos and not _new_photos:
        try:
            db.execute("ALTER TABLE move_photo_proposals RENAME TO move_photos")
            db.commit()
        except sqlite3.OperationalError:
            # Another worker renamed it first.
            pass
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

        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            device TEXT NOT NULL DEFAULT 'other',
            created_at TEXT NOT NULL,
            last_success_at TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS push_preferences (
            user_id INTEGER PRIMARY KEY,
            requests INTEGER NOT NULL DEFAULT 1,
            spots INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notification_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            direction TEXT NOT NULL,
            channel TEXT NOT NULL,
            recipient_name TEXT,
            recipient_email TEXT,
            title TEXT NOT NULL,
            body TEXT,
            status TEXT NOT NULL DEFAULT 'sent'
        );

        CREATE TABLE IF NOT EXISTS announcements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS class_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            level TEXT NOT NULL DEFAULT 'All levels',
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            capacity INTEGER NOT NULL DEFAULT 10,
            note TEXT,
            is_popular INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS deals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            valid_until TEXT,
            availability_window TEXT,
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
            official_image_path TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0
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
            status TEXT NOT NULL CHECK (status IN ('achieved', 'in_progress', 'wishlist', 'both_sides')),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, pole_move_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id)
        );

        CREATE TABLE IF NOT EXISTS user_move_likes (
            user_id INTEGER NOT NULL,
            pole_move_id INTEGER NOT NULL,
            reaction TEXT NOT NULL DEFAULT 'like',
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, pole_move_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id)
        );

        CREATE TABLE IF NOT EXISTS studio_blocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            note TEXT,
            created_by_user_id INTEGER,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS studio_enquiries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT,
            purpose TEXT,
            preferred_date TEXT,
            people INTEGER,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'handled')),
            created_at TEXT NOT NULL,
            handled_at TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS move_photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pole_move_id INTEGER NOT NULL,
            user_id INTEGER,
            proposer_name TEXT,
            proposer_email TEXT,
            image_path TEXT NOT NULL,
            note TEXT,
            shared_with_others INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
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
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'past', 'inactive')),
            category TEXT NOT NULL DEFAULT 'pole_sport',
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (price_option_id) REFERENCES price_options(id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memberships_one_active
        ON user_memberships(user_id, category)
        WHERE status = 'active';

        CREATE TABLE IF NOT EXISTS bingo_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS revenue_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL,
            participant_label TEXT NOT NULL,
            amount_ron REAL NOT NULL DEFAULT 0,
            entry_type TEXT NOT NULL DEFAULT 'class',
            note TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (class_id) REFERENCES classes(id)
        );

        CREATE TABLE IF NOT EXISTS piggy_month_adjustments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            month TEXT NOT NULL,
            adj_type TEXT NOT NULL DEFAULT 'expense',
            label TEXT NOT NULL,
            amount_ron REAL NOT NULL DEFAULT 0,
            note TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS home_promo_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tag TEXT NOT NULL DEFAULT 'CHECKOUT',
            title TEXT NOT NULL,
            body TEXT,
            cta_label TEXT,
            cta_url TEXT,
            accent_color TEXT NOT NULL DEFAULT '#6b1f4a',
            sort_order INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS user_bingo_cards (
            user_id INTEGER NOT NULL,
            bingo_item_id INTEGER NOT NULL,
            position INTEGER NOT NULL,
            assigned_at TEXT NOT NULL,
            PRIMARY KEY (user_id, position),
            UNIQUE (user_id, bingo_item_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (bingo_item_id) REFERENCES bingo_items(id)
        );

        CREATE TABLE IF NOT EXISTS user_bingo_checked (
            user_id INTEGER NOT NULL,
            bingo_item_id INTEGER NOT NULL,
            checked_at TEXT NOT NULL,
            PRIMARY KEY (user_id, bingo_item_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (bingo_item_id) REFERENCES bingo_items(id)
        );

        CREATE TABLE IF NOT EXISTS bingo_resets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            month_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE INDEX IF NOT EXISTS idx_bingo_resets_user_month ON bingo_resets (user_id, month_key);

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
    # Rebuild user_memberships if the CHECK constraint doesn't allow 'inactive' status yet
    _um_row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='user_memberships'"
    ).fetchone()
    if _um_row and "'inactive'" not in (_um_row["sql"] or ""):
        db.executescript("""
            CREATE TABLE user_memberships_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                price_option_id INTEGER,
                membership_name TEXT NOT NULL,
                availability_window TEXT NOT NULL,
                classes_count INTEGER NOT NULL CHECK (classes_count > 0),
                classes_used_offset INTEGER NOT NULL DEFAULT 0,
                expiry_reminder_sent INTEGER NOT NULL DEFAULT 0,
                start_date TEXT,
                end_date TEXT,
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'past', 'inactive')),
                category TEXT NOT NULL DEFAULT 'pole_sport',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id),
                FOREIGN KEY (price_option_id) REFERENCES price_options(id)
            );
            INSERT INTO user_memberships_new
                SELECT id, user_id, price_option_id, membership_name, availability_window,
                       classes_count,
                       COALESCE(classes_used_offset, 0),
                       COALESCE(expiry_reminder_sent, 0),
                       start_date, end_date, status, 'pole_sport', created_at
                FROM user_memberships;
            DROP TABLE user_memberships;
            ALTER TABLE user_memberships_new RENAME TO user_memberships;
            CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memberships_one_active
                ON user_memberships(user_id, category) WHERE status = 'active';
        """)
    # Add category column if missing (upgrade from pre-category schema)
    _um_cols = {c["name"] for c in db.execute("PRAGMA table_info(user_memberships)").fetchall()}
    if "category" not in _um_cols:
        db.execute("ALTER TABLE user_memberships ADD COLUMN category TEXT DEFAULT 'pole_sport'")
        db.execute("UPDATE user_memberships SET category = 'pole_sport' WHERE category IS NULL")
        # Backfill from price_options.plan_category where possible
        db.execute(
            """
            UPDATE user_memberships
            SET category = (
                SELECT COALESCE(po.plan_category, 'pole_sport')
                FROM price_options po
                WHERE po.id = user_memberships.price_option_id
            )
            WHERE price_option_id IS NOT NULL
            """
        )
        # Fix the unique index to be per-(user_id, category)
        db.execute("DROP INDEX IF EXISTS idx_user_memberships_one_active")
        db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_user_memberships_one_active
            ON user_memberships(user_id, category) WHERE status = 'active'
            """
        )
    # Migrate: allow 'inactive' status (was only 'active'/'past')
    db.execute("UPDATE user_memberships SET status = 'inactive' WHERE status NOT IN ('active', 'past', 'inactive')")
    # Migrate legacy 2-value membership categories to class-type "lane" names so a
    # user can hold one active membership per lane (Pole sport / Open training /
    # Spinning Pole). Idempotent — safe to run on every startup.
    db.execute("UPDATE user_memberships SET category = 'Pole sport' WHERE lower(category) = 'pole_sport'")
    db.execute("UPDATE user_memberships SET category = 'Open training' WHERE lower(category) = 'open_training'")
    # Auto-expire active memberships whose end_date has already passed
    db.execute(
        """
        UPDATE user_memberships SET status = 'past'
        WHERE status = 'active'
          AND end_date IS NOT NULL
          AND date(end_date) < date('now')
        """
    )
    # Sync users.membership_status for any that just expired
    for row in db.execute(
        """SELECT DISTINCT user_id FROM user_memberships
           WHERE status IN ('past','inactive')"""
    ).fetchall():
        sync_user_membership_status(db, row["user_id"])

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
    if "enrollment_opens_at" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN enrollment_opens_at TEXT")
    if "class_type" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN class_type TEXT NOT NULL DEFAULT 'Pole tricks & Flows'")
    if "class_level" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN class_level TEXT NOT NULL DEFAULT 'all levels'")

    deal_columns = {column["name"] for column in db.execute("PRAGMA table_info(deals)").fetchall()}
    if "availability_window" not in deal_columns:
        db.execute("ALTER TABLE deals ADD COLUMN availability_window TEXT")
    class_status_placeholders = ",".join("?" for _ in CLASS_ENROLLMENT_STATUSES)
    db.execute(
        f"UPDATE classes SET enrollment_status = 'open' WHERE enrollment_status IS NULL OR enrollment_status NOT IN ({class_status_placeholders})",
        CLASS_ENROLLMENT_STATUSES,
    )
    # Reset only truly NULL class_type values — do NOT reset valid custom types stored in class_types table
    db.execute(
        "UPDATE classes SET class_type = ? WHERE class_type IS NULL",
        [CLASS_TYPE_OPTIONS[0]],
    )
    # One-time rename: map old hardcoded class_type values to new DB-driven class type names
    db.execute("UPDATE classes SET class_type = 'Pole Sport' WHERE class_type IN ('Pole tricks & Flows', 'Pole tricks &amp; Flows')")
    db.execute("UPDATE classes SET class_type = 'Open Training' WHERE class_type = 'Open training'")
    # Add is_event to classes (marks one-time events vs recurring schedule classes)
    if "is_event" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN is_event INTEGER NOT NULL DEFAULT 0")
    if "event_fee" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN event_fee REAL")
    if "availability_notified_at" not in class_columns:
        db.execute("ALTER TABLE classes ADD COLUMN availability_notified_at TEXT")

    # Add is_event column to class_types if missing
    ct_cols = {col["name"] for col in db.execute("PRAGMA table_info(class_types)").fetchall()}
    if "is_event" not in ct_cols:
        db.execute("ALTER TABLE class_types ADD COLUMN is_event INTEGER NOT NULL DEFAULT 0")
    if "slots" not in ct_cols:
        db.execute("ALTER TABLE class_types ADD COLUMN slots TEXT")
    if "instructors" not in ct_cols:
        db.execute("ALTER TABLE class_types ADD COLUMN instructors TEXT")

    # Studio terms stored in DB so admin can edit them
    db.execute("""
        CREATE TABLE IF NOT EXISTS studio_terms (
            kind TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            text TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    # Seed from hardcoded defaults if not already present
    for kind, meta in TERMS_KINDS.items():
        existing = db.execute("SELECT 1 FROM studio_terms WHERE kind = ?", (kind,)).fetchone()
        if not existing:
            db.execute(
                "INSERT INTO studio_terms (kind, label, text, updated_at) VALUES (?, ?, ?, ?)",
                (kind, meta["label"], TERMS_TEXT.get(kind, ""), datetime.utcnow().isoformat()),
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
    if "plan_category" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN plan_category TEXT NOT NULL DEFAULT 'pole_sport'")
    if "plan_categories" not in price_columns:
        db.execute("ALTER TABLE price_options ADD COLUMN plan_categories TEXT")

    # revenue_entries: add plan_label column if missing
    re_cols = {c["name"] for c in db.execute("PRAGMA table_info(revenue_entries)").fetchall()}
    if "plan_label" not in re_cols:
        db.execute("ALTER TABLE revenue_entries ADD COLUMN plan_label TEXT")

    # studio: add tagline column if missing
    studio_cols = {c["name"] for c in db.execute("PRAGMA table_info(studio)").fetchall()}
    if "tagline" not in studio_cols:
        db.execute("ALTER TABLE studio ADD COLUMN tagline TEXT NOT NULL DEFAULT ''")
    if "team_bio" not in studio_cols:
        db.execute("ALTER TABLE studio ADD COLUMN team_bio TEXT NOT NULL DEFAULT ''")

    # class_types table (created in schema; just ensure it exists for older DBs)
    db.execute("""
        CREATE TABLE IF NOT EXISTS class_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            level TEXT NOT NULL DEFAULT 'All levels',
            duration_minutes INTEGER NOT NULL DEFAULT 90,
            capacity INTEGER NOT NULL DEFAULT 10,
            note TEXT,
            is_popular INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0
        )
    """)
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

    move_cols = {col["name"] for col in db.execute("PRAGMA table_info(pole_moves)").fetchall()}
    if "description" not in move_cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN description TEXT")
    if "image_fit" not in move_cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN image_fit TEXT NOT NULL DEFAULT 'cover'")
    if "image_position" not in move_cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN image_position TEXT NOT NULL DEFAULT 'center'")
    if "image_scale" not in move_cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN image_scale INTEGER NOT NULL DEFAULT 100")

    combo_item_columns = {column["name"] for column in db.execute("PRAGMA table_info(combo_move_items)").fetchall()}
    if "sort_order" not in combo_item_columns:
        db.execute("ALTER TABLE combo_move_items ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")

    # Add price column to open_training_requests for bookings (table may not exist in older prod DBs)
    otr_table_exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='open_training_requests'"
    ).fetchone()
    if otr_table_exists:
        otr_columns = {col["name"] for col in db.execute("PRAGMA table_info(open_training_requests)").fetchall()}
        if "price_ron" not in otr_columns:
            db.execute("ALTER TABLE open_training_requests ADD COLUMN price_ron REAL")
        if "guest_count" not in otr_columns:
            db.execute("ALTER TABLE open_training_requests ADD COLUMN guest_count INTEGER NOT NULL DEFAULT 0")
        if "guest_names" not in otr_columns:
            db.execute("ALTER TABLE open_training_requests ADD COLUMN guest_names TEXT")
        if "is_open" not in otr_columns:
            db.execute("ALTER TABLE open_training_requests ADD COLUMN is_open INTEGER NOT NULL DEFAULT 0")

    # Migrate default class duration from 60 → 90 minutes
    classes_cols = {col["name"] for col in db.execute("PRAGMA table_info(classes)").fetchall()}
    if "duration_minutes" not in classes_cols:
        db.execute("ALTER TABLE classes ADD COLUMN duration_minutes INTEGER NOT NULL DEFAULT 90")
    db.execute("UPDATE classes SET duration_minutes = 90 WHERE duration_minutes IS NULL OR duration_minutes = 60")
    class_type_cols = {col["name"] for col in db.execute("PRAGMA table_info(class_types)").fetchall()}
    if "default_duration_minutes" in class_type_cols:
        db.execute("UPDATE class_types SET default_duration_minutes = 90 WHERE default_duration_minutes = 60 OR default_duration_minutes IS NULL")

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
    if "date_of_birth" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN date_of_birth TEXT")
    if "gender" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN gender TEXT")
    if "pole_start_date" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN pole_start_date TEXT")
    if "class_terms_accepted_at" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN class_terms_accepted_at TEXT")
    if "pt_terms_accepted_at" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN pt_terms_accepted_at TEXT")
    if "notifications_opt_in" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN notifications_opt_in INTEGER NOT NULL DEFAULT 0")
    if "device_notifications_opt_in" not in user_columns:
        db.execute("ALTER TABLE users ADD COLUMN device_notifications_opt_in INTEGER NOT NULL DEFAULT 0")
        # Anyone who already registered a device keeps receiving alerts there.
        db.execute("UPDATE users SET device_notifications_opt_in = 1 WHERE id IN (SELECT user_id FROM push_subscriptions)")

    db.execute("""
        CREATE TABLE IF NOT EXISTS instructor_gallery (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            image_path TEXT NOT NULL,
            caption TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS instructor_class_types (
            instructor_user_id INTEGER NOT NULL,
            class_type_name TEXT NOT NULL,
            PRIMARY KEY (instructor_user_id, class_type_name),
            FOREIGN KEY (instructor_user_id) REFERENCES users(id)
        )
    """)

    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS user_bingo_state (
            user_id INTEGER NOT NULL,
            square_index INTEGER NOT NULL,
            is_completed INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1)),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, square_index),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS open_training_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requester_user_id INTEGER NOT NULL,
            start_time TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
            notes TEXT,
            price_ron REAL,
            guest_count INTEGER NOT NULL DEFAULT 0,
            guest_names TEXT,
            is_open INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            decided_at TEXT,
            decided_by_user_id INTEGER,
            approved_class_id INTEGER,
            FOREIGN KEY (requester_user_id) REFERENCES users(id),
            FOREIGN KEY (decided_by_user_id) REFERENCES users(id),
            FOREIGN KEY (approved_class_id) REFERENCES classes(id)
        );

        CREATE TABLE IF NOT EXISTS open_training_request_participants (
            request_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            PRIMARY KEY (request_id, user_id),
            FOREIGN KEY (request_id) REFERENCES open_training_requests(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS community_celebrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS community_celebration_likes (
            celebration_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (celebration_id, user_id),
            FOREIGN KEY (celebration_id) REFERENCES community_celebrations(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS community_wins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS community_win_likes (
            win_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (win_id, user_id),
            FOREIGN KEY (win_id) REFERENCES community_wins(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS community_buddy_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            level TEXT NOT NULL,
            looking_for TEXT NOT NULL,
            availability TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS community_event_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            preferred_date TEXT,
            preferred_time TEXT,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'reviewed', 'rejected')),
            created_at TEXT NOT NULL,
            decided_at TEXT,
            decided_by_user_id INTEGER,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (decided_by_user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS class_catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            level TEXT,
            class_type TEXT,
            default_duration_minutes INTEGER,
            default_capacity INTEGER,
            color_tone TEXT,
            is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        """
    )

    _allow_instructor_role(db)

    user_extra_columns = {column["name"] for column in db.execute("PRAGMA table_info(users)").fetchall()}
    if "bio" not in user_extra_columns:
        db.execute("ALTER TABLE users ADD COLUMN bio TEXT")
    if "specialty" not in user_extra_columns:
        db.execute("ALTER TABLE users ADD COLUMN specialty TEXT")
    if "instructor_photo_path" not in user_extra_columns:
        db.execute("ALTER TABLE users ADD COLUMN instructor_photo_path TEXT")
    db.execute("UPDATE users SET role = 'user' WHERE role IS NULL OR role NOT IN ('user', 'admin', 'instructor')")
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

    # Photos from before sharing existed: only approved ones were public
    _photo_cols = {c["name"] for c in db.execute("PRAGMA table_info(move_photos)").fetchall()}
    if "shared_with_others" not in _photo_cols:
        db.execute("ALTER TABLE move_photos ADD COLUMN shared_with_others INTEGER DEFAULT 0")
        db.execute("UPDATE move_photos SET shared_with_others = 0 WHERE shared_with_others IS NULL")
        db.execute("UPDATE move_photos SET shared_with_others = 1 WHERE status = 'approved'")

    # Add reaction column to user_move_likes if missing
    _like_cols = {c["name"] for c in db.execute("PRAGMA table_info(user_move_likes)").fetchall()}
    if "reaction" not in _like_cols:
        db.execute("ALTER TABLE user_move_likes ADD COLUMN reaction TEXT NOT NULL DEFAULT 'like'")

    # "Both sides" was offered in the UI but rejected by the table's CHECK: rebuild the table to allow it
    _ums = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='user_move_status'").fetchone()
    if _ums and "both_sides" not in _ums[0]:
        try:
            db.executescript(
                """
                ALTER TABLE user_move_status RENAME TO user_move_status_old;
                CREATE TABLE user_move_status (
                    user_id INTEGER NOT NULL,
                    pole_move_id INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('achieved', 'in_progress', 'wishlist', 'both_sides')),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, pole_move_id),
                    FOREIGN KEY (user_id) REFERENCES users(id),
                    FOREIGN KEY (pole_move_id) REFERENCES pole_moves(id)
                );
                INSERT INTO user_move_status SELECT user_id, pole_move_id, status, updated_at FROM user_move_status_old;
                DROP TABLE user_move_status_old;
                """
            )
        except sqlite3.OperationalError:
            # Another worker rebuilt it first.
            pass

    # Reactions are likes only now: keep loves as likes, drop nopes
    db.execute("DELETE FROM user_move_likes WHERE reaction = 'nope'")
    db.execute("UPDATE user_move_likes SET reaction = 'like' WHERE reaction = 'love'")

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


def admin_or_instructor_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if session.get("role") not in {"admin", "instructor"}:
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapper


def user_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if not session.get("user_id") or session.get("role") not in {"user", "instructor"}:
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)

    return wrapper


def instructor_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if session.get("role") == "admin":
            return redirect(url_for("admin_dashboard"))
        if not session.get("user_id") or session.get("role") != "instructor":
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


def get_studio_tzinfo():
    """The studio's tzinfo (same setting as get_current_time), or None if unavailable."""
    timezone_name = (os.getenv("APP_TIMEZONE") or "Europe/Bucharest").strip() or "Europe/Bucharest"
    if ZoneInfo is not None:
        try:
            return ZoneInfo(timezone_name)
        except Exception:
            pass
    return None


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
    if not 2000 <= parsed.year <= 2100:
        return get_week_start_for_date(get_current_time().date())
    return get_week_start_for_date(parsed)


def is_safe_local_path(value):
    return bool(value) and value.isprintable() and value.startswith("/") and not value.startswith("//") and "\\" not in value


def schedule_redirect_response():
    next_raw = (request.form.get("next") or request.args.get("next") or "").strip()
    if is_safe_local_path(next_raw):
        return redirect(next_raw)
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


def get_schedule_rows(include_private=False):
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
    # Auto-open classes whose enrollment_opens_at has passed (stored as UTC)
    # Clear enrollment_opens_at after opening so re-closing works correctly
    now_utc_iso = datetime.utcnow().isoformat()
    db.execute(
        """UPDATE classes SET enrollment_status = 'open', enrollment_opens_at = NULL
           WHERE enrollment_status = 'closed'
             AND enrollment_opens_at IS NOT NULL
             AND enrollment_opens_at <= ?""",
        (now_utc_iso,),
    )
    db.commit()
    # Re-fetch rows after the update so is_open reflects the new status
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
    for row in rows:
        enrolled = row["enrolled_count"] or 0
        waiting = row["waiting_count"] or 0
        spots_left = max(row["capacity"] - enrolled, 0)
        # Compute "opens in X" label for closed classes with a scheduled open time
        opens_in_label = ""
        opens_at = row["enrollment_opens_at"] if "enrollment_opens_at" in row.keys() else None
        if row["enrollment_status"] == "closed" and opens_at:
            try:
                opens_dt = datetime.fromisoformat(opens_at)
                delta = opens_dt - datetime.utcnow()
                total_secs = int(delta.total_seconds())
                if total_secs > 0:
                    if total_secs < 3600:
                        opens_in_label = f"opens in {total_secs // 60} min"
                    elif total_secs < 86400:
                        hours = total_secs // 3600
                        opens_in_label = f"opens in {hours} hr{'s' if hours != 1 else ''}"
                    else:
                        days = total_secs // 86400
                        opens_in_label = f"opens in {days} day{'s' if days != 1 else ''}"
            except (ValueError, TypeError):
                pass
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
                "opens_in_label": opens_in_label,
            }
        )
    return schedule if include_private else _without_private_open_trainings(db, schedule)


def _is_open_training_row(item):
    return (
        (item.get("class_type") or "").strip().lower() == "open training"
        or (item.get("title") or "").strip().lower() == "open training"
        or (item.get("instructor") or "").strip().lower() == "open training"
    )


def _without_private_open_trainings(db, schedule):
    """Closed open trainings are not listed for members who are not part of them.

    That is every closed member-requested training, and any closed open training an admin made, unless it is
    set to open at a later time (then members still see when it opens).
    """
    # Instructors browse the schedule as members; only admins see every open training here.
    if not has_request_context() or session.get("role") == "admin":
        return schedule
    private_ids = {
        row["approved_class_id"]
        for row in db.execute(
            "SELECT approved_class_id FROM open_training_requests WHERE is_open = 0 AND approved_class_id IS NOT NULL"
        ).fetchall()
    }
    private_ids |= {
        item["id"] for item in schedule
        if _is_open_training_row(item) and item["enrollment_status"] == "closed" and not item.get("enrollment_opens_at")
    }
    if not private_ids:
        return schedule
    own_ids = set()
    email = (session.get("user_email") or "").strip()
    if email:
        own_ids = {
            row["class_id"]
            for row in db.execute(
                "SELECT class_id FROM enrollments WHERE participant_email = ? COLLATE NOCASE", (email,)
            ).fetchall()
        }
    return [item for item in schedule if item["id"] not in private_ids or item["id"] in own_ids]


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


def get_deals(db, only_active=False):
    """Return all admin-created deals/offers (posts shown on Vertical Deals)."""
    query = """
        SELECT id, title, body, valid_until, availability_window, sort_order, created_at
        FROM deals
        ORDER BY sort_order DESC, datetime(created_at) DESC, id DESC
    """
    rows = db.execute(query).fetchall()
    today_iso = datetime.utcnow().date().isoformat()
    deals = []
    for row in rows:
        item = dict(row)
        created_at_value = item.get("created_at")
        if created_at_value:
            try:
                item["created_label"] = datetime.fromisoformat(created_at_value).strftime("%d %b %Y")
            except ValueError:
                item["created_label"] = created_at_value
        else:
            item["created_label"] = ""

        valid_until = (item.get("valid_until") or "").strip() or None
        item["valid_until"] = valid_until
        item["is_expired"] = bool(valid_until and valid_until < today_iso)

        if only_active and item["is_expired"]:
            continue
        deals.append(item)
    return deals


def get_valid_class_enrollment_status(value):
    candidate = (value or "").strip().lower()
    if candidate in CLASS_ENROLLMENT_STATUSES:
        return candidate
    return "open"


def get_valid_class_type(value):
    candidate = (value or "").strip()
    # Accept any non-empty string (db-driven types); fall back to first option if blank
    if candidate:
        return candidate
    return CLASS_TYPE_OPTIONS[0]


def get_valid_class_level(value):
    candidate = (value or "").strip().lower()
    if candidate in CLASS_LEVEL_OPTIONS:
        return candidate
    return CLASS_LEVEL_OPTIONS[-1]


def log_notification(direction, channel, title, body, recipient_name="", recipient_email="", status="sent"):
    """Record one notification for the admin Notifications page. direction: 'admin' (received) or 'member' (sent)."""
    if not has_app_context():
        return
    try:
        db = get_db()
        db.execute(
            """
            INSERT INTO notification_log (created_at, direction, channel, recipient_name, recipient_email, title, body, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                get_current_time().isoformat(timespec="seconds"),
                direction,
                channel,
                (recipient_name or "")[:120],
                (recipient_email or "")[:200],
                (title or "")[:200],
                (body or "")[:1000],
                status,
            ),
        )
        db.commit()
    except sqlite3.Error:
        pass


def _log_email(message, status):
    try:
        to_email = (message["To"] or "").strip()
        db = get_db() if has_app_context() else None
        if db is None:
            return
        person = db.execute(
            "SELECT full_name, role FROM users WHERE lower(email) = ? ORDER BY id LIMIT 1", (to_email.lower(),)
        ).fetchone()
        admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
        is_admin = (person is not None and person["role"] == "admin") or (admin_email and to_email.lower() == admin_email)
        part = message.get_body(preferencelist=("plain",))
        body = part.get_content() if part is not None else ""
        log_notification(
            "admin" if is_admin else "member", "email", message["Subject"] or "(no subject)", body,
            person["full_name"] if person else "", to_email, status,
        )
    except Exception:
        pass


def _smtp_send(message):
    """Send an EmailMessage using configured SMTP settings. Returns silently on failure."""
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port_raw = os.getenv("SMTP_PORT", "587").strip()
    smtp_user = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user).strip()
    if not smtp_host or not smtp_from:
        _log_email(message, "not_configured")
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
        _log_email(message, "failed")
        return
    _log_email(message, "sent")


SPOTS_NOTIFY_COOLDOWN_MINUTES = 120


def smtp_is_configured():
    return bool(
        os.getenv("SMTP_HOST", "").strip()
        and (os.getenv("SMTP_FROM") or os.getenv("SMTP_USERNAME") or "").strip()
    )


def class_spots_left(db, class_item):
    enrolled = db.execute(
        "SELECT COUNT(*) FROM enrollments WHERE class_id = ? AND status = 'enrolled'",
        (class_item["id"],),
    ).fetchone()[0]
    return max(0, (class_item["capacity"] or 0) - enrolled)


def spots_notify_cooldown_minutes_left(class_item):
    last_raw = class_item["availability_notified_at"]
    if not last_raw:
        return 0
    try:
        last = datetime.fromisoformat(last_raw)
    except ValueError:
        return 0
    elapsed = (get_current_time() - last).total_seconds() / 60
    return max(0, int(SPOTS_NOTIFY_COOLDOWN_MINUTES - elapsed + 0.999))


def send_spots_left_email(name, email, class_item, spots_left):
    """Manual staff announcement that a class still has free spots (not gated by the member switch)."""
    if not email:
        return
    when = parse_class_time(class_item["start_time"]).strftime("%A, %d %b at %H:%M")
    spots_label = f"{spots_left} spot{'s' if spots_left != 1 else ''}"
    message = EmailMessage()
    message["Subject"] = f"Spots left: {class_item['title']}"
    message["To"] = email
    message.set_content(
        f"Hi {name or 'there'},\n\n"
        f"There are still {spots_label} left in '{class_item['title']}' ({when}).\n"
        f"Instructor: {class_item['instructor']}\n\n"
        "Open the schedule page to join before it fills up.\n\n"
        "See you at the studio!"
    )
    _smtp_send(message)


def student_notifications_enabled():
    """Member-facing notifications (emails and push) are OFF unless switched on.

    The switch on the admin Notifications page wins; until it has been used, STUDENT_NOTIFICATIONS=on decides.
    The admin account is never affected: its own emails and push keep working.
    """
    if has_app_context():
        try:
            row = get_db().execute("SELECT value FROM app_settings WHERE key = 'member_notifications'").fetchone()
            if row:
                return row["value"] == "on"
        except sqlite3.Error:
            pass
    return os.getenv("STUDENT_NOTIFICATIONS", "off").strip().lower() in {"1", "true", "yes", "on"}


WRAPPED_DEFAULT_START = _date(2026, 7, 1)
WRAPPED_DEFAULT_END = _date(2026, 12, 31)
WRAPPED_MAX_MONTHS = 12


def wrapped_enabled():
    """Seasonal Vertical Wrapped (banner on the You page and the /wrapped page).

    The switch on Studio > Vertical Wrapped wins; until it has been used, VERTICAL_WRAPPED=on/true/yes/1
    in the environment decides. Both are OFF by default: nothing is shown to students until an admin
    turns it on, production included. Always evaluated on the server.
    """
    if has_app_context():
        try:
            row = get_db().execute("SELECT value FROM app_settings WHERE key = 'wrapped_enabled'").fetchone()
            if row:
                return row["value"] == "on"
        except sqlite3.Error:
            pass
    return os.getenv("VERTICAL_WRAPPED", "off").strip().lower() in {"1", "true", "yes", "on"}


def parse_wrapped_range(start_raw, end_raw):
    """(start, end, error) from two ISO date strings. error is None when the range is usable."""
    try:
        start = _date.fromisoformat((start_raw or "").strip())
        end = _date.fromisoformat((end_raw or "").strip())
    except ValueError:
        return None, None, "Enter the start and end dates as real dates."
    if not (2020 <= start.year <= 2100 and 2020 <= end.year <= 2100):
        return None, None, "Dates must be between 2020 and 2100."
    if end < start:
        return None, None, "The end date can't be before the start date."
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    if months > WRAPPED_MAX_MONTHS:
        return None, None, f"The recap can span at most {WRAPPED_MAX_MONTHS} calendar months."
    return start, end, None


def get_wrapped_range(db=None):
    """The recap's (start, end) dates: the saved range, or July 1 to Dec 31, 2026 until one is saved."""
    db = db or get_db()
    saved = {
        row["key"]: row["value"]
        for row in db.execute("SELECT key, value FROM app_settings WHERE key IN ('wrapped_start', 'wrapped_end')")
    }
    start, end, error = parse_wrapped_range(saved.get("wrapped_start"), saved.get("wrapped_end"))
    if error:
        return WRAPPED_DEFAULT_START, WRAPPED_DEFAULT_END
    return start, end


def _member_notification_row(db, user_id=None, email=None):
    """The account's role and notification choices, or None when there is no such account."""
    columns = "role, notifications_opt_in, device_notifications_opt_in"
    if user_id is not None:
        return db.execute(f"SELECT {columns} FROM users WHERE id = ?", (user_id,)).fetchone()
    cleaned = (email or "").strip().lower()
    if not cleaned:
        return None
    return db.execute(f"SELECT {columns} FROM users WHERE lower(email) = ? ORDER BY id LIMIT 1", (cleaned,)).fetchone()


def member_accepts_notifications(db, user_id=None, email=None):
    """True when this person may be sent member notifications by email or on a device.

    Admins always. Members only after they switch on email or device notifications in their account.
    An email with no account at all (a guest's own "tell me when it opens" sign-up) is allowed.
    """
    if user_id is None and not (email or "").strip():
        return False
    row = _member_notification_row(db, user_id=user_id, email=email)
    if not row:
        return user_id is None
    return row["role"] == "admin" or bool(row["notifications_opt_in"]) or bool(row["device_notifications_opt_in"])


def member_wants_email(db, user_id=None, email=None):
    """True when a member notification may go by email: email notifications are on and device notifications are off.

    Device notifications replace email, so a member who has them on never gets an email. Admins and guests
    with no account are not affected.
    """
    row = _member_notification_row(db, user_id=user_id, email=email)
    if not row:
        return user_id is None and bool((email or "").strip())
    if row["role"] == "admin":
        return True
    return bool(row["notifications_opt_in"]) and not row["device_notifications_opt_in"]


def member_email_allowed(email):
    """Gate for every email to a member: the studio switch must be on and the member must want email."""
    return student_notifications_enabled() and member_wants_email(get_db(), email=email)


def send_last_class_used_email(user_name, user_email, membership_name):
    """Email the user when they've just used their last membership class."""
    if not member_email_allowed(user_email):
        return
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
    if not member_email_allowed(user_email):
        return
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


# ---------------------------------------------------------------------------
# Web push (opt-in). Disabled entirely unless VAPID keys are configured.
# Only two categories exist, and each push concerns the recipient personally:
#   requests -> decisions on their open training requests / being added to one
#               (for the admin: new open training requests and drop-outs)
#   spots    -> a class they asked to be told about has opened (members only)
# Members only receive push while student_notifications_enabled(); admins always can.
# ---------------------------------------------------------------------------
PUSH_CATEGORIES = ("requests", "spots")
PUSH_ALLOWED_HOSTS = (
    "fcm.googleapis.com",
    "push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)


def push_vapid_public_key():
    return os.getenv("VAPID_PUBLIC_KEY", "").strip()


def push_is_configured():
    return bool(push_vapid_public_key() and os.getenv("VAPID_PRIVATE_KEY", "").strip())


def _is_allowed_push_endpoint(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 700:
        return False
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    return any(host == allowed or host.endswith("." + allowed) for allowed in PUSH_ALLOWED_HOSTS)


def _push_device_from_user_agent(user_agent):
    ua = (user_agent or "").lower()
    if "iphone" in ua or "ipad" in ua:
        return "ios"
    if "android" in ua:
        return "android"
    return "other"


def get_push_preferences(db, user_id):
    row = db.execute("SELECT requests, spots FROM push_preferences WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return {"requests": True, "spots": True}
    return {"requests": bool(row["requests"]), "spots": bool(row["spots"])}


def _deliver_push(subscriptions, payload):
    """Send one payload to each subscription. Runs in a worker thread; never raises."""
    dead_ids = []
    ok_ids = []
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        return
    private_key = os.getenv("VAPID_PRIVATE_KEY", "").strip()
    subject = os.getenv("VAPID_SUBJECT", "").strip() or "mailto:" + (os.getenv("ADMIN_EMAIL", "").strip() or "admin@example.com")
    for sub in subscriptions:
        try:
            webpush(
                subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=payload,
                vapid_private_key=private_key,
                vapid_claims={"sub": subject},
                ttl=86400,
                timeout=5,
            )
            ok_ids.append(sub["id"])
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                dead_ids.append(sub["id"])
        except Exception:
            pass
    if not (dead_ids or ok_ids):
        return
    try:
        conn = sqlite3.connect(DB_PATH, timeout=15)
        try:
            for sub_id in dead_ids:
                conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (sub_id,))
            for sub_id in ok_ids:
                conn.execute(
                    "UPDATE push_subscriptions SET last_success_at = ? WHERE id = ?",
                    (datetime.utcnow().isoformat(), sub_id),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def send_push(db, user_id, category, title, body, url="/user/account", tag=None, force=False):
    """Push one notification to the user's opted-in devices. Returns the worker thread or None.

    category=None bypasses the preference check (used for the user's own test button).
    `tag` makes the OS replace an earlier notification for the same event.
    force=True skips the member-notifications switch (for deliberate manual sends by staff).
    """
    if not push_is_configured() or not user_id:
        return None
    try:
        role_row = db.execute(
            "SELECT role, device_notifications_opt_in, full_name, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if not role_row:
            return None
        if role_row["role"] != "admin":
            if not force and not student_notifications_enabled():
                return None
            if not role_row["device_notifications_opt_in"]:
                return None
        if category is not None:
            if category not in PUSH_CATEGORIES or not get_push_preferences(db, user_id)[category]:
                return None
        subscriptions = db.execute(
            "SELECT id, endpoint, p256dh, auth FROM push_subscriptions WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        if not subscriptions:
            return None
        payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag or f"{category}-{uuid.uuid4().hex[:8]}"})
        worker = threading.Thread(target=_deliver_push, args=([dict(s) for s in subscriptions], payload), daemon=True)
        worker.start()
        log_notification(
            "admin" if role_row["role"] == "admin" else "member", "push", title, body,
            role_row["full_name"], role_row["email"],
        )
        return worker
    except Exception:
        return None


def push_user_ids_for_emails(db, emails):
    cleaned = sorted({(e or "").strip().lower() for e in emails if e})
    if not cleaned:
        return []
    placeholders = ",".join("?" for _ in cleaned)
    rows = db.execute(
        f"SELECT id FROM users WHERE lower(email) IN ({placeholders}) AND role IN ('user', 'instructor')",
        cleaned,
    ).fetchall()
    return [row["id"] for row in rows]


def send_admin_push(db, title, body, url, tag):
    for row in db.execute("SELECT id FROM users WHERE role = 'admin'").fetchall():
        send_push(db, row["id"], "requests", title, body, url=url, tag=tag)


def send_member_update_email(name, email, subject, body_text):
    """Plain email about the member's own booking (gated by the member opt-in)."""
    if not email or not member_email_allowed(email):
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["To"] = email
    message.set_content(f"Hi {name or 'there'},\n\n{body_text}\n\nSee you at the studio!")
    _smtp_send(message)
    return True


def notify_member(db, user_id, category, title, body, url="/user/account", tag=None):
    """Tell a member about something personal, the way they chose: on their device or by email. Never both.

    A member with device notifications on only gets the push (nothing by email, even if it cannot be delivered).
    Otherwise they get an email when email notifications are on.
    Returns "push", "email" or None.
    """
    if not user_id:
        return None
    row = db.execute(
        "SELECT full_name, email, device_notifications_opt_in FROM users WHERE id = ? AND role IN ('user', 'instructor')",
        (user_id,),
    ).fetchone()
    if row and row["device_notifications_opt_in"]:
        return "push" if send_push(db, user_id, category, title, body, url=url, tag=tag) else None
    if not row and send_push(db, user_id, category, title, body, url=url, tag=tag):
        return "push"
    if row and send_member_update_email(row["full_name"], row["email"], title, body):
        return "email"
    return None


def push_current_user_id():
    """Account allowed to manage push on this device: an admin or a signed-in member (sending is still gated)."""
    if session.get("role") == "admin":
        return session.get("admin_user_id")
    if session.get("role") in {"user", "instructor"} and session.get("user_id"):
        return session.get("user_id")
    return None


def push_account_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if not (session.get("user_id") or session.get("admin_user_id")):
            return redirect(url_for("login", next=request.path))
        if push_current_user_id() is None:
            return jsonify({"ok": False, "message": "Notifications are not available."}), 403
        return view_func(*args, **kwargs)

    return wrapper


def _push_json_body():
    if not request.is_json:
        return None
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


@app.post("/push/subscribe")
@push_account_required
def push_subscribe():
    if not push_is_configured():
        return jsonify({"ok": False, "message": "Notifications are not available."}), 503
    if is_write_rate_limited("push-subscribe"):
        return jsonify({"ok": False, "message": "Please wait a few seconds."}), 429
    data = _push_json_body()
    keys = (data or {}).get("keys")
    if not data or not isinstance(keys, dict):
        return jsonify({"ok": False, "message": "Invalid subscription."}), 400
    endpoint = data.get("endpoint")
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")
    if not _is_allowed_push_endpoint(endpoint):
        return jsonify({"ok": False, "message": "Unsupported push service."}), 400
    if not all(isinstance(v, str) and 0 < len(v) <= 200 for v in (p256dh, auth)):
        return jsonify({"ok": False, "message": "Invalid subscription keys."}), 400
    db = get_db()
    device = _push_device_from_user_agent(request.headers.get("User-Agent"))
    # Upsert by endpoint: a shared device moves to whoever is signed in now.
    db.execute(
        """
        INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, device, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(endpoint) DO UPDATE SET
            user_id = excluded.user_id, p256dh = excluded.p256dh, auth = excluded.auth, device = excluded.device
        """,
        (push_current_user_id(), endpoint, p256dh, auth, device, datetime.utcnow().isoformat()),
    )
    db.execute("INSERT OR IGNORE INTO push_preferences (user_id) VALUES (?)", (push_current_user_id(),))
    db.execute("UPDATE users SET device_notifications_opt_in = 1 WHERE id = ?", (push_current_user_id(),))
    db.commit()
    return jsonify({"ok": True, "preferences": get_push_preferences(db, push_current_user_id())})


@app.post("/push/unsubscribe")
@push_account_required
def push_unsubscribe():
    data = _push_json_body()
    endpoint = (data or {}).get("endpoint")
    if not isinstance(endpoint, str) or not endpoint or len(endpoint) > 700:
        return jsonify({"ok": False, "message": "Invalid request."}), 400
    db = get_db()
    user_id = push_current_user_id()
    db.execute("DELETE FROM push_subscriptions WHERE endpoint = ? AND user_id = ?", (endpoint, user_id))
    remaining = db.execute("SELECT COUNT(*) FROM push_subscriptions WHERE user_id = ?", (user_id,)).fetchone()[0]
    if not remaining:
        db.execute("UPDATE users SET device_notifications_opt_in = 0 WHERE id = ?", (user_id,))
    db.commit()
    return jsonify({"ok": True})


@app.post("/push/preferences")
@push_account_required
def push_update_preferences():
    if is_write_rate_limited("push-prefs"):
        return jsonify({"ok": False, "message": "Please wait a few seconds."}), 429
    data = _push_json_body()
    if not data or not any(isinstance(data.get(c), bool) for c in PUSH_CATEGORIES):
        return jsonify({"ok": False, "message": "Invalid request."}), 400
    db = get_db()
    user_id = push_current_user_id()
    db.execute("INSERT OR IGNORE INTO push_preferences (user_id) VALUES (?)", (user_id,))
    for category in PUSH_CATEGORIES:
        if isinstance(data.get(category), bool):
            # category comes from the fixed PUSH_CATEGORIES tuple, never from the request.
            db.execute(f"UPDATE push_preferences SET {category} = ? WHERE user_id = ?", (int(data[category]), user_id))
    db.commit()
    return jsonify({"ok": True, "preferences": get_push_preferences(db, user_id)})


@app.post("/push/test")
@push_account_required
def push_test():
    if is_write_rate_limited("push-test"):
        return jsonify({"ok": False, "message": "Please wait a few seconds."}), 429
    worker = send_push(
        get_db(), push_current_user_id(), None,
        "Vertical Arts", "Notifications are working. You will only hear from us about your own bookings.",
        url="/admin/settings?tab=notifications" if session.get("role") == "admin" else "/user/account?tab=myinfo",
        tag="test",
    )
    if worker is None:
        return jsonify({"ok": False, "message": "No device is subscribed yet."}), 400
    return jsonify({"ok": True})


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
        _log_email(message, "failed")
        return False, "SMTP send failed"

    _log_email(message, "sent")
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
            plan_category,
            plan_categories,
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


def _class_type_to_category(class_type):
    """Map a class's class_type string to the matching membership category.
    Legacy fallback — used only when no DB-driven match is available."""
    return 'open_training' if (class_type or '').strip().lower() == 'open training' else 'pole_sport'


def _price_option_matches_class_type(price_option, class_type_name):
    """Return True when a price option covers the given class type."""
    class_type_lower = (class_type_name or "").strip().lower()
    if not class_type_lower:
        return False

    categories_raw = (price_option.get("plan_categories") or "")
    categories = [c.strip().lower() for c in categories_raw.split(",") if c.strip()]
    if categories:
        return class_type_lower in categories

    plan_category_raw = (price_option.get("plan_category") or "")
    plan_category_norm = plan_category_raw.replace("_", " ").strip().lower()
    if plan_category_norm and plan_category_norm == class_type_lower:
        return True

    legacy_norm = _class_type_to_category(class_type_name).replace("_", " ").strip().lower()
    return bool(plan_category_norm and plan_category_norm == legacy_norm)


@app.template_filter('category_abbrev')
def category_abbrev_filter(plan_categories, legacy_category=None):
    """Return short badge text from plan_categories or legacy_category.
    e.g. 'Pole Sport' -> 'PS', 'Open Training' -> 'OT', 'Spinning Pole' -> 'SP'
    Multiple: 'Pole Sport, Open Training' -> 'PS · OT'"""
    try:
        if plan_categories:
            cats = [c.strip() for c in str(plan_categories).split(',') if c.strip()]
            abbrevs = [''.join(w[0].upper() for w in cat.replace('_', ' ').split() if w) for cat in cats]
            return ' · '.join(a for a in abbrevs if a)
        if legacy_category:
            norm = str(legacy_category).replace('_', ' ').strip()
            return ''.join(w[0].upper() for w in norm.split() if w)
    except Exception:
        pass
    return ''


def get_instructor_class_types(db, user_id):
    """Return the set of class_type names assigned to this instructor.
    Returns None if the user is admin (no restriction).
    Returns an empty set if instructor has no assignments yet.

    Values are normalized to lowercase for consistent comparisons."""
    role = db.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
    if not role or role["role"] == "admin":
        return None
    # Guard: if table doesn't exist yet (first deploy), return empty set so filter shows nothing
    table_exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='instructor_class_types'"
    ).fetchone()
    if not table_exists:
        return set()
    rows = db.execute(
        "SELECT class_type_name FROM instructor_class_types WHERE instructor_user_id = ?",
        (user_id,),
    ).fetchall()
    return {row["class_type_name"].strip().lower() for row in rows}


def _find_active_membership_for_class(db, user_id, class_type_name, class_start_time=None):
    """Return the price_option_id of the user's active membership that covers this class type.

    Each active membership is bound to exactly one class-type lane (its
    ``category``). Matching order:
    1. Membership whose bound ``category`` equals the class type (exact, case-insensitive).
    2. Legacy fallback: membership whose ``plan_categories`` list contains the class type.
    3. Legacy fallback: membership whose category matches the hardcoded 2-value mapping.
    The target class must also fall inside the membership's date window when
    ``class_start_time`` is provided. Returns None if no match is found.
    """
    if not class_type_name:
        return None
    class_type_lower = class_type_name.strip().lower()
    # Fetch all active memberships for the user
    active_memberships = db.execute(
        """
        SELECT um.id, um.price_option_id, um.category,
               COALESCE(po.plan_categories, '') AS plan_categories
        FROM user_memberships um
        LEFT JOIN price_options po ON po.id = um.price_option_id
        WHERE um.user_id = ? AND um.status = 'active'
                    AND (? IS NULL OR um.start_date IS NULL OR date(um.start_date) <= date(?))
                    AND (? IS NULL OR um.end_date IS NULL OR date(um.end_date) >= date(?))
        ORDER BY um.id DESC
        """,
                (user_id, class_start_time, class_start_time, class_start_time, class_start_time),
    ).fetchall()
    # 1. Bound lane match (authoritative)
    for mem in active_memberships:
        if (mem["category"] or "").strip().lower() == class_type_lower:
            return mem["price_option_id"]
    # 2. Legacy fallback: plan_categories coverage (only for memberships whose
    #    bound category is empty/unknown, to avoid cross-lane deduction)
    for mem in active_memberships:
        if (mem["category"] or "").strip():
            continue
        cats = [c.strip().lower() for c in (mem["plan_categories"] or "").split(",") if c.strip()]
        if class_type_lower in cats:
            return mem["price_option_id"]
    # 3. Legacy 2-value fallback
    legacy_category = _class_type_to_category(class_type_name)
    for mem in active_memberships:
        if (mem["category"] or "").strip().lower() == legacy_category:
            return mem["price_option_id"]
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

    # Lane filter: when a membership is bound to a specific class-type lane,
    # only count enrollments in classes of that type. This keeps counts correct
    # even when the same plan is assigned to a user twice (once per lane).
    lane = None
    if "category" in membership_row.keys():
        lane = (membership_row["category"] or "").strip() or None
    if lane:
        date_filters.append("lower(c.class_type) = lower(?)")
        params.append(lane)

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
    """Mark active memberships as 'past' when all classes have been used up OR end_date has passed."""
    active_memberships = db.execute(
        """
        SELECT id, price_option_id, membership_name, availability_window,
               classes_count, classes_used_offset, start_date, end_date, category
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
        """,
        (user_id,),
    ).fetchall()
    changed = False
    today = datetime.utcnow().date().isoformat()
    for active_membership in active_memberships:
        if active_membership["end_date"] and active_membership["end_date"] < today:
            db.execute("UPDATE user_memberships SET status = 'past' WHERE id = ?", (active_membership["id"],))
            changed = True
            continue
        remaining, _ = compute_membership_classes_left(db, user_email, active_membership)
        if remaining == 0:
            db.execute("UPDATE user_memberships SET status = 'past' WHERE id = ?", (active_membership["id"],))
            changed = True
    if changed:
        sync_user_membership_status(db, user_id)


def get_pole_categories():
    return [{"key": key, "label": label} for key, label in POLE_MOVE_CATEGORIES]


def is_allowed_image_filename(filename):
    if not filename:
        return False
    extension = os.path.splitext(filename)[1].lower()
    return extension in ALLOWED_IMAGE_EXTENSIONS


def build_pole_move_image_filename(move_id, original_name, prefix):
    extension = os.path.splitext(original_name or "")[1].lower()
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        extension = ".jpg"
    return f"{prefix}_{move_id}_{uuid.uuid4().hex}{extension}"


def save_uploaded_move_image(file_storage, move_id, *, proposal=False):
    if not file_storage or not file_storage.filename:
        raise ValueError("missing_file")
    if not is_allowed_image_filename(file_storage.filename):
        raise ValueError("invalid_extension")

    base_name = secure_filename(file_storage.filename) or "image"
    prefix = "proposal" if proposal else "move"
    filename = build_pole_move_image_filename(move_id, base_name, prefix)
    target_dir = PROPOSAL_UPLOAD_DIR if proposal else MOVE_UPLOAD_DIR
    relative_dir = "proposals" if proposal else "moves"
    target_path = os.path.join(target_dir, filename)
    file_storage.save(target_path)
    return f"{relative_dir}/{filename}"


def build_move_image_url(relative_path):
    if not relative_path:
        return None
    normalized = relative_path.replace("\\", "/").strip("/")
    return url_for("pole_move_media", path=normalized)


def get_move_engagement_index(move_ids, *, viewer_user_id=None):
    if not move_ids:
        return {}

    db = get_db()
    placeholders = ",".join("?" for _ in move_ids)
    like_rows = db.execute(
        f"""
        SELECT pole_move_id, COUNT(*) AS like_count
        FROM user_move_likes
        WHERE pole_move_id IN ({placeholders})
        GROUP BY pole_move_id
        """,
        move_ids,
    ).fetchall()
    likes_by_move = {row["pole_move_id"]: row["like_count"] for row in like_rows}

    viewer_likes = set()
    if viewer_user_id:
        viewer_rows = db.execute(
            f"SELECT pole_move_id FROM user_move_likes WHERE user_id = ? AND pole_move_id IN ({placeholders})",
            [viewer_user_id, *move_ids],
        ).fetchall()
        viewer_likes = {row["pole_move_id"] for row in viewer_rows}

    return {
        move_id: {
            "like_count": likes_by_move.get(move_id, 0),
            "viewer_has_liked": move_id in viewer_likes,
        }
        for move_id in move_ids
    }


def get_shared_move_photos_by_move(move_ids):
    """Photos members chose to share, newest first, keyed by move id (what admins can moderate)."""
    if not move_ids:
        return {}
    db = get_db()
    placeholders = ",".join("?" for _ in move_ids)
    rows = db.execute(
        f"""
        SELECT id, pole_move_id, user_id, proposer_name, proposer_email, image_path, note, created_at
        FROM move_photos
        WHERE shared_with_others = 1 AND pole_move_id IN ({placeholders})
        ORDER BY datetime(created_at) DESC, id DESC
        """,
        move_ids,
    ).fetchall()
    grouped = {}
    for row in rows:
        item = dict(row)
        item["image_url"] = build_move_image_url(item.get("image_path"))
        grouped.setdefault(item["pole_move_id"], []).append(item)
    return grouped


def get_pole_move_by_id(move_id):
    db = get_db()
    row = db.execute(
        "SELECT id, name, category, combo_level, official_image_path, sort_order FROM pole_moves WHERE id = ?",
        (move_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["official_image_url"] = build_move_image_url(item.get("official_image_path"))
    return item


def get_valid_pole_category(category_key):
    valid = {key for key, _label in POLE_MOVE_CATEGORIES}
    if category_key in valid:
        return category_key
    return POLE_MOVE_CATEGORIES[0][0]


def get_pole_moves_by_category(viewer_user_id=None, include_member_photos=False):
    db = get_db()
    rows = db.execute(
        "SELECT id, name, category, combo_level, description, image_fit, image_position, image_scale, official_image_path, sort_order FROM pole_moves ORDER BY category ASC, sort_order ASC, id ASC"
    ).fetchall()

    move_ids = [row["id"] for row in rows]
    engagement_index = get_move_engagement_index(move_ids, viewer_user_id=viewer_user_id)
    member_photos_by_move = get_shared_move_photos_by_move(move_ids) if include_member_photos else {}

    # Community shared photos and viewer's own photos per move
    shared_photos_by_move = {}
    user_own_photos_by_move = {}
    if move_ids:
        _id_ph = ",".join("?" for _ in move_ids)
        for _r in db.execute(
            f"SELECT id, pole_move_id, image_path, proposer_name FROM move_photos"
            f" WHERE shared_with_others=1 AND pole_move_id IN ({_id_ph})",
            move_ids,
        ).fetchall():
            shared_photos_by_move.setdefault(_r["pole_move_id"], []).append({
                "id": _r["id"],
                "url": build_move_image_url(_r["image_path"]),
                "author": _r["proposer_name"] or "",
            })
        if viewer_user_id:
            for _r in db.execute(
                f"SELECT id, pole_move_id, image_path, note, shared_with_others"
                f" FROM move_photos WHERE user_id=? AND pole_move_id IN ({_id_ph})",
                [viewer_user_id, *move_ids],
            ).fetchall():
                user_own_photos_by_move.setdefault(_r["pole_move_id"], []).append({
                    "id": _r["id"],
                    "url": build_move_image_url(_r["image_path"]),
                    "note": _r["note"] or "",
                    "shared": bool(_r["shared_with_others"]),
                })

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
        move_item["official_image_url"] = build_move_image_url(move_item.get("official_image_path"))
        move_item["official_image_present"] = bool(move_item.get("official_image_path"))
        meta = engagement_index.get(move_item["id"], {})
        move_item["like_count"] = meta.get("like_count", 0)
        move_item["viewer_has_liked"] = meta.get("viewer_has_liked", False)
        if include_member_photos:
            move_item["member_photos"] = member_photos_by_move.get(move_item["id"], [])
        move_item["shared_photos"] = shared_photos_by_move.get(move_item["id"], [])
        move_item["user_own_photos"] = user_own_photos_by_move.get(move_item["id"], [])
        if move_item["category"] == "combos":
            move_item["combo_details"] = ", ".join(combo_details_by_id.get(move_item["id"], []))
        grouped.setdefault(move_item["category"], []).append(move_item)
    return grouped


@app.get("/media/pole-moves/<path:path>")
def pole_move_media(path):
    safe_path = (path or "").replace("\\", "/").strip("/")
    if not safe_path:
        abort(404)

    normalized_path = os.path.normpath(safe_path)
    if normalized_path.startswith(".."):
        abort(404)

    parent_dir = os.path.dirname(normalized_path)
    filename = os.path.basename(normalized_path)
    base_dir = os.path.join(UPLOAD_ROOT, parent_dir) if parent_dir else UPLOAD_ROOT
    target = os.path.join(base_dir, filename)
    if not os.path.isfile(target):
        abort(404)
    return send_from_directory(base_dir, filename)


INSTRUCTOR_UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "instructor_media")
os.makedirs(INSTRUCTOR_UPLOAD_DIR, exist_ok=True)


@app.get("/media/instructor/<path:path>")
def instructor_media(path):
    safe = os.path.normpath((path or "").replace("\\", "/").strip("/"))
    if safe.startswith(".."):
        abort(404)
    target = os.path.join(INSTRUCTOR_UPLOAD_DIR, safe)
    if not os.path.isfile(target):
        abort(404)
    return send_from_directory(INSTRUCTOR_UPLOAD_DIR, safe)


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
            c.official_image_path,
            c.sort_order
        FROM pole_moves c
        WHERE c.category = 'combos'
        ORDER BY c.sort_order ASC, c.id ASC
        """
    ).fetchall()

    combo_ids = [row["id"] for row in combo_rows]
    engagement_index = get_move_engagement_index(combo_ids)
    member_photos_by_move = get_shared_move_photos_by_move(combo_ids)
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
        item["official_image_url"] = build_move_image_url(item.get("official_image_path"))
        combo_moves = moves_by_combo.get(item["id"], [])
        item["component_move_ids"] = [move_row["move_id"] for move_row in combo_moves]
        item["move_names"] = ", ".join(move_row["name"] for move_row in combo_moves) if combo_moves else "-"
        meta = engagement_index.get(item["id"], {})
        item["like_count"] = meta.get("like_count", 0)
        item["viewer_has_liked"] = meta.get("viewer_has_liked", False)
        item["member_photos"] = member_photos_by_move.get(item["id"], [])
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
        "SELECT id, name, category, official_image_path, sort_order FROM pole_moves WHERE category = 'transitions' ORDER BY sort_order ASC, id ASC"
    ).fetchall()

    transition_ids = [row["id"] for row in transition_rows]
    engagement_index = get_move_engagement_index(transition_ids)
    member_photos_by_move = get_shared_move_photos_by_move(transition_ids)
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
        item["official_image_url"] = build_move_image_url(item.get("official_image_path"))
        t_moves = moves_by_transition.get(item["id"], [])
        item["component_move_ids"] = [m["move_id"] for m in t_moves]
        item["move_names"] = " → ".join(m["name"] for m in t_moves) if t_moves else "-"
        meta = engagement_index.get(item["id"], {})
        item["like_count"] = meta.get("like_count", 0)
        item["viewer_has_liked"] = meta.get("viewer_has_liked", False)
        item["member_photos"] = member_photos_by_move.get(item["id"], [])
        transitions.append(item)
    return transitions


def get_admin_pole_dictionary_moves(category):
    moves_by_category = get_pole_moves_by_category(include_member_photos=True)
    if category == "combos":
        return get_combo_details()
    if category == "transitions":
        return get_transition_details()
    return moves_by_category.get(category, [])


def get_move_redirect_category(move_row):
    if not move_row:
        return get_valid_pole_category("")
    return get_valid_pole_category((move_row["category"] or "").strip())


def get_move_return_anchor(move_id):
    return f"move-{move_id}"


def redirect_to_admin_move(category, move_id):
    return redirect(
        f"{url_for('admin_pole_dictionary', category=category, edit_move_id=move_id)}#{get_move_return_anchor(move_id)}"
    )


def build_user_dashboard_context(db, user_id, user_email):
    user_profile = db.execute(
        """
        SELECT id, full_name, preferred_name, email, favorite_pole_move
        FROM users
        WHERE id = ?
        """,
        (user_id,),
    ).fetchone()

    display_name = "there"
    if user_profile:
        display_name = (
            (user_profile["preferred_name"] or "").strip()
            or (user_profile["full_name"] or "").strip()
            or (user_profile["email"] or "").strip()
            or display_name
        )

    schedule_rows = get_schedule_rows()
    schedule_by_id = {item["id"]: item for item in schedule_rows}

    now_local = get_current_time()
    # Class times are stored in local time, so compare the class END against local now.
    upcoming_rows = db.execute(
        """
        SELECT e.id, e.class_id, e.status, e.created_at, c.title, c.instructor, c.start_time,
               c.duration_minutes, c.is_event
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.participant_email = ? COLLATE NOCASE
          AND datetime(c.start_time, '+' || COALESCE(c.duration_minutes, 90) || ' minutes') > datetime(?)
        ORDER BY c.start_time ASC
        LIMIT 3
        """,
        (user_email, now_local.strftime("%Y-%m-%d %H:%M:%S")),
    ).fetchall()
    upcoming_enrollments = []
    next_class = None
    for row in upcoming_rows:
        item = dict(row)
        start_value = parse_class_time(row["start_time"])
        schedule_item = schedule_by_id.get(row["class_id"], {})
        item["date_label"] = start_value.strftime("%d %b %Y")
        item["time_label"] = start_value.strftime("%H:%M")
        item["spots_left"] = schedule_item.get("spots_left")
        item["class_badge"] = "Waitlist" if row["status"] == "waiting" else "Booked"
        item["class_badge_tone"] = "waitlist" if row["status"] == "waiting" else "booked"
        item["image_url"] = url_for("static", filename="studio.jpeg")
        upcoming_enrollments.append(item)

        end_value = start_value + timedelta(minutes=int(row["duration_minutes"] or 90))
        if next_class is None and end_value > now_local:
            day_delta = (start_value.date() - now_local.date()).days
            if day_delta == 0:
                day_label = "Today"
            elif day_delta == 1:
                day_label = "Tomorrow"
            else:
                day_label = start_value.strftime("%a %d %b")
            next_class = {
                "title": row["title"],
                "instructor": row["instructor"],
                "day_label": day_label,
                "time_range": f"{start_value.strftime('%H:%M')} \u2013 {end_value.strftime('%H:%M')}",
                "is_waitlist": row["status"] == "waiting",
                "is_event": bool(row["is_event"]),
            }

    active_memberships = db.execute(
        """
         SELECT id, price_option_id, membership_name, availability_window, classes_count, classes_used_offset, start_date, end_date,
             COALESCE(category, 'pole_sport') AS category
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
        ORDER BY id DESC
        """,
        (user_id,),
    ).fetchall()

    membership_cards = []
    for membership in active_memberships:
        remaining_classes, total_classes = compute_membership_classes_left(db, user_email, membership)
        used_classes = max(total_classes - remaining_classes, 0)
        end_date_label = None
        if membership["end_date"]:
            try:
                end_date_label = datetime.fromisoformat(membership["end_date"]).strftime("%d %b %Y")
            except ValueError:
                end_date_label = membership["end_date"]
        category_abbrev = category_abbrev_filter("", membership["category"])
        membership_cards.append(
            {
                "name": membership["membership_name"],
                "availability_window": membership["availability_window"],
                "classes_total": total_classes,
                "classes_used": used_classes,
                "classes_remaining": remaining_classes,
                "expiry_label": end_date_label,
                "usage_percent": round((used_classes * 100 / total_classes), 1) if total_classes else 0,
                "category_abbrev": category_abbrev,
            }
        )

    membership_card = membership_cards[0] if membership_cards else None
    membership_remaining_total = sum(item["classes_remaining"] for item in membership_cards)

    moves_by_category = get_pole_moves_by_category(viewer_user_id=user_id)
    status_rows = db.execute(
        "SELECT pole_move_id, status FROM user_move_status WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    move_status_map = {row["pole_move_id"]: row["status"] for row in status_rows}

    progress_stats = []
    for category_key, category_label in POLE_MOVE_CATEGORIES:
        if category_key not in {"beginner", "intermediate", "advanced"}:
            continue
        category_moves = moves_by_category.get(category_key, [])
        total_moves = len(category_moves)
        achieved_moves = sum(1 for move in category_moves if move_status_map.get(move["id"]) == "achieved")
        percentage = round((achieved_moves * 100 / total_moves), 1) if total_moves else 0
        progress_stats.append(
            {
                "key": category_key,
                "label": category_label,
                "achieved": achieved_moves,
                "total": total_moves,
                "percentage": percentage,
            }
        )

    total_completed_moves = sum(item["achieved"] for item in progress_stats)

    all_move_ids = {move["id"] for moves in moves_by_category.values() for move in moves}
    journey_total = len(all_move_ids)
    journey_achieved = sum(1 for mid in all_move_ids if move_status_map.get(mid) in {"achieved", "both_sides"})
    diary_entries = sum(
        1
        for mid in all_move_ids
        if move_status_map.get(mid) in {"achieved", "both_sides", "in_progress", "wishlist"}
    )

    classes_taken = db.execute(
        """
        SELECT COUNT(*) AS n
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.participant_email = ? COLLATE NOCASE
          AND e.status = 'enrolled'
          AND datetime(c.start_time) < datetime(?)
        """,
        (user_email, now_local.strftime("%Y-%m-%d %H:%M:%S")),
    ).fetchone()["n"]

    # Oracol answers: a few live in users columns, the rest in custom values.
    oracol_fields = [
        f["field_key"] for f in get_user_experience_fields(db).get("oracol", []) if f.get("is_enabled")
    ]
    oracol_custom = get_user_custom_values(db, user_id).get("oracol", {})
    oracol_column_keys = [k for k in oracol_fields if k in ORACOL_USER_COLUMN_KEYS]
    oracol_row = (
        db.execute(f"SELECT {', '.join(oracol_column_keys)} FROM users WHERE id = ?", (user_id,)).fetchone()
        if oracol_column_keys
        else None
    )
    oracol_answered = 0
    for key in oracol_fields:
        value = oracol_row[key] if (oracol_row is not None and key in oracol_column_keys) else oracol_custom.get(key)
        if (value or "").strip():
            oracol_answered += 1
    oracol_total = len(oracol_fields)

    return {
        "dashboard_user": user_profile,
        "dashboard_display_name": display_name,
        "dashboard_upcoming_enrollments": upcoming_enrollments,
        "dashboard_memberships": membership_cards,
        "dashboard_membership_count": len(membership_cards),
        "dashboard_membership_total_remaining": membership_remaining_total,
        "dashboard_membership": membership_card,
        "dashboard_progress_stats": progress_stats,
        "dashboard_total_completed_moves": total_completed_moves,
        "dashboard_next_class": next_class,
        "dashboard_journey": {
            "achieved": journey_achieved,
            "total": journey_total,
            "percent": round(journey_achieved * 100 / journey_total) if journey_total else 0,
        },
        "dashboard_diary_entries": diary_entries,
        "dashboard_classes_taken": classes_taken,
        "dashboard_oracol": {
            "answered": oracol_answered,
            "pending": oracol_total - oracol_answered,
            "total": oracol_total,
        },
    }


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
    canonical_host = os.getenv("CANONICAL_HOST", "").strip().lower()
    request_host = request.host.split(":", 1)[0].lower()
    if canonical_host and request_host != canonical_host:
        if request_host == f"www.{canonical_host}":
            path = request.full_path[:-1] if request.full_path.endswith("?") else request.full_path
            return redirect(f"https://{canonical_host}{path}", code=308)
        abort(404)

    ensure_bootstrap_once()


@app.after_request
def add_response_headers(response):
    if request.endpoint == "schedule" and request.method == "GET" and response.status_code == 200:
        cache_seconds_raw = os.getenv("SCHEDULE_PAGE_CACHE_SECONDS", "5").strip()
        try:
            cache_seconds = max(0, int(cache_seconds_raw))
        except ValueError:
            cache_seconds = 5

        if session.get("user_id") or session.get("role"):
            response.headers["Cache-Control"] = (
                f"private, max-age={cache_seconds}, stale-while-revalidate=15"
            )
            response.headers["Vary"] = "Cookie"
        else:
            response.headers["Cache-Control"] = (
                f"public, max-age={cache_seconds}, stale-while-revalidate=15"
            )
    if session.get("role") == "admin" and not request.path.startswith("/static"):
        # Admin pages show live, private data: never let a browser or proxy keep them.
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
    elif request.endpoint == "wrapped":
        # A student's Wrapped is personal: don't leave it in a shared browser or proxy cache.
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "Cookie"
    return response


def _home_class_card(item, now_local):
    """One upcoming class or event for the Home page, built from real schedule data."""
    start = parse_class_time(item["start_time"])
    end = start + timedelta(minutes=item.get("duration_minutes") or 90)
    day_delta = (start.date() - now_local.date()).days
    if day_delta == 0:
        day_label = "Today"
    elif day_delta == 1:
        day_label = "Tomorrow"
    else:
        day_label = f"{start.strftime('%a')} {start.day} {start.strftime('%b')}"
    if item["is_full"]:
        status = "Full"
    elif not item["is_open"]:
        status = item["opens_in_label"].capitalize() if item["opens_in_label"] else "Registration closed"
    else:
        status = f"{item['spots_left']} spot{'' if item['spots_left'] == 1 else 's'} left"
    instructor = (item.get("instructor") or "").strip()
    return {
        "title": item["title"],
        "day_label": day_label,
        "time_range": f"{start.strftime('%H:%M')}\u2013{end.strftime('%H:%M')}",
        "instructor": instructor if instructor and instructor != "Staff" else "",
        "status": status,
        "is_full": bool(item["is_full"]),
        "is_event": bool(item.get("is_event")),
        "url": url_for(
            "schedule",
            week_start=get_week_start_for_date(start.date()).isoformat(),
            day=start.date().isoformat(),
        ),
    }


@app.route("/")
def home():
    admin_preview = session.get("role") == "admin" and request.args.get("preview") == "1"
    if session.get("role") == "admin" and not admin_preview:
        # Admins land on Today; the student Home is only shown to them as an explicit preview
        # (Studio > Overview > View student home).
        return redirect(url_for("admin_dashboard"))
    db = get_db()
    role = session.get("role")
    now_local = get_current_time()
    all_upcoming = [c for c in get_schedule_rows() if not c["is_past"]]
    coming_up = [_home_class_card(c, now_local) for c in all_upcoming if not c.get("is_event")][:3]
    home_events = [_home_class_card(c, now_local) for c in all_upcoming if c.get("is_event")][:3]
    all_plans = [
        o for o in get_price_options()
        if (o["name"] or "").strip().lower() != "firemsn pass"
    ]
    promo_cards = db.execute(
        "SELECT * FROM home_promo_cards WHERE is_active=1 ORDER BY sort_order ASC, id ASC"
    ).fetchall()
    # Members see their own next booking, from their real enrollments.
    my_next = None
    if role in ("user", "instructor") and session.get("user_email"):
        row = db.execute(
            """
            SELECT e.status, c.title, c.instructor, c.start_time, c.duration_minutes, c.is_event
            FROM enrollments e
            JOIN classes c ON c.id = e.class_id
            WHERE e.participant_email = ? COLLATE NOCASE
              AND datetime(c.start_time, '+' || COALESCE(c.duration_minutes, 90) || ' minutes') > datetime(?)
            ORDER BY c.start_time ASC
            LIMIT 1
            """,
            (session.get("user_email"), now_local.strftime("%Y-%m-%d %H:%M:%S")),
        ).fetchone()
        if row:
            start = parse_class_time(row["start_time"])
            end = start + timedelta(minutes=int(row["duration_minutes"] or 90))
            day_delta = (start.date() - now_local.date()).days
            my_next = {
                "title": row["title"],
                "day_label": "Today" if day_delta == 0 else "Tomorrow" if day_delta == 1 else f"{start.strftime('%a')} {start.day} {start.strftime('%b')}",
                "time_range": f"{start.strftime('%H:%M')}\u2013{end.strftime('%H:%M')}",
                "is_waitlist": row["status"] == "waiting",
                "url": url_for(
                    "schedule",
                    week_start=get_week_start_for_date(start.date()).isoformat(),
                    day=start.date().isoformat(),
                ),
            }
    return render_template(
        "home.html",
        coming_up=coming_up,
        home_events=home_events,
        all_plans=all_plans,
        promo_cards=promo_cards,
        my_next=my_next,
        admin_preview=admin_preview,
    )


@app.route("/studio")
def studio_page():
    db = get_db()
    role = session.get("role")
    all_upcoming = [c for c in get_schedule_rows() if not c["is_past"]]
    classes = [c for c in all_upcoming if not c.get("is_event")]
    if not role or role in ('admin', 'user', 'instructor'):
        # Studio tab: the next event on the calendar, built from real class data only.
        upcoming_event = None
        next_event = next((c for c in all_upcoming if c.get("is_event")), None)
        if next_event:
            ev_start = parse_class_time(next_event["start_time"])
            ev_end = ev_start + timedelta(minutes=next_event.get("duration_minutes") or 90)
            if next_event["is_full"]:
                ev_status = "Full"
            elif not next_event["is_open"]:
                ev_status = next_event["opens_in_label"].capitalize() if next_event["opens_in_label"] else "Registration closed"
            else:
                ev_status = f"{next_event['spots_left']} spot{'' if next_event['spots_left'] == 1 else 's'} left"
            if role in ("user", "instructor", "admin"):
                ev_url = url_for("classes_events")
            else:
                ev_url = url_for(
                    "schedule",
                    week_start=get_week_start_for_date(ev_start.date()).isoformat(),
                    day=ev_start.date().isoformat(),
                )
            upcoming_event = {
                "title": next_event["title"],
                "date_label": f"{ev_start.strftime('%a').upper()} {ev_start.day} {ev_start.strftime('%b').upper()}",
                "time_range": f"{ev_start.strftime('%H:%M')}\u2013{ev_end.strftime('%H:%M')}",
                "instructor": next_event.get("instructor"),
                "status": ev_status,
                "is_full": bool(next_event["is_full"]),
                "url": ev_url,
            }
        # Disciplines come from the class types the studio actually runs.
        disciplines = [
            r["name"]
            for r in db.execute(
                "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
            ).fetchall()
            if (r["name"] or "").strip()
        ]
        promo_cards = db.execute(
            "SELECT * FROM home_promo_cards WHERE is_active=1 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
        return render_template(
            "studio.html",
            upcoming_event=upcoming_event,
            promo_cards=promo_cards,
            disciplines=disciplines,
        )
    studio = db.execute("SELECT * FROM studio WHERE id = 1").fetchone()
    announcements = get_announcements(db, limit=20)
    return render_template("index.html", studio=studio, classes=classes, announcements=announcements)


@app.route("/robots.txt")
def robots():
    domain = os.getenv('WEBSITE_DOMAIN', 'https://your-domain.com')
    txt = f"""User-agent: *
Allow: /
Disallow: /admin
Disallow: /admin/
Sitemap: {domain}/sitemap.xml
"""
    return txt, 200, {'Content-Type': 'text/plain'}


@app.route("/sitemap.xml")
def sitemap():
    pages = [
        {'loc': '/', 'priority': '1.0'},
        {'loc': '/studio', 'priority': '0.8'},
        {'loc': '/schedule', 'priority': '0.9'},
        {'loc': '/about-us', 'priority': '0.8'},
        {'loc': '/memberships', 'priority': '0.7'},
    ]
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
    xml += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    for page in pages:
        domain = os.getenv('WEBSITE_DOMAIN', 'https://your-domain.com')
        xml += f'  <url><loc>{domain}{page["loc"]}</loc><priority>{page["priority"]}</priority></url>\n'
    xml += '</urlset>'
    return xml, 200, {'Content-Type': 'application/xml'}


@app.route("/manifest.json")
def pwa_manifest():
    return send_from_directory(os.path.join(BASE_DIR, "static"), "manifest.json", mimetype="application/manifest+json")


@app.route("/sw.js")
def pwa_service_worker():
    return send_from_directory(os.path.join(BASE_DIR, "static"), "sw.js", mimetype="application/javascript")


def get_open_training_membership(db, user_id, user_email, start_dt=None, reserve_pending=True):
    """The user's active Open training membership, or None.

    With ``start_dt`` the membership must be valid on that date. ``remaining`` is
    the number of classes left; ``available`` also subtracts the user's pending
    requests (when ``reserve_pending``), because each one will use a class once approved.
    """
    if not user_id:
        return None
    start_iso = start_dt.isoformat(timespec="minutes") if start_dt else None
    rows = db.execute(
        """
        SELECT id, price_option_id, membership_name, classes_count, classes_used_offset,
               start_date, end_date, category
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
          AND lower(replace(COALESCE(category, ''), '_', ' ')) = 'open training'
          AND (? IS NULL OR start_date IS NULL OR date(start_date) <= date(?))
          AND (? IS NULL OR end_date IS NULL OR date(end_date) >= date(?))
        ORDER BY id DESC
        """,
        (user_id, start_iso, start_iso, start_iso, start_iso),
    ).fetchall()
    if not rows:
        return None
    best = None
    for row in rows:
        remaining, total = compute_membership_classes_left(db, user_email or "", row)
        if best is None or (best["remaining"] <= 0 < remaining):
            best = {
                "id": row["id"],
                "price_option_id": row["price_option_id"],
                "name": (row["membership_name"] or "Open training").strip(),
                "remaining": remaining,
                "total": total,
                "start_date": row["start_date"],
                "end_date": row["end_date"],
            }
        if remaining > 0:
            break
    pending = 0
    if reserve_pending:
        # Pending requests the user made, or was invited to as a buddy, will each use a class.
        pending = db.execute(
            """
            SELECT COUNT(*) FROM open_training_requests r
            WHERE r.status = 'pending'
              AND (r.requester_user_id = ?
                   OR EXISTS (SELECT 1 FROM open_training_request_participants p
                              WHERE p.request_id = r.id AND p.user_id = ?))
            """,
            (user_id, user_id),
        ).fetchone()[0]
    best["available"] = max(0, best["remaining"] - pending)
    return best


def send_open_training_invite_email(name, email, body_text):
    """Email a buddy about an invitation (member notifications must be switched on)."""
    if not email or not member_email_allowed(email):
        return
    message = EmailMessage()
    message["Subject"] = "You've been invited to a training"
    message["To"] = email
    message.set_content(
        f"Hi {name or 'there'},\n\n{body_text}\n\n"
        "The studio still has to approve the request. We'll let you know once it is confirmed.\n\n"
        "See you at the studio!"
    )
    _smtp_send(message)


def notify_open_training_invitees(db, request_id, requester_name, start_dt, invitees):
    """Tell each invited buddy what their own open training membership will cover."""
    when_label = start_dt.strftime("%a %d %b, %H:%M")
    for person in invitees:
        membership = get_open_training_membership(
            db, person["id"], person["email"], start_dt, reserve_pending=False
        )
        if membership and membership["remaining"] >= 1:
            left = membership["remaining"]
            coverage = (
                f"You have {left} {'class' if left == 1 else 'classes'} left from your open training "
                "membership. 1 will be used once it is approved."
            )
        else:
            coverage = "You don't have an active open training membership, please pay at the studio."
        body = f"{requester_name} invited you to open training on {when_label}. {coverage}"
        pushed = send_push(
            db, person["id"], "requests",
            "You've been invited to a training", body,
            url="/schedule", tag=f"ot-invite-{request_id}",
        )
        if not pushed:
            send_open_training_invite_email(person["full_name"], person["email"], body)


def get_open_training_plans(db, user_id):
    """Price options that cover Open Training, flagged when the user holds one as an active plan."""
    active_ids = set()
    if user_id:
        rows = db.execute(
            """
            SELECT price_option_id FROM user_memberships
            WHERE user_id = ? AND status = 'active'
              AND lower(replace(COALESCE(category, ''), '_', ' ')) = 'open training'
            """,
            (user_id,),
        ).fetchall()
        active_ids = {row["price_option_id"] for row in rows}
    plans = []
    for option in get_price_options():
        plan = dict(option)
        if (plan["name"] or "").strip().lower() == "firemsn pass":
            continue
        if not _price_option_matches_class_type(plan, "Open Training"):
            continue
        plan["display_name"] = (plan["name"] or plan["label"] or "").strip()
        plan["is_current"] = plan["id"] in active_ids
        plans.append(plan)
    return plans


def _admin_classes_home(week_start):
    """Admin Classes landing: the week calendar first, class tools and requests around it."""
    db = get_db()
    now_local = get_current_time()
    today_date = now_local.date()
    week_end = week_start + timedelta(days=7)
    planned_ids = _admin_planned_class_ids(db)

    by_day = {(week_start + timedelta(days=offset)).isoformat(): [] for offset in range(7)}
    for item in get_schedule_rows():
        class_date = parse_class_time(item["start_time"]).date()
        if week_start <= class_date < week_end:
            by_day[class_date.isoformat()].append(_admin_session_card(item, now_local, planned_ids))

    tomorrow_date = today_date + timedelta(days=1)
    week_days = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        if day == today_date:
            heading = "Today"
        elif day == tomorrow_date:
            heading = "Tomorrow"
        else:
            heading = day.strftime("%A")
        week_days.append(
            {
                "date": day,
                "key": day.isoformat(),
                "weekday_label": day.strftime("%a"),
                "short_label": f"{day.day} {day.strftime('%b')}",
                "heading": heading,
                "sessions": by_day[day.isoformat()],
            }
        )

    day_keys = {day["key"] for day in week_days}
    requested_day = (request.args.get("day") or "").strip()
    if requested_day in day_keys:
        selected_day = requested_day
    elif today_date.isoformat() in day_keys:
        selected_day = today_date.isoformat()
    else:
        selected_day = next((day["key"] for day in week_days if day["sessions"]), week_days[0]["key"])

    week_last_day = week_start + timedelta(days=6)
    if week_start.month == week_last_day.month:
        week_label = f"{week_start.day} \u2013 {week_last_day.day} {week_last_day.strftime('%b')}"
    else:
        week_label = (
            f"{week_start.day} {week_start.strftime('%b')} \u2013 "
            f"{week_last_day.day} {week_last_day.strftime('%b')}"
        )
    current_week_start = get_week_start_for_date(today_date)

    pending_requests = get_open_training_requests(db, status="pending")

    return render_template(
        "admin_classes_home.html",
        week_days=week_days,
        selected_day=selected_day,
        today_iso=today_date.isoformat(),
        week_label=week_label,
        week_iso=week_start.isoformat(),
        previous_week=(week_start - timedelta(days=7)).isoformat(),
        next_week=(week_start + timedelta(days=7)).isoformat(),
        is_current_week=(week_start == current_week_start),
        pending_requests=pending_requests,
    )


@app.route("/schedule")
def schedule():
    week_start = get_requested_week_start(request.args.get("week_start", ""))
    if session.get("role") == "admin":
        return _admin_classes_home(week_start)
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
            if total_classes > 0:
                schedule_membership_classes_left = f"{remaining_classes}/{total_classes}"

        db.commit()

    user_participation_by_class = {}
    user_enrollment_id_by_class = {}
    if session.get("user_id") and session.get("role") == "user":
        user_enrollments = db.execute(
            """
            SELECT id, class_id, status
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
        class_end = class_start + timedelta(minutes=item.get("duration_minutes") or 90)
        item["time_range"] = f"{class_start.strftime('%H:%M')}\u2013{class_end.strftime('%H:%M')}"
        item["day_label"] = f"{class_start.strftime('%a')} {class_start.day} {class_start.strftime('%b')}"
        user_status = user_participation_by_class.get(item["id"])
        user_enrollment_id = user_enrollment_id_by_class.get(item["id"])
        item["user_participation_status"] = user_status
        item["user_enrollment_id"] = user_enrollment_id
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

    today_date = get_current_time().date()

    # Day strip: which day is shown first, and how each day is labelled.
    tomorrow_date = today_date + timedelta(days=1)
    week_day_keys = {day["key"] for day in week_days}
    requested_day = (request.args.get("day") or "").strip()
    if requested_day in week_day_keys:
        selected_day = requested_day
    elif today_date.isoformat() in week_day_keys:
        selected_day = today_date.isoformat()
    else:
        selected_day = next((day["key"] for day in week_days if day["classes"]), week_days[0]["key"])
    for day in week_days:
        day_date = day["date"]
        day["short_label"] = f"{day_date.day} {day_date.strftime('%b')}"
        if day_date == today_date:
            day["heading"] = "Today"
        elif day_date == tomorrow_date:
            day["heading"] = "Tomorrow"
        else:
            day["heading"] = day_date.strftime("%A")
    week_last_day = week_start + timedelta(days=6)
    if week_start.month == week_last_day.month:
        week_label = f"{week_start.day} \u2013 {week_last_day.day} {week_last_day.strftime('%b')}"
    else:
        week_label = (
            f"{week_start.day} {week_start.strftime('%b')} \u2013 "
            f"{week_last_day.day} {week_last_day.strftime('%b')}"
        )
    current_week_start = get_week_start_for_date(today_date)

    can_open_training = bool(session.get("user_id")) and session.get("role") in {"user", "instructor"}
    open_training_timeline = build_open_training_timeline(db) if can_open_training else None

    return render_template(
        "schedule.html",
        selected_day=selected_day,
        week_label=week_label,
        is_current_week=(week_start == current_week_start),
        current_week_start=current_week_start.isoformat(),
        week_days=week_days,
        today_iso=today_date.isoformat(),
        week_start=week_start,
        previous_week=previous_week,
        next_week=next_week,
        schedule_membership_classes_left=schedule_membership_classes_left,
        can_open_training=can_open_training,
        open_training_user_options=list_user_options(db, exclude_user_id=session.get("user_id")) if can_open_training else [],
        open_training_my_requests=get_open_training_requests(db, status="pending", requester_user_id=session.get("user_id")) if can_open_training else [],
        open_training_min_participants=OPEN_TRAINING_MIN_PARTICIPANTS,
        open_training_max_participants=OPEN_TRAINING_MAX_PARTICIPANTS,
        open_training_timeline=open_training_timeline,
        open_training_plans=get_open_training_plans(db, session.get("user_id")) if can_open_training else [],
        open_training_membership=get_open_training_membership(db, session.get("user_id"), session.get("user_email", "")) if can_open_training else None,
    )


@app.post("/user/open-training/request")
@user_required
def request_open_training():
    db = get_db()
    start_dt = _parse_open_training_start(
        request.form.get("ot_date"),
        request.form.get("ot_time"),
    )
    if not start_dt:
        flash("Please provide a valid date and time.", "error")
        return schedule_redirect_response()

    if not open_training_slot_is_available(db, start_dt):
        flash(
            "That time is no longer free. Please move the selection to a free spot "
            f"({OPEN_TRAINING_OPEN_HOUR:02d}:00–{OPEN_TRAINING_CLOSE_HOUR:02d}:00, at least "
            f"{OPEN_TRAINING_MIN_LEAD_MINUTES} minutes from now).",
            "error",
        )
        return schedule_redirect_response()

    mode = request.form.get("ot_mode")
    solo = mode == "solo"
    guest_mode = mode == "guests"
    raw_ids = [] if (solo or guest_mode) else request.form.getlist("participant_ids")
    participant_ids = []
    for raw in raw_ids:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value and value not in participant_ids and value != session.get("user_id"):
            participant_ids.append(value)

    guest_count = 0
    guest_names = None
    if guest_mode:
        guest_names = " ".join((request.form.get("ot_guest_names") or "").split())[:200] or None
        try:
            guest_count = int((request.form.get("ot_guest_count") or "0").strip())
        except ValueError:
            guest_count = 0
        if not guest_names:
            flash("Please enter the names of your guests.", "error")
            return schedule_redirect_response()
        if guest_count < 1 or guest_count > OPEN_TRAINING_MAX_PARTICIPANTS - 1:
            flash(
                f"Please enter how many guests are coming (1 to {OPEN_TRAINING_MAX_PARTICIPANTS - 1}).",
                "error",
            )
            return schedule_redirect_response()

    total_participants = 1 + len(participant_ids) + guest_count
    if not solo and total_participants < OPEN_TRAINING_MIN_PARTICIPANTS:
        flash(
            f"Open training needs at least {OPEN_TRAINING_MIN_PARTICIPANTS} participants in total.",
            "error",
        )
        return schedule_redirect_response()
    if total_participants > OPEN_TRAINING_MAX_PARTICIPANTS:
        flash(
            f"Open training can have at most {OPEN_TRAINING_MAX_PARTICIPANTS} participants in total.",
            "error",
        )
        return schedule_redirect_response()

    valid_ids = set()
    if participant_ids:
        placeholders = ",".join("?" for _ in participant_ids)
        rows = db.execute(
            f"SELECT id FROM users WHERE role IN ('user', 'instructor') AND id IN ({placeholders})",
            participant_ids,
        ).fetchall()
        valid_ids = {row["id"] for row in rows}
    if len(valid_ids) != len(participant_ids):
        flash("One or more participants were not recognised.", "error")
        return schedule_redirect_response()

    notes = (request.form.get("ot_notes") or "").strip() or None
    # "open": other members can join once approved; "closed" (default): only the people the member named.
    is_open = 1 if request.form.get("ot_visibility") == "open" else 0

    cursor = db.execute(
        """
        INSERT INTO open_training_requests (
            requester_user_id, start_time, status, notes, guest_count, guest_names, is_open, created_at
        ) VALUES (?, ?, 'pending', ?, ?, ?, ?, ?)
        """,
        (
            session.get("user_id"),
            start_dt.isoformat(timespec="minutes"),
            notes,
            guest_count,
            guest_names,
            is_open,
            datetime.utcnow().isoformat(),
        ),
    )
    request_id = cursor.lastrowid
    if participant_ids:
        db.executemany(
            "INSERT INTO open_training_request_participants (request_id, user_id) VALUES (?, ?)",
            [(request_id, pid) for pid in participant_ids],
        )
    db.commit()

    participant_names = []
    invitee_rows = []
    if participant_ids:
        placeholders = ",".join("?" for _ in participant_ids)
        invitee_rows = db.execute(
            f"SELECT id, full_name, email FROM users WHERE id IN ({placeholders}) ORDER BY full_name COLLATE NOCASE",
            participant_ids,
        ).fetchall()
        participant_names = [row["full_name"] for row in invitee_rows if row["full_name"]]

    try:
        notify_open_training_invitees(
            db, request_id, (session.get("user_name") or "A member").strip(), start_dt, invitee_rows
        )
    except Exception:
        pass

    send_new_booking_request_email(
        (session.get("user_name") or "Studio member").strip(),
        (session.get("user_email") or "").strip(),
        start_dt,
        notes,
        participant_names,
        guest_count,
        guest_names,
    )
    send_admin_push(
        db, "New open training request",
        f"{(session.get('user_name') or 'A member').strip()} asked for {start_dt.strftime('%a %d %b, %H:%M')}.",
        url="/admin/bookings", tag=f"ot-new-{request_id}",
    )

    membership = get_open_training_membership(
        db, session.get("user_id"), session.get("user_email", ""), start_dt
    )
    if membership and membership["available"] >= 1:
        flash(
            f"Open training request sent. 1 class will be taken from your {membership['name']} "
            "membership once it is approved.",
            "success",
        )
    else:
        flash(
            "Open training request sent. You don't have an active open training membership "
            "for this session, so please pay at the studio.",
            "success",
        )
    return schedule_redirect_response()


def _own_editable_open_training(db, request_id):
    """The signed-in member's own upcoming open training request, or None."""
    row = db.execute(
        "SELECT * FROM open_training_requests WHERE id = ? AND requester_user_id = ? AND status IN ('pending', 'approved')",
        (request_id, session.get("user_id")),
    ).fetchone()
    if not row or (row["decided_at"] and row["decided_at"] == row["created_at"]):
        return None
    try:
        if datetime.fromisoformat(row["start_time"]) <= get_current_time():
            return None
    except ValueError:
        return None
    return row


def _tell_open_training_people(db, row, title, body):
    """Admins hear about every change by the member; invited members and the member's own approved booking too."""
    member_name = (session.get("user_name") or "A member").strip()
    send_admin_push(db, title, f"{member_name}: {body}", url="/admin/bookings", tag=f"ot-edit-{row['id']}")
    invited = db.execute(
        "SELECT user_id FROM open_training_request_participants WHERE request_id = ?", (row["id"],)
    ).fetchall()
    for person in invited:
        try:
            notify_member(db, person["user_id"], "requests", title, f"{member_name} {body}",
                          url="/user/account?tab=classes", tag=f"ot-edit-{row['id']}")
        except Exception:
            pass


@app.post("/user/open-training/<int:request_id>/reschedule")
@user_required
def reschedule_open_training(request_id):
    db = get_db()
    back = redirect(url_for("user_account", tab="classes"))
    row = _own_editable_open_training(db, request_id)
    if not row:
        flash("That request can't be changed any more.", "error")
        return back
    start_dt = _parse_open_training_start(request.form.get("ot_date"), request.form.get("ot_time"))
    if not start_dt or not open_training_slot_is_available(db, start_dt, ignore_request_id=request_id):
        flash(
            "That time isn't free. Please pick a free spot "
            f"({OPEN_TRAINING_OPEN_HOUR:02d}:00–{OPEN_TRAINING_CLOSE_HOUR:02d}:00, at least "
            f"{OPEN_TRAINING_MIN_LEAD_MINUTES} minutes from now).",
            "error",
        )
        return back
    new_start = start_dt.isoformat(timespec="minutes")
    if new_start == row["start_time"]:
        return back
    db.execute("UPDATE open_training_requests SET start_time = ? WHERE id = ?", (new_start, request_id))
    if row["approved_class_id"]:
        db.execute("UPDATE classes SET start_time = ? WHERE id = ?", (new_start, row["approved_class_id"]))
    db.commit()
    try:
        old_label = datetime.fromisoformat(row["start_time"]).strftime("%a %d %b, %H:%M")
    except ValueError:
        old_label = row["start_time"]
    _tell_open_training_people(
        db, row, "Open training moved",
        f"moved their open training from {old_label} to {start_dt.strftime('%a %d %b, %H:%M')}.",
    )
    flash("Open training moved to the new time.", "success")
    return back


@app.post("/user/open-training/<int:request_id>/cancel")
@user_required
def cancel_open_training(request_id):
    db = get_db()
    row = _own_editable_open_training(db, request_id)
    if not row:
        flash("That request can't be cancelled any more.", "error")
        return redirect(url_for("user_account", tab="classes"))
    try:
        when_label = datetime.fromisoformat(row["start_time"]).strftime("%a %d %b, %H:%M")
    except ValueError:
        when_label = row["start_time"]
    # Tell people first: the participants list goes away with the request.
    _tell_open_training_people(db, row, "Open training cancelled", f"cancelled their open training on {when_label}.")
    _delete_open_training(db, row)
    db.commit()
    flash("Open training cancelled.", "success")
    return redirect(url_for("user_account", tab="classes"))


def _delete_open_training(db, row):
    """Remove a request together with the class and spots that approving it created. Does not commit."""
    class_id = row["approved_class_id"]
    if class_id:
        enrollment_ids = [r["id"] for r in db.execute("SELECT id FROM enrollments WHERE class_id = ?", (class_id,)).fetchall()]
        if enrollment_ids:
            db.execute(
                f"DELETE FROM enrollment_moves WHERE enrollment_id IN ({','.join('?' for _ in enrollment_ids)})",
                enrollment_ids,
            )
        db.execute("DELETE FROM enrollments WHERE class_id = ?", (class_id,))
    db.execute("DELETE FROM open_training_request_participants WHERE request_id = ?", (row["id"],))
    db.execute("DELETE FROM open_training_requests WHERE id = ?", (row["id"],))
    if class_id:
        db.execute("DELETE FROM classes WHERE id = ?", (class_id,))


def _tell_open_training_group(db, row, title, body):
    """The requester and invited members hear what the studio changed."""
    ids = [row["requester_user_id"]] + [
        r["user_id"] for r in db.execute(
            "SELECT user_id FROM open_training_request_participants WHERE request_id = ?", (row["id"],)
        ).fetchall()
    ]
    for user_id in ids:
        try:
            notify_member(db, user_id, "requests", title, body, url="/user/account?tab=classes", tag=f"ot-admin-{row['id']}")
        except Exception:
            pass


@app.post("/admin/open-training/<int:request_id>/edit")
@admin_required
def admin_edit_open_training(request_id):
    """Change when an open training happens, whether it is open or closed, and its note."""
    db = get_db()
    back = redirect(_admin_requests_next())
    row = db.execute("SELECT * FROM open_training_requests WHERE id = ?", (request_id,)).fetchone()
    if not row or row["status"] not in ("pending", "approved"):
        flash("That open training can't be edited.", "error")
        return back
    start_dt = _parse_open_training_start(request.form.get("ot_date"), request.form.get("ot_time"))
    if not start_dt:
        flash("Please choose a valid date and time.", "error")
        return back
    end_dt = start_dt + timedelta(hours=OPEN_TRAINING_DURATION_HOURS)
    clashes = [
        label for busy_start, busy_end, _kind, label in get_open_training_busy_intervals(db, ignore_request_id=request_id)
        if start_dt < busy_end and end_dt > busy_start
    ]
    if clashes:
        flash(f"That time overlaps {', '.join(sorted(set(clashes)))}. Pick a free time.", "error")
        return back
    is_open = 1 if request.form.get("ot_visibility") == "open" else 0
    notes = " ".join((request.form.get("ot_notes") or "").split())[:500] or None
    new_start = start_dt.isoformat(timespec="minutes")
    db.execute(
        "UPDATE open_training_requests SET start_time = ?, is_open = ?, notes = ? WHERE id = ?",
        (new_start, is_open, notes, request_id),
    )
    class_id = row["approved_class_id"]
    if class_id:
        enrolled = db.execute(
            "SELECT COUNT(*) FROM enrollments WHERE class_id = ? AND status = 'enrolled'", (class_id,)
        ).fetchone()[0]
        guests = row["guest_count"] or 0
        capacity = (
            max(OPEN_TRAINING_MAX_PARTICIPANTS - guests, enrolled)
            if is_open else min(max(enrolled + guests, 1), OPEN_TRAINING_MAX_PARTICIPANTS)
        )
        db.execute(
            "UPDATE classes SET start_time = ?, enrollment_status = ?, capacity = ? WHERE id = ?",
            (new_start, "open" if is_open else "closed", capacity, class_id),
        )
    db.commit()
    if new_start != row["start_time"]:
        try:
            old_label = datetime.fromisoformat(row["start_time"]).strftime("%a %d %b, %H:%M")
        except ValueError:
            old_label = row["start_time"]
        _tell_open_training_group(
            db, row, "Open training moved",
            f"The studio moved your open training from {old_label} to {start_dt.strftime('%a %d %b, %H:%M')}.",
        )
    flash("Open training updated.", "success")
    return back


@app.post("/admin/open-training/<int:request_id>/delete")
@admin_required
def admin_delete_open_training(request_id):
    db = get_db()
    row = db.execute("SELECT * FROM open_training_requests WHERE id = ?", (request_id,)).fetchone()
    if not row:
        flash("Open training not found.", "error")
        return redirect(_admin_requests_next())
    try:
        when_label = datetime.fromisoformat(row["start_time"]).strftime("%a %d %b, %H:%M")
    except ValueError:
        when_label = row["start_time"]
    if row["status"] == "approved":
        _tell_open_training_group(
            db, row, "Open training cancelled", f"The studio cancelled your open training on {when_label}."
        )
    _delete_open_training(db, row)
    db.commit()
    flash("Open training deleted.", "success")
    return redirect(_admin_requests_next())


def _admin_requests_next():
    """Back to the admin page the decision was made on (only /admin/ paths), else the requests page."""
    target = request.form.get("next", "")
    if target.startswith("/admin/") and not target.startswith("//"):
        return target
    return url_for("admin_requests")


@app.post("/admin/open-training/<int:request_id>/approve")
@admin_required
def admin_approve_open_training(request_id):
    db = get_db()
    request_row = db.execute(
        "SELECT id, requester_user_id, start_time, status, guest_count, guest_names, is_open FROM open_training_requests WHERE id = ?",
        (request_id,),
    ).fetchone()
    if not request_row:
        flash("Open training request not found.", "error")
        return redirect(url_for("schedule"))
    if request_row["status"] != "pending":
        flash("That request has already been decided.", "info")
        return redirect(url_for("schedule"))

    try:
        start_dt = datetime.fromisoformat(request_row["start_time"])
    except ValueError:
        flash("Stored request has an invalid date/time.", "error")
        return redirect(url_for("schedule"))

    requester = db.execute(
        "SELECT id, full_name, email FROM users WHERE id = ?",
        (request_row["requester_user_id"],),
    ).fetchone()
    if not requester:
        flash("Requester account no longer exists.", "error")
        return redirect(url_for("schedule"))

    participant_rows = db.execute(
        """
        SELECT u.id, u.full_name, u.email
        FROM open_training_request_participants p
        JOIN users u ON u.id = p.user_id
        WHERE p.request_id = ?
        """,
        (request_id,),
    ).fetchall()
    participants = [requester] + list(participant_rows)
    guest_count = request_row["guest_count"] or 0
    is_open = bool(request_row["is_open"])
    # Guests are not bookings, so they only count here. Closed: exactly the named people. Open: the maximum group
    # size minus the guests, so the free spots left for other members are what remains after the people already in.
    capacity = (
        max(OPEN_TRAINING_MAX_PARTICIPANTS - guest_count, len(participants))
        if is_open
        else min(len(participants) + guest_count, OPEN_TRAINING_MAX_PARTICIPANTS)
    )
    description = "Member-requested open training (2 hours)."
    if guest_count and request_row["guest_names"]:
        description += f" Guests ({guest_count}): {request_row['guest_names']}."

    class_cursor = db.execute(
        """
        INSERT INTO classes (
            title, description, instructor, start_time, capacity,
            enrollment_status, class_type, class_level
        ) VALUES (?, ?, ?, ?, ?, ?, 'Open training', 'all levels')
        """,
        (
            "Open training",
            description,
            "Open training",
            start_dt.isoformat(timespec="minutes"),
            capacity,
            "open" if is_open else "closed",
        ),
    )
    class_id = class_cursor.lastrowid
    now_iso = datetime.utcnow().isoformat()
    # Each person's own open training membership pays for their own spot (one class each).
    charges = []  # (person, membership that was charged, or None when they pay at the studio)
    for person in participants:
        person_membership = get_open_training_membership(
            db, person["id"], person["email"], start_dt, reserve_pending=False
        )
        person_charged = bool(person_membership and person_membership["remaining"] >= 1)
        price_option_id = person_membership["price_option_id"] if person_charged else None
        db.execute(
            """
            INSERT INTO enrollments (
                class_id, participant_name, participant_email, status, created_at, paid_today, price_option_id
            ) VALUES (?, ?, ?, 'enrolled', ?, 1, ?)
            """,
            (class_id, person["full_name"] or person["email"], (person["email"] or "").lower(), now_iso, price_option_id),
        )
        charges.append((person, person_membership if person_charged else None))
    db.execute(
        """
        UPDATE open_training_requests
        SET status = 'approved', decided_at = ?, decided_by_user_id = ?, approved_class_id = ?
        WHERE id = ?
        """,
        (now_iso, session.get("admin_user_id") or session.get("user_id"), class_id, request_id),
    )
    db.commit()
    when_label = start_dt.strftime("%a %d %b, %H:%M")
    requester_name = requester["full_name"] or requester["email"]
    taken_lines = []
    unpaid_names = []
    for person, person_membership in charges:
        person_name = person["full_name"] or person["email"]
        if person_membership:
            left = person_membership["remaining"] - 1
            note = f"1 class used from your {person_membership['name']} membership, {left} left."
            taken_lines.append(f"1 class was taken from {person_name}'s {person_membership['name']} membership.")
            expire_membership_if_exhausted(db, person["id"], person["email"])
        else:
            note = "Please pay at the studio."
            unpaid_names.append(person_name)
        if person["id"] == requester["id"]:
            notify_member(
                db, person["id"], "requests",
                "Open training approved", f"You're booked for {when_label}. {note}",
                url="/user/account?tab=classes", tag=f"ot-{request_id}",
            )
        else:
            notify_member(
                db, person["id"], "requests",
                "You're in an open training", f"{requester_name} added you on {when_label}. {note}",
                url="/user/account?tab=classes", tag=f"ot-{request_id}",
            )
    db.commit()
    message_parts = ["Open training approved."] + taken_lines
    if unpaid_names:
        verb = "has" if len(unpaid_names) == 1 else "have"
        message_parts.append(
            f"{', '.join(unpaid_names)} {verb} no active open training membership, so collect payment at the studio."
        )
    message_parts.append("It now appears in Bookings.")
    flash(" ".join(message_parts), "success")
    return redirect(_admin_requests_next())


@app.post("/admin/open-training/<int:request_id>/reject")
@admin_required
def admin_reject_open_training(request_id):
    db = get_db()
    row = db.execute(
        "SELECT status, requester_user_id, start_time FROM open_training_requests WHERE id = ?",
        (request_id,),
    ).fetchone()
    if not row:
        flash("Open training request not found.", "error")
        return redirect(url_for("schedule"))
    if row["status"] != "pending":
        flash("That request has already been decided.", "info")
        return redirect(url_for("schedule"))
    db.execute(
        """
        UPDATE open_training_requests
        SET status = 'rejected', decided_at = ?, decided_by_user_id = ?
        WHERE id = ?
        """,
        (datetime.utcnow().isoformat(), session.get("admin_user_id") or session.get("user_id"), request_id),
    )
    db.commit()
    try:
        when_label = datetime.fromisoformat(row["start_time"]).strftime("%a %d %b, %H:%M")
    except (TypeError, ValueError):
        when_label = "the requested time"
    notify_member(
        db, row["requester_user_id"], "requests",
        "Open training request", f"We couldn't fit {when_label}. Try another time.",
        url="/schedule", tag=f"ot-{request_id}",
    )
    flash("Open training request rejected.", "info")
    return redirect(_admin_requests_next())


@app.post("/classes/<int:class_id>/join")
def join_class(class_id):
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    def ajax_error(msg):
        return jsonify({"status": "error", "message": msg}), 400

    if session.get("role") == "admin":
        if is_ajax: return ajax_error("Admins cannot book classes.")
        flash("Admins cannot join classes from the schedule view.", "error")
        return schedule_redirect_response()

    db = get_db()

    if session.get("user_id") and session.get("role") in ("user", "instructor"):
        if session.get("role") == "user":
            terms_row = db.execute(
                "SELECT class_terms_accepted_at FROM users WHERE id = ?",
                (session.get("user_id"),),
            ).fetchone()
            if not (terms_row and terms_row["class_terms_accepted_at"]):
                msg = "Please accept the Class attendance terms & conditions in My Account before booking."
                if is_ajax: return ajax_error(msg)
                flash(msg, "error")
                return schedule_redirect_response()
        name = (session.get("user_name") or "").strip()
        email = (session.get("user_email") or "").strip().lower()
    else:
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()

    if not name or not email:
        if is_ajax: return ajax_error("Could not identify your account. Please log in again.")
        flash("Please provide both name and email.", "error")
        return schedule_redirect_response()

    if is_write_rate_limited(f"join:{class_id}"):
        msg = "Too many booking attempts. Please wait a moment and try again."
        if is_ajax: return ajax_error(msg)
        flash(msg, "error")
        return schedule_redirect_response()

    status = None
    try:
        db.execute("BEGIN IMMEDIATE")

        selected_class = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
        if not selected_class:
            db.rollback()
            if is_ajax: return ajax_error("Class not found.")
            flash("Class not found.", "error")
            return schedule_redirect_response()

        if is_class_in_past(selected_class):
            db.rollback()
            if is_ajax: return ajax_error("This class has already taken place.")
            flash("Past classes cannot be joined.", "error")
            return schedule_redirect_response()

        if selected_class["enrollment_status"] != "open":
            db.rollback()
            if is_ajax: return ajax_error("This class is currently closed for bookings.")
            flash("This class is currently closed for enrollments.", "error")
            return schedule_redirect_response()

        existing = db.execute(
            "SELECT id FROM enrollments WHERE class_id = ? AND participant_email = ? COLLATE NOCASE",
            (class_id, email),
        ).fetchone()
        if existing:
            db.rollback()
            if is_ajax: return ajax_error("You are already booked into this class.")
            flash("You are already registered for this class.", "info")
            return schedule_redirect_response()

        enrolled_count = db.execute(
            "SELECT COUNT(*) FROM enrollments WHERE class_id = ? AND status = 'enrolled'",
            (class_id,),
        ).fetchone()[0]
        status = "enrolled" if enrolled_count < selected_class["capacity"] else "waiting"

        membership_price_option_id = None
        if session.get("user_id") and session.get("role") == "user" and not selected_class["is_event"]:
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
            class_type_name = selected_class["class_type"] if selected_class["class_type"] else ""
            membership_price_option_id = _find_active_membership_for_class(
                db, session.get("user_id"), class_type_name, selected_class["start_time"]
            ) or membership_price_option_id

        user_notes = (request.form.get("user_notes") or "").strip()[:1200] or None
        db.execute(
            """
            INSERT INTO enrollments (class_id, participant_name, participant_email, status, created_at, price_option_id, user_notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (class_id, name, email, status, datetime.utcnow().isoformat(), membership_price_option_id, user_notes),
        )
        db.commit()
    except sqlite3.Error:
        db.rollback()
        if is_ajax: return ajax_error("Could not complete the booking right now. Please try again.")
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
                           start_date, end_date, expiry_reminder_sent, price_option_id, category
                    FROM user_memberships
                    WHERE user_id = ? AND status = 'active' AND price_option_id = ?
                      AND (category IS NULL OR category = '' OR lower(category) = lower(?))
                    ORDER BY id DESC LIMIT 1
                    """,
                    (session.get("user_id"), membership_price_option_id, class_type_name),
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
                        if days_left <= 7 and member_email_allowed(email):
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
        # Return JSON for AJAX booking requests
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            remaining_info = None
            if session.get("user_id") and session.get("role") == "user":
                try:
                    mem = db.execute(
                        "SELECT * FROM user_memberships WHERE user_id=? AND status='active' AND price_option_id=? ORDER BY id DESC LIMIT 1",
                        (session.get("user_id"), membership_price_option_id),
                    ).fetchone()
                    if mem:
                        remaining, total = compute_membership_classes_left(db, email, mem)
                        remaining_info = {"remaining": remaining, "total": total, "name": mem["membership_name"]}
                except Exception:
                    pass
            class_info = db.execute("SELECT title FROM classes WHERE id=?", (class_id,)).fetchone()
            return jsonify({"status": "enrolled", "class_title": class_info["title"] if class_info else "", "membership": remaining_info})
        flash("You are enrolled in the class.", "success")
    else:
        if is_ajax:
            return jsonify({"status": "waiting", "class_title": db.execute("SELECT title FROM classes WHERE id=?", (class_id,)).fetchone()["title"]})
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
    if session.get("user_id") and session.get("role") in ("user", "instructor") and not member_accepts_notifications(db, user_id=session.get("user_id")):
        flash("You're on the list. Turn on notifications in My Info to receive the alert.", "info")
    else:
        flash("You will be notified when this class opens.", "success")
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
    if session.get("role") in ("user", "instructor"):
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
    if next_path and is_safe_local_path(next_path) and not next_path.startswith("/login"):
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

    active_memberships = db.execute(
        """
        SELECT id, membership_name, price_option_id, classes_count, classes_used_offset,
               start_date, end_date, COALESCE(category, 'pole_sport') AS category
        FROM user_memberships
        WHERE user_id = ?
          AND status = 'active'
          AND (end_date IS NULL OR date(end_date) >= date('now'))
        ORDER BY id DESC
        """,
        (user_id,),
    ).fetchall()
    if not active_memberships:
        return None

    parts = []
    for mem in active_memberships:
        remaining_classes, total_classes = compute_membership_classes_left(db, user_email or "", mem)
        parts.append(f"{mem['membership_name']} · {remaining_classes}/{total_classes} classes left")
    return " · ".join(parts)


# Admin navigation: five sections. Single source of truth for the mobile bottom bar,
# the desktop sidebar and which section a nested page highlights.
# Item = (label, endpoint, url_for kwargs).
ADMIN_NAV = (
    {
        "key": "today", "label": "Today", "icon": "studio", "landing": ("admin_dashboard", {}),
        "items": (),
    },
    {
        "key": "classes", "label": "Classes", "icon": "book", "landing": ("schedule", {}),
        "items": (
            ("Calendar", "schedule", {}),
            ("Bookings", "admin_bookings", {}),
            ("Open training", "admin_requests", {}),
            ("Class list", "admin_classes", {}),
            ("Class planning", "admin_class_planning", {}),
            ("Events", "admin_class_overview", {}),
            ("Catalog", "admin_class_catalog", {}),
            ("Calculator", "admin_class_calculator", {}),
        ),
    },
    {
        "key": "people", "label": "People", "icon": "community", "landing": ("admin_people", {}),
        "items": (
            ("Overview", "admin_people", {}),
            ("Members", "admin_users", {}),
            ("Instructors", "admin_instructors", {}),
            ("Team", "admin_team", {}),
            ("Community", "community", {}),
        ),
    },
    {
        "key": "business", "label": "Business", "icon": "chart", "landing": ("admin_business", {}),
        "items": (
            ("Overview", "admin_business", {}),
            ("Piggy Bank", "admin_piggy_bank", {}),
            ("Plans & offers", "admin_price_options", {}),
            ("Reports", "admin_settings", {"tab": "reports"}),
        ),
    },
    {
        "key": "studio", "label": "Studio", "icon": "layers", "landing": ("admin_studio_overview", {}),
        "items": (
            ("Overview", "admin_studio_overview", {}),
            ("Studio info", "admin_studio", {}),
            ("Promo cards", "admin_settings", {"tab": "promo"}),
            ("Polibrary", "admin_pole_dictionary", {}),
            ("Bingo", "admin_settings", {"tab": "bingo"}),
            ("Terms", "admin_settings", {"tab": "terms"}),
            ("User experience", "admin_settings", {"tab": "ux"}),
            ("Settings", "admin_settings", {"tab": "notifications"}),
        ),
    },
)

ADMIN_ENDPOINT_SECTION = {
    "admin_dashboard": "today",
    "schedule": "classes", "admin_classes": "classes", "admin_class_overview": "classes",
    "admin_new_class": "classes", "admin_edit_class": "classes", "admin_class_planning": "classes",
    "admin_plan_class": "classes", "admin_attendance": "classes", "admin_class_calculator": "classes",
    "admin_class_calculator_detail": "classes", "admin_bookings": "classes", "admin_requests": "classes", "admin_requests_past": "classes",
    "admin_class_catalog": "classes",
    "admin_people": "people", "admin_users": "people", "admin_user_attendance_history": "people", "admin_instructors": "people",
    "admin_team": "people", "community": "people", "user_stats": "people",
    "admin_business": "business", "admin_piggy_bank": "business", "admin_price_options": "business",
    "admin_stats": "business",
    "admin_studio_overview": "studio", "home": "studio",
    "admin_studio": "studio", "admin_pole_dictionary": "studio", "admin_bingo": "studio",
    "admin_bingo_user": "studio", "admin_terms": "studio", "admin_promo_cards": "studio",
    "admin_user_experience": "studio", "admin_bio": "studio", "polibrary": "studio",
    "studio_page": "studio", "about_us": "studio", "classes_events": "studio", "memberships_page": "studio",
}


def _admin_nav_context():
    """Build the admin nav (with URLs) and the active section/item for the current request."""
    endpoint = request.endpoint or ""
    current_tab = request.args.get("tab", "")
    if endpoint == "admin_settings":
        # Reports is what any other (or missing) tab shows.
        if current_tab not in {"bingo", "promo", "terms", "ux", "notifications"}:
            current_tab = "reports"
        section = "business" if current_tab == "reports" else "studio"
    else:
        section = ADMIN_ENDPOINT_SECTION.get(endpoint, "")
    nav = []
    for sec in ADMIN_NAV:
        items = []
        for label, ep, kwargs in sec["items"]:
            if ep == endpoint:
                active = kwargs.get("tab", "") == current_tab if ep == "admin_settings" else True
            else:
                active = False
            items.append({"label": label, "url": url_for(ep, **kwargs), "active": active})
        landing_ep, landing_kwargs = sec["landing"]
        nav.append({
            "key": sec["key"], "label": sec["label"], "icon": sec["icon"],
            "url": url_for(landing_ep, **landing_kwargs),
            "active": sec["key"] == section,
            "items": items,
        })
    return nav, section


@app.context_processor
def inject_navigation_flags():
    show_community_nav = False
    notify_needs_setup = False
    role = session.get("role")
    if role in {"user", "admin"} and session.get("user_id"):
        show_community_nav = True
    if role in {"user", "instructor"} and session.get("user_id"):
        try:
            opt_row = get_db().execute(
                "SELECT notifications_opt_in, device_notifications_opt_in FROM users WHERE id = ?", (session.get("user_id"),)
            ).fetchone()
            notify_needs_setup = not (opt_row and (opt_row["notifications_opt_in"] or opt_row["device_notifications_opt_in"]))
        except sqlite3.Error:
            notify_needs_setup = False
    ctx = {
        "show_community_nav": show_community_nav,
        "header_membership_summary": None,
        "notify_needs_setup": notify_needs_setup,
    }
    if role == "admin":
        ctx["admin_nav"], ctx["admin_section"] = _admin_nav_context()
    return ctx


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

        if user["role"] == "instructor":
            session["role"] = "instructor"
            session["admin_user_id"] = user["id"]
            session["admin_name"] = user["full_name"]
            session["admin_email"] = user["email"]
            session["user_id"] = user["id"]
            session["user_name"] = user["full_name"]
            session["user_email"] = user["email"]
            # Admin paths are only honoured if instructors may open them; any other page they came from is fine.
            _INSTRUCTOR_PATHS = ("/admin/classes", "/admin/class", "/admin/attendance", "/admin/plan")
            next_path = request.form.get("next") or request.args.get("next") or ""
            if next_path.startswith("/") and any(next_path.startswith(p) for p in _INSTRUCTOR_PATHS):
                return redirect(next_path)
            if is_safe_local_path(next_path) and not next_path.startswith(("/login", "/admin")):
                return redirect(next_path)
            return redirect(url_for("home"))

        session["user_id"] = user["id"]
        session["user_name"] = user["full_name"]
        session["user_email"] = user["email"]
        session["role"] = "user"
        return redirect(safe_next_path("home"))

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


def _error_page(code, title, message):
    wants_json = "/api/" in request.path or request.accept_mimetypes.best == "application/json"
    if wants_json:
        return jsonify({"error": title}), code
    try:
        return render_template("error.html", code=code, title=title, message=message), code
    except Exception:
        return f"{title}", code


@app.errorhandler(404)
def page_not_found(_error):
    return _error_page(404, "Page not found", "That page doesn't exist, or it has moved.")


@app.errorhandler(403)
def forbidden(_error):
    return _error_page(403, "No access", "You don't have access to that page.")


@app.errorhandler(500)
def server_error(_error):
    return _error_page(500, "Something went wrong", "We couldn't load that page. Please try again.")


@app.get("/logout")
def logout():
    clear_user_session()
    clear_admin_session()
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


def render_wrapped(stats, start, end, **extra):
    busiest = stats["most_active_month"]
    busiest_label = calendar.month_name[int(busiest["month"][5:7])] if busiest else None
    return render_template(
        "wrapped.html",
        stats=stats,
        period_info=period_info(start, end),
        busiest_month_label=busiest_label,
        vibe=get_vibe(stats),
        summary=summary_highlights(stats),
        **extra,
    )


@app.get("/wrapped")
@user_required
def wrapped():
    # Only ever the signed-in student's own data: the id comes from the session, never from the request.
    if not wrapped_enabled():
        abort(404)
    db = get_db()
    start, end = get_wrapped_range(db)
    stats = get_wrapped_stats(
        db, session.get("user_id"), get_current_time(), tz=get_studio_tzinfo(), start=start, end=end
    )
    return render_wrapped(stats, start, end)


@app.get("/admin/wrapped/preview")
@admin_required
def admin_wrapped_preview():
    """Read-only admin preview of the Wrapped story: made-up test data, or one student's real figures.

    Works while Wrapped is switched off for students. Writes nothing.
    """
    db = get_db()
    start, end = get_wrapped_range(db)
    back = url_for("admin_studio_overview") + "#wrapped"
    student_raw = request.args.get("student", "").strip()
    if student_raw:
        member = None
        if student_raw.isdigit():
            member = db.execute(
                "SELECT id, full_name FROM users WHERE id = ? AND role IN ('user', 'instructor')",
                (int(student_raw),),
            ).fetchone()
        if not member:
            flash("Choose a student from the list to preview their Wrapped.", "error")
            return redirect(back)
        stats = get_wrapped_stats(
            db, member["id"], get_current_time(), tz=get_studio_tzinfo(), start=start, end=end
        )
        app.logger.info("Admin %s previewed Wrapped for user %s", session.get("user_id"), member["id"])
        label = member["full_name"]
    else:
        variant = request.args.get("sample", "full")
        if variant not in SAMPLE_VARIANTS:
            variant = "full"
        stats = sample_wrapped_stats(start, end, variant)
        label = {"full": "test data", "new": "test data, new member", "empty": "test data, no activity"}[variant]
    return render_wrapped(stats, start, end, preview={"label": label}, close_href=back)


@app.get("/user/account")
@user_required
def user_account():
    db = get_db()
    active_tab = request.args.get("tab", "dashboard").strip()
    if active_tab not in {"dashboard", "info", "myinfo", "membership", "dictionary", "classes", "bingo"}:
        active_tab = "dashboard"
    info_view = request.args.get("info_view", "basic").strip()
    if info_view not in {"basic", "oracol"}:
        info_view = "basic"

    if active_tab == "dashboard":
        studio = db.execute("SELECT * FROM studio WHERE id = 1").fetchone()
        return render_template(
            "user_dashboard.html",
            studio=studio,
            wrapped_banner_enabled=wrapped_enabled(),
            wrapped_edition=period_info(*get_wrapped_range(db))["edition"],
            **build_user_dashboard_context(db, session.get("user_id"), session.get("user_email")),
        )

    if active_tab == "myinfo":
        my_info_profile = db.execute(
            """
            SELECT id, full_name, email, preferred_name, date_of_birth, gender,
                   pole_start_date, studio_start_date, aerial_experience,
                   instructor_attention_notes
            FROM users WHERE id = ?
            """,
            (session.get("user_id"),),
        ).fetchone()
        if not my_info_profile:
            clear_user_session()
            flash("Your account could not be found. Please log in again.", "error")
            return redirect(url_for("login"))
        terms_status = get_user_terms_status(db, session.get("user_id"))
        for key in terms_status:
            terms_status[key]["accepted_label"] = format_accepted_label(terms_status[key]["accepted_at"])
            terms_status[key]["text"] = get_terms_text(db, key)
        notifications_available = student_notifications_enabled()
        notification_row = _member_notification_row(db, user_id=session.get("user_id"))
        device_count = db.execute(
            "SELECT COUNT(*) FROM push_subscriptions WHERE user_id = ?", (session.get("user_id"),)
        ).fetchone()[0]
        return render_template(
            "user_account.html",
            active_user_tab="myinfo",
            my_info_profile=my_info_profile,
            gender_options=["female", "male", "non-binary", "prefer not to say"],
            terms_status=terms_status,
            notifications_available=notifications_available,
            email_notifications_on=bool(notification_row and notification_row["notifications_opt_in"]),
            device_notifications_on=bool(notification_row and notification_row["device_notifications_opt_in"]),
            device_count=device_count,
            push_configured=push_is_configured(),
            push_public_key=push_vapid_public_key(),
            push_preferences=get_push_preferences(db, session.get("user_id")),
        )

    if active_tab == "bingo":
        bingo_squares = get_user_bingo_state(db, session.get("user_id"))
        completed_count = sum(1 for sq in bingo_squares if sq["is_completed"])
        remaining_count = BINGO_SIZE - completed_count
        has_four = _bingo_has_four_in_a_row({sq["index"] for sq in bingo_squares if sq["is_completed"]})
        return render_template(
            "user_account.html",
            active_user_tab="bingo",
            bingo_resets_left=get_bingo_resets_left(db, session.get("user_id")),
            bingo_resets_max=BINGO_RESETS_PER_MONTH,
            bingo_squares=bingo_squares,
            bingo_total=BINGO_SIZE,
            bingo_completed=completed_count,
            bingo_remaining=remaining_count,
            bingo_has_bingo=has_four,
        )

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

    active_memberships = db.execute(
        """
        SELECT id, price_option_id, membership_name, availability_window, classes_count, classes_used_offset, start_date, end_date,
               COALESCE(category, 'pole_sport') AS category
        FROM user_memberships
        WHERE user_id = ? AND status = 'active'
        ORDER BY id DESC
        """,
        (session.get("user_id"),),
    ).fetchall()

    # Keep backward-compat single var for other parts of the template
    active_membership = active_memberships[0] if active_memberships else None

    active_membership_classes_left = None
    active_memberships_with_classes = []
    for mem in active_memberships:
        remaining_classes, total_classes = compute_membership_classes_left(
            db,
            session.get("user_email", ""),
            mem,
        )
        active_memberships_with_classes.append({
            "membership_name": mem["membership_name"],
            "availability_window": mem["availability_window"],
            "end_date": mem["end_date"],
            "category": mem["category"],
            "classes_left": f"{remaining_classes}/{total_classes}",
        })
    if active_memberships_with_classes:
        active_membership_classes_left = active_memberships_with_classes[0]["classes_left"]

    past_memberships = db.execute(
        """
        SELECT membership_name, availability_window, classes_count, start_date, end_date, status
        FROM user_memberships
        WHERE user_id = ? AND status IN ('past', 'inactive')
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
        SELECT e.id, c.id AS class_id, c.title, c.start_time, c.duration_minutes, c.instructor, c.is_event, e.status, e.user_notes
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE e.participant_email = ? COLLATE NOCASE
        ORDER BY c.start_time ASC
        """,
        (session.get("user_email", ""),),
    ).fetchall()

    upcoming_enrollments = []
    past_enrollments = []
    upcoming_events = []
    past_events = []
    now_value = get_current_time()
    for row in enrollment_rows:
        item = dict(row)
        class_start = parse_class_time(row["start_time"])
        item["formatted_time"] = class_start.strftime("%Y-%m-%d %H:%M")
        class_end = class_start + timedelta(minutes=row["duration_minutes"] or 90)
        item["short_date_label"] = f"{class_start.strftime('%a')} {class_start.day} {class_start.strftime('%b')}"
        item["time_range"] = f"{class_start.strftime('%H:%M')}\u2013{class_end.strftime('%H:%M')}"
        instructor_name = (row["instructor"] or "").strip()
        item["instructor_label"] = instructor_name if instructor_name and instructor_name != "Staff" else ""
        is_event = bool(row["is_event"])
        if class_start < now_value:
            if is_event:
                past_events.append(item)
            else:
                past_enrollments.append(item)
        else:
            item["can_drop"] = (class_start - now_value) > timedelta(hours=4)
            if is_event:
                upcoming_events.append(item)
            else:
                upcoming_enrollments.append(item)

    attendance_lists_by_class = {}
    upcoming_class_ids = [item["class_id"] for item in upcoming_enrollments] + [item["class_id"] for item in upcoming_events]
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
    for item in upcoming_events:
        item["attendance_list"] = attendance_lists_by_class.get(item["class_id"], [])

    moves_by_category = get_pole_moves_by_category(viewer_user_id=session.get("user_id"))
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

    shared_photos_map = {}
    own_photos_map = {}
    for category_moves in moves_by_category.values():
        for move in category_moves:
            if move["shared_photos"]:
                shared_photos_map[move["id"]] = move["shared_photos"]
            if move["user_own_photos"]:
                own_photos_map[move["id"]] = move["user_own_photos"]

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

    training_requests = []
    if active_tab == "classes":
        pending = get_open_training_requests(db, status="pending", requester_user_id=session.get("user_id"))
        approved = get_open_training_requests(db, status="approved", requester_user_id=session.get("user_id"))
        training_requests = pending + approved
        now_value = get_current_time()
        for item in training_requests:
            try:
                is_future = datetime.fromisoformat(item["start_time"]) > now_value
            except ValueError:
                is_future = False
            # Bookings an admin added for the member are saved already decided (decided_at == created_at); only the
            # member's own requests can be changed by the member.
            item["member_can_edit"] = is_future and item["decided_at"] != item["created_at"]

    return render_template(
        "user_account.html",
        active_user_tab=active_tab,
        info_view=info_view,
        user_profile=user_profile,
        platform_start_label=platform_start_label,
        upcoming_enrollments=upcoming_enrollments,
        past_enrollments=past_enrollments,
        upcoming_events=upcoming_events,
        past_events=past_events,
        training_requests=training_requests,
        pole_categories=get_pole_categories(),
        pole_moves_by_category=moves_by_category,
        move_status_map=move_status_map,
        status_lists=status_lists,
        diary_stats=diary_stats,
        shared_photos_map=shared_photos_map,
        own_photos_map=own_photos_map,
        ux_basic_fields=basic_fields,
        ux_oracol_fields=oracol_fields,
        ux_basic_custom_values=custom_values.get("basic", {}),
        ux_oracol_custom_values=custom_values.get("oracol", {}),
        ux_basic_has_injuries=any(item["field_key"] == "has_injuries" for item in basic_fields),
        ux_basic_builtin_keys=get_builtin_user_experience_keys("basic"),
        ux_oracol_builtin_keys=get_builtin_user_experience_keys("oracol"),
        active_membership=active_membership,
        active_membership_classes_left=active_membership_classes_left,
        active_memberships_with_classes=active_memberships_with_classes,
        past_memberships=past_memberships,
        membership_options=membership_options,
    )


# --- Placeholder pages for upcoming sections ---------------------------------
# Each requires login (any role). Renders the shared "Coming Soon" template.

def _placeholder_or_login(title, subtitle=""):
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next=request.path))
    return render_template("coming_soon.html", page_title=title, page_subtitle=subtitle)


@app.get("/classes-events")
def classes_events():
    return admin_class_overview()


@app.get("/memberships")
def memberships_page():
    db = get_db()
    all_options = [
        o for o in get_price_options()
        if (o["name"] or "").strip().lower() != "firemsn pass"
    ]
    membership_options = [o for o in all_options if o["is_membership"]]
    drop_in_options   = [o for o in all_options if not o["is_membership"]]
    deals = get_deals(db, only_active=True)

    # Active count per plan
    active_rows = db.execute(
        "SELECT price_option_id, COUNT(*) AS cnt FROM user_memberships WHERE status='active' GROUP BY price_option_id"
    ).fetchall()
    active_by_plan = {r["price_option_id"]: r["cnt"] for r in active_rows}

    # Admin stats
    today_iso = datetime.utcnow().date().isoformat()
    week_end_iso = (datetime.utcnow().date() + timedelta(days=7)).isoformat()
    expiring_this_week = db.execute(
        "SELECT COUNT(*) FROM user_memberships WHERE status='active' AND end_date IS NOT NULL AND end_date >= ? AND end_date < ?",
        (today_iso, week_end_iso),
    ).fetchone()[0]
    recently_activated = db.execute(
        "SELECT COUNT(*) FROM user_memberships WHERE status='active' AND start_date IS NOT NULL AND start_date >= ?",
        ((datetime.utcnow().date() - timedelta(days=7)).isoformat(),),
    ).fetchone()[0]
    active_plan_count = db.execute(
        "SELECT COUNT(*) FROM user_memberships WHERE status='active'"
    ).fetchone()[0]

    return render_template(
        "memberships_public.html",
        membership_options=membership_options,
        drop_in_options=drop_in_options,
        deals=deals,
        active_by_plan=active_by_plan,
        expiring_this_week=expiring_this_week,
        recently_activated=recently_activated,
        active_plan_count=active_plan_count,
        class_types=db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall(),
    )


@app.get("/diary")
def my_diary():
    return _placeholder_or_login(
        "My Pole Diary",
        "Track your moves, progress and personal notes. Coming soon.",
    )


def _ago_label(created_at, now_value):
    """Short relative label for a UTC ISO timestamp ("3h ago")."""
    try:
        delta = now_value - datetime.fromisoformat(created_at)
    except (TypeError, ValueError):
        return ""
    if delta.days >= 1:
        return f"{delta.days}d ago"
    if delta.seconds >= 3600:
        return f"{delta.seconds // 3600}h ago"
    if delta.seconds >= 60:
        return f"{delta.seconds // 60}m ago"
    return "just now"


def _community_pulse(db, viewer_id, role, celebrations_limit=12, wins_limit=6):
    """Celebrations, wins, studio events, event suggestions and stats.

    Shared by the Community page and the admin People landing."""
    # --- Celebrations feed ---
    celebration_rows = db.execute(
        """
        SELECT c.id, c.body, c.created_at,
               u.preferred_name, u.full_name, u.email
        FROM community_celebrations c
        JOIN users u ON u.id = c.user_id
        ORDER BY datetime(c.created_at) DESC
        LIMIT ?
        """,
        (celebrations_limit,),
    ).fetchall()
    celebration_ids = [row["id"] for row in celebration_rows]
    likes_count_by_id = {}
    viewer_likes_set = set()
    if celebration_ids:
        ph = ",".join("?" for _ in celebration_ids)
        count_rows = db.execute(
            f"""
            SELECT celebration_id, COUNT(*) AS count
            FROM community_celebration_likes
            WHERE celebration_id IN ({ph})
            GROUP BY celebration_id
            """,
            celebration_ids,
        ).fetchall()
        likes_count_by_id = {row["celebration_id"]: row["count"] for row in count_rows}
        if viewer_id:
            viewer_rows = db.execute(
                f"SELECT celebration_id FROM community_celebration_likes WHERE celebration_id IN ({ph}) AND user_id = ?",
                [*celebration_ids, viewer_id],
            ).fetchall()
            viewer_likes_set = {row["celebration_id"] for row in viewer_rows}

    now_value = datetime.utcnow()
    celebration_entries = []
    for row in celebration_rows:
        display_name = (row["preferred_name"] or row["full_name"] or row["email"] or "User").strip()
        ago_label = _ago_label(row["created_at"], now_value)
        celebration_entries.append({
            "id": row["id"],
            "display_name": display_name,
            "body": row["body"],
            "created_at": row["created_at"] or "",
            "ago_label": ago_label,
            "like_count": likes_count_by_id.get(row["id"], 0),
            "viewer_has_liked": row["id"] in viewer_likes_set,
        })

    # --- Wins of the week ---
    viewer_uid = session.get("user_id") or session.get("admin_user_id")
    win_rows = db.execute(
        """
        SELECT w.id, w.title, w.created_at,
               u.preferred_name, u.full_name, u.email,
               COUNT(wl.user_id) AS like_count
        FROM community_wins w
        JOIN users u ON u.id = w.user_id
        LEFT JOIN community_win_likes wl ON wl.win_id = w.id
        WHERE datetime(w.created_at) >= datetime('now', '-7 days')
        GROUP BY w.id
        ORDER BY datetime(w.created_at) DESC
        LIMIT ?
        """,
        (wins_limit,),
    ).fetchall()
    wins_entries = []
    for row in win_rows:
        display_name = (row["preferred_name"] or row["full_name"] or row["email"] or "User").strip()
        viewer_has_clapped = False
        if viewer_uid:
            viewer_has_clapped = bool(db.execute(
                "SELECT 1 FROM community_win_likes WHERE win_id=? AND user_id=?",
                (row["id"], viewer_uid)
            ).fetchone())
        wins_entries.append({
            "id": row["id"],
            "display_name": display_name,
            "title": row["title"],
            "created_at": row["created_at"] or "",
            "ago_label": _ago_label(row["created_at"], datetime.utcnow()),
            "like_count": row["like_count"] or 0,
            "viewer_has_clapped": viewer_has_clapped,
        })

    # --- Upcoming studio events (event-type classes only, next 30 days), same cards as Home ---
    now_local = get_current_time()
    horizon = now_local + timedelta(days=30)
    upcoming_events = []
    for item in get_schedule_rows():
        if item["is_past"] or not item.get("is_event"):
            continue
        try:
            if parse_class_time(item["start_time"]) > horizon:
                continue
            upcoming_events.append(_home_class_card(item, now_local))
        except Exception:
            continue
        if len(upcoming_events) == 6:
            break

    # --- Event suggestions (admins see all pending; users see their own) ---
    if role == "admin":
        suggestion_rows = db.execute(
            """
            SELECT s.id, s.title, s.description, s.preferred_date, s.preferred_time, s.status, s.created_at,
                   u.preferred_name, u.full_name, u.email
            FROM community_event_suggestions s
            JOIN users u ON u.id = s.user_id
            ORDER BY CASE s.status WHEN 'pending' THEN 0 WHEN 'reviewed' THEN 1 ELSE 2 END,
                     datetime(s.created_at) DESC
            LIMIT 20
            """
        ).fetchall()
    else:
        suggestion_rows = db.execute(
            """
            SELECT s.id, s.title, s.description, s.preferred_date, s.preferred_time, s.status, s.created_at,
                   u.preferred_name, u.full_name, u.email
            FROM community_event_suggestions s
            JOIN users u ON u.id = s.user_id
            WHERE s.user_id = ?
            ORDER BY datetime(s.created_at) DESC
            LIMIT 12
            """,
            (viewer_id,),
        ).fetchall()
    event_suggestions = []
    for row in suggestion_rows:
        display_name = (row["preferred_name"] or row["full_name"] or row["email"] or "User").strip()
        event_suggestions.append({
            "id": row["id"],
            "display_name": display_name,
            "title": row["title"],
            "description": row["description"] or "",
            "preferred_date": row["preferred_date"] or "",
            "preferred_time": row["preferred_time"] or "",
            "status": row["status"],
            "created_at": row["created_at"] or "",
            "ago_label": _ago_label(row["created_at"], datetime.utcnow()),
        })

    # --- Studio stats (real counts only) ---
    studio_stats = {
        "members": db.execute("SELECT COUNT(*) FROM users WHERE role = 'user'").fetchone()[0],
        "classes_30d": db.execute(
            """
            SELECT COUNT(*)
            FROM enrollments e
            JOIN classes c ON c.id = e.class_id
            WHERE e.status = 'enrolled'
              AND datetime(c.start_time) >= datetime('now', '-30 days')
              AND datetime(c.start_time) < datetime('now')
            """
        ).fetchone()[0],
        "moves_achieved": db.execute(
            "SELECT COUNT(*) FROM user_move_status WHERE status = 'achieved'"
        ).fetchone()[0],
    }

    return {
        "celebration_entries": celebration_entries,
        "wins_entries": wins_entries,
        "upcoming_events": upcoming_events,
        "event_suggestions": event_suggestions,
        "studio_stats": studio_stats,
    }


@app.get("/community")
def community():
    db = get_db()
    role = session.get("role")
    if role not in {"admin", "user", "instructor"}:
        return render_template("community_join.html")

    viewer_id = session.get("user_id") or session.get("admin_user_id")

    # --- Oracol Corner ---
    oracol_rows = db.execute(
        """
        SELECT id, full_name, preferred_name, email,
               spirit_animal, emotional_support_song, move_obsessed, move_humbles_weekly,
               signature_spin_energy, pole_alter_ego_name, post_class_ritual,
               pole_start_reason, younger_self_thoughts
        FROM users
        WHERE share_oracol_with_others = 1
        ORDER BY datetime(created_at) DESC
        LIMIT 6
        """
    ).fetchall()
    oracol_entries = []
    for row in oracol_rows:
        display_name = (row["preferred_name"] or row["full_name"] or row["email"] or "User").strip()
        oracol_entries.append({
            "id": row["id"],
            "display_name": display_name,
            "handle": "@" + (row["email"] or "member").split("@")[0],
            "spirit_animal": row["spirit_animal"] or "",
            "emotional_support_song": row["emotional_support_song"] or "",
            "move_obsessed": row["move_obsessed"] or "",
            "move_humbles_weekly": row["move_humbles_weekly"] or "",
            "signature_spin_energy": row["signature_spin_energy"] or "",
            "pole_alter_ego_name": row["pole_alter_ego_name"] or "",
            "post_class_ritual": row["post_class_ritual"] or "",
            "pole_start_reason": row["pole_start_reason"] or "",
            "younger_self_thoughts": row["younger_self_thoughts"] or "",
        })

    # --- Training Buddy Board ---
    buddy_rows = db.execute(
        """
        SELECT b.id, b.level, b.looking_for, b.availability, b.created_at,
               u.preferred_name, u.full_name, u.email
        FROM community_buddy_posts b
        JOIN users u ON u.id = b.user_id
        WHERE datetime(b.created_at) >= datetime('now', '-30 days')
        ORDER BY datetime(b.created_at) DESC
        LIMIT 6
        """
    ).fetchall()
    buddy_entries = []
    for row in buddy_rows:
        display_name = (row["preferred_name"] or row["full_name"] or row["email"] or "User").strip()
        buddy_entries.append({
            "id": row["id"],
            "display_name": display_name,
            "level": row["level"],
            "looking_for": row["looking_for"],
            "availability": row["availability"] or "",
        })

    pulse = _community_pulse(db, viewer_id, role, celebrations_limit=100, wins_limit=100)
    leaderboards = _stats_leaderboards(db) if role == "user" else {}

    return render_template(
        "community.html",
        **leaderboards,
        studio_stats=pulse["studio_stats"],
        oracol_entries=oracol_entries,
        celebration_entries=pulse["celebration_entries"],
        wins_entries=pulse["wins_entries"],
        buddy_entries=buddy_entries,
        upcoming_events=pulse["upcoming_events"],
        event_suggestions=pulse["event_suggestions"],
        viewer_is_user=(role == "user"),
        viewer_is_admin=(role == "admin"),
        buddy_levels=["Beginner", "Intermediate", "Advanced", "All levels"],
    )


@app.post("/community/celebrations")
def post_community_celebration():
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next=request.path))
    user_id = session.get("user_id") or session.get("admin_user_id")
    body = (request.form.get("body") or "").strip()
    if not body:
        flash("Add a short note to share.", "error")
        return redirect(url_for("community"))
    db = get_db()
    db.execute(
        "INSERT INTO community_celebrations (user_id, body, created_at) VALUES (?, ?, ?)",
        (user_id, body[:280], datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Shared with the community ✨", "success")
    return redirect(url_for("community"))


@app.post("/community/celebrations/<int:celebration_id>/like")
def like_community_celebration(celebration_id):
    if not session.get("user_id") and session.get("role") != "admin":
        return "", 401
    user_id = session.get("user_id") or session.get("admin_user_id")
    db = get_db()
    existing = db.execute(
        "SELECT 1 FROM community_celebration_likes WHERE celebration_id = ? AND user_id = ?",
        (celebration_id, user_id),
    ).fetchone()
    if existing:
        db.execute(
            "DELETE FROM community_celebration_likes WHERE celebration_id = ? AND user_id = ?",
            (celebration_id, user_id),
        )
    else:
        db.execute(
            "INSERT INTO community_celebration_likes (celebration_id, user_id, created_at) VALUES (?, ?, ?)",
            (celebration_id, user_id, datetime.utcnow().isoformat()),
        )
    db.commit()
    return "", 204


@app.post("/community/wins")
def post_community_win():
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next=request.path))
    user_id = session.get("user_id") or session.get("admin_user_id")
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Add a short win to celebrate.", "error")
        return redirect(url_for("community"))
    db = get_db()
    db.execute(
        "INSERT INTO community_wins (user_id, title, created_at) VALUES (?, ?, ?)",
        (user_id, title[:200], datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Your win is on the board!", "success")
    return redirect(url_for("community"))
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Add a short win to celebrate.", "error")
        return redirect(url_for("community"))
    db = get_db()
    db.execute(
        "INSERT INTO community_wins (user_id, title, created_at) VALUES (?, ?, ?)",
        (session.get("user_id"), title[:200], datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Your win is on the board!", "success")
    return redirect(url_for("community"))


@app.post("/community/wins/<int:win_id>/clap")
def clap_community_win(win_id):
    if not session.get("user_id") and session.get("role") != "admin":
        return "", 401
    user_id = session.get("user_id") or session.get("admin_user_id")
    db = get_db()
    existing = db.execute(
        "SELECT 1 FROM community_win_likes WHERE win_id=? AND user_id=?",
        (win_id, user_id)
    ).fetchone()
    if existing:
        db.execute("DELETE FROM community_win_likes WHERE win_id=? AND user_id=?", (win_id, user_id))
    else:
        db.execute(
            "INSERT INTO community_win_likes (win_id, user_id, created_at) VALUES (?,?,?)",
            (win_id, user_id, datetime.utcnow().isoformat())
        )
    db.commit()
    return "", 204


@app.post("/community/buddy-posts")
@user_required
def post_community_buddy_post():
    level = (request.form.get("level") or "").strip()
    looking_for = (request.form.get("looking_for") or "").strip()
    availability = (request.form.get("availability") or "").strip() or None
    if not level or not looking_for:
        flash("Please set your level and what you're looking for.", "error")
        return redirect(url_for("community"))
    db = get_db()
    db.execute(
        """
        INSERT INTO community_buddy_posts (user_id, level, looking_for, availability, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session.get("user_id"), level[:40], looking_for[:80], availability, datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Buddy request posted!", "success")
    return redirect(url_for("community"))


@app.post("/community/event-suggestions")
@user_required
def post_community_event_suggestion():
    title = (request.form.get("title") or "").strip()
    description = (request.form.get("description") or "").strip() or None
    preferred_date = (request.form.get("preferred_date") or "").strip() or None
    preferred_time = (request.form.get("preferred_time") or "").strip() or None
    if not title:
        flash("Please add a title for your event idea.", "error")
        return redirect(url_for("community") + "#event-suggestions")

    if preferred_date:
        try:
            datetime.fromisoformat(preferred_date)
        except ValueError:
            flash("Please pick a valid preferred date.", "error")
            return redirect(url_for("community") + "#event-suggestions")

    db = get_db()
    db.execute(
        """
        INSERT INTO community_event_suggestions (
            user_id, title, description, preferred_date, preferred_time, status, created_at
        ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            session.get("user_id"),
            title[:120],
            description[:600] if description else None,
            preferred_date,
            preferred_time,
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    flash("Event suggestion sent to the studio team. Thank you!", "success")
    return redirect(url_for("community") + "#event-suggestions")


@app.post("/admin/community/event-suggestions/<int:suggestion_id>/<decision>")
@admin_required
def admin_decide_event_suggestion(suggestion_id, decision):
    decision = (decision or "").strip().lower()
    next_raw = (request.form.get("next") or "").strip()
    back = next_raw if is_safe_local_path(next_raw) else url_for("community") + "#event-suggestions"
    if decision not in {"reviewed", "rejected", "pending"}:
        flash("Unknown decision.", "error")
        return redirect(back)
    db = get_db()
    updated = db.execute(
        """
        UPDATE community_event_suggestions
        SET status = ?, decided_at = ?, decided_by_user_id = ?
        WHERE id = ?
        """,
        (decision, datetime.utcnow().isoformat(), session.get("admin_user_id") or session.get("user_id"), suggestion_id),
    ).rowcount
    db.commit()
    if not updated:
        flash("Suggestion not found.", "error")
    else:
        flash(f"Suggestion marked as {decision}.", "success")
    return redirect(back)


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


GENDER_OPTIONS = {"female", "male", "non-binary", "prefer not to say"}

BINGO_DEFAULT_GOALS = [
    "Hold an Ayesha for 3 spins",
    "Do the Devil's Shuffle 5 times",
    "Do a basic seat drop",
    "Do a flip",
    "Climb the pole 3 times",
    "Hold a jasmine for 10 sec",
    "Do 5 fan kicks",
    "Practice a meathook",
    "Do a back hook spin",
    "Hold a basic invert",
    "Do 3 body rolls",
    "Try a shoulder roll",
    "Hold a pole sit for 15 sec",
    "Do a genie pose",
    "Practice a carousel spin",
    "Stretch your front split",
]
BINGO_SIZE = 16
BINGO_RESETS_PER_MONTH = 5


def get_bingo_resets_left(db, user_id):
    """Resets a member still has this calendar month (studio time)."""
    month_key = get_current_time().strftime("%Y-%m")
    used = db.execute(
        "SELECT COUNT(*) FROM bingo_resets WHERE user_id = ? AND month_key = ?",
        (user_id, month_key),
    ).fetchone()[0]
    return max(BINGO_RESETS_PER_MONTH - used, 0)

TERMS_KINDS = {
    "class": {
        "label": "Class attendance terms & conditions",
        "column": "class_terms_accepted_at",
        "description": "Please review and accept the studio's class attendance terms so we can book you into classes.",
    },
    "pt": {
        "label": "Personal training terms & conditions",
        "column": "pt_terms_accepted_at",
        "description": "Please review and accept the personal training terms before scheduling 1:1 sessions.",
    },
}

TERMS_TEXT = {
    "class": (
        "By accepting these terms you agree to attend Vertical Arts group classes safely and respectfully. "
        "You confirm that you have shared any relevant injuries or medical conditions with your instructor "
        "and that you are physically able to participate.\n\n"
        "You agree to follow instructor cues at all times, warm up properly, and never attempt a move outside "
        "your level without supervision. You understand that pole, aerial and movement training carry an inherent "
        "risk of injury, and you accept that risk while practising at the studio.\n\n"
        "Bookings must be made through the platform. Late drops (less than 4 hours before the class) will consume "
        "a class from your membership. No-shows are treated the same as late drops.\n\n"
        "You agree to arrive on time, in clean training attire, with bare skin in contact areas as required for grip. "
        "You also accept that the studio may use general class photos and videos for marketing unless you opt out "
        "in writing.\n\n"
        "You are responsible for your personal belongings while at the studio. The studio is not liable for lost or "
        "damaged items.\n\n"
        "If you breach the studio's safety rules or behave disrespectfully toward instructors or other members, "
        "your access to classes may be suspended without refund.\n\n"
        "By accepting, you confirm that you understand and agree to all of the above."
    ),
    "pt": (
        "These personal training terms apply to all 1:1 sessions booked with a Vertical Arts instructor. "
        "You confirm that you are medically cleared to train and that you will disclose any injuries, surgeries, "
        "pregnancies, or relevant conditions before each session.\n\n"
        "Personal training sessions are scheduled directly with your instructor. Cancellations must be made at "
        "least 24 hours in advance. Late cancellations or no-shows are charged in full.\n\n"
        "You agree to follow your instructor's programming and warm-up sequence. You accept the inherent risks of "
        "strength, flexibility and aerial training, and you accept full responsibility for your own choices during "
        "the session.\n\n"
        "You agree to pay the agreed fee in advance for each session or package. Packages are non-refundable but "
        "can be transferred to another member by written request and instructor approval.\n\n"
        "The studio is not liable for personal items left during personal training sessions. Sessions may be moved "
        "to an alternative time if the studio is unexpectedly closed; in that case, your session will be rescheduled "
        "at no extra cost.\n\n"
        "By accepting, you confirm that you understand and agree to all of the above."
    ),
}


def get_terms_text(db, kind):
    """Return terms text from DB, falling back to hardcoded default."""
    row = db.execute("SELECT text FROM studio_terms WHERE kind = ?", (kind,)).fetchone()
    if row:
        return row["text"]
    return TERMS_TEXT.get(kind, "")


def get_user_terms_status(db, user_id):
    if not user_id:
        return {key: {"label": meta["label"], "accepted_at": None, "description": meta["description"]} for key, meta in TERMS_KINDS.items()}
    columns = ", ".join(meta["column"] for meta in TERMS_KINDS.values())
    row = db.execute(f"SELECT {columns} FROM users WHERE id = ?", (user_id,)).fetchone()
    status = {}
    for key, meta in TERMS_KINDS.items():
        accepted_at = (row[meta["column"]] if row else None) or None
        status[key] = {
            "label": meta["label"],
            "description": meta["description"],
            "accepted_at": accepted_at,
            "is_accepted": bool(accepted_at),
        }
    return status


def format_accepted_label(value):
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).strftime("%d %b %Y")
    except ValueError:
        return str(value)[:10]


OPEN_TRAINING_DURATION_HOURS = 1.5
OPEN_TRAINING_MIN_PARTICIPANTS = 2  # including requester
OPEN_TRAINING_MAX_PARTICIPANTS = 4  # including requester
OPEN_TRAINING_OPEN_HOUR = 8
OPEN_TRAINING_CLOSE_HOUR = 22
OPEN_TRAINING_STEP_MINUTES = 5
OPEN_TRAINING_BOOKING_DAYS_AHEAD = 28
OPEN_TRAINING_MIN_LEAD_MINUTES = 30


def get_open_training_busy_intervals(db, ignore_request_id=None):
    """Every occupied interval: classes, pending/approved Open Training and studio bookings by an admin.

    Each is (start, end, kind, label). ignore_request_id leaves out one request (used when that request is moved).
    """
    # An approved request already has its own interval below, so the class created for it is skipped here.
    request_class_ids = {
        row["approved_class_id"]
        for row in db.execute("SELECT approved_class_id FROM open_training_requests WHERE approved_class_id IS NOT NULL").fetchall()
    }
    intervals = []
    for class_item in get_schedule_rows(include_private=True):
        if class_item.get("id") in request_class_ids:
            continue
        try:
            class_start = parse_class_time(class_item["start_time"])
            duration = int(class_item.get("duration_minutes") or 90)
        except (KeyError, TypeError, ValueError):
            continue
        if (class_item.get("class_type") or "").strip().lower() == "open training":
            is_open = class_item.get("enrollment_status") == "open"
            kind, label = ("ot_open", "Open training (open)") if is_open else ("blocked", "Busy")
        else:
            kind, label = "class", class_item.get("title") or "Class"
        intervals.append((class_start, class_start + timedelta(minutes=duration), kind, label))

    for status in ("pending", "approved"):
        for request_item in get_open_training_requests(db, status=status):
            if request_item["id"] == ignore_request_id:
                continue
            try:
                request_start = datetime.fromisoformat(request_item["start_time"])
            except (TypeError, ValueError):
                continue
            # Members only learn that a closed training is happening, not what it is: it shows as busy.
            kind, label = ("ot_open", "Open training (open)") if request_item["is_open"] else ("blocked", "Busy")
            intervals.append((request_start, request_start + timedelta(hours=OPEN_TRAINING_DURATION_HOURS), kind, label))

    # Time the studio has been booked by an admin: shown to members as "Busy", never bookable.
    for block in db.execute("SELECT start_time, end_time FROM studio_blocks").fetchall():
        try:
            intervals.append((datetime.fromisoformat(block["start_time"]), datetime.fromisoformat(block["end_time"]), "blocked", "Busy"))
        except (TypeError, ValueError):
            continue
    return intervals


ADMIN_CAL_PX_PER_HOUR = 84


def build_admin_week_calendar(db, week_start):
    """One timeline lane per day for the admin: classes, open trainings (with who) and studio bookings.

    Every block carries a ``detail`` dict for the popup: a heading, rows of facts, links and admin actions.
    """
    open_min, close_min = OPEN_TRAINING_OPEN_HOUR * 60, OPEN_TRAINING_CLOSE_HOUR * 60
    now_value = get_current_time()
    week_end = week_start + timedelta(days=7)
    items = []  # dicts: start, end, kind, title, sub, detail

    def when_label(start_dt, end_dt):
        return f"{start_dt.strftime('%a')} {start_dt.day} {start_dt.strftime('%b')} \u00b7 {start_dt.strftime('%H:%M')}\u2013{end_dt.strftime('%H:%M')}"

    request_class_ids = {
        row["approved_class_id"]
        for row in db.execute("SELECT approved_class_id FROM open_training_requests WHERE approved_class_id IS NOT NULL").fetchall()
    }
    attendees = {}
    for row in db.execute(
        "SELECT class_id, participant_name FROM enrollments WHERE status = 'enrolled' ORDER BY id"
    ).fetchall():
        attendees.setdefault(row["class_id"], []).append(row["participant_name"])
    for class_item in get_schedule_rows():
        if class_item.get("id") in request_class_ids:
            continue
        try:
            start_dt = parse_class_time(class_item["start_time"])
            end_dt = start_dt + timedelta(minutes=int(class_item.get("duration_minutes") or 90))
        except (KeyError, TypeError, ValueError):
            continue
        is_ot = (class_item.get("class_type") or "").strip().lower() == "open training"
        if is_ot:
            is_open = class_item.get("enrollment_status") == "open"
            kind, title = ("ot_open" if is_open else "ot_closed"), f"Open training ({'open' if is_open else 'closed'})"
        else:
            kind, title = "class", class_item.get("title") or "Class"
        rows = [("When", when_label(start_dt, end_dt))]
        if class_item.get("instructor") and not is_ot:
            rows.append(("Instructor", class_item["instructor"]))
        if class_item.get("class_type"):
            rows.append(("Type", class_item["class_type"] + (f" \u00b7 {class_item['class_level']}" if class_item.get("class_level") else "")))
        rows.append(("Booked", f"{class_item['enrolled_count']} of {class_item['capacity']}" + (f" \u00b7 {class_item['waiting_count']} waiting" if class_item["waiting_count"] else "")))
        rows.append(("Enrollment", "Open" if class_item["is_open"] else "Closed"))
        if attendees.get(class_item["id"]):
            rows.append(("Who", ", ".join(attendees[class_item["id"]])))
        items.append({
            "start": start_dt, "end": end_dt, "kind": kind, "title": title, "sub": "",
            "detail": {
                "heading": title, "rows": rows,
                "links": [("Attendance", url_for("admin_attendance", class_id=class_item["id"])),
                          ("Plan this class", url_for("admin_plan_class", class_id=class_item["id"]))],
            },
        })
    for status in ("pending", "approved"):
        for req in get_open_training_requests(db, status=status):
            try:
                start_dt = datetime.fromisoformat(req["start_time"])
            except (TypeError, ValueError):
                continue
            end_dt = start_dt + timedelta(hours=OPEN_TRAINING_DURATION_HOURS)
            name = req["requester_name"] or req["requester_email"] or ""
            title = f"Open training ({'open' if req['is_open'] else 'closed'})"
            people = [name] + [p["full_name"] or p["email"] for p in req["participants"]]
            rows = [
                ("When", when_label(start_dt, end_dt)),
                ("Requested by", name),
                ("Status", "Waiting for you" if status == "pending" else "Approved"),
                ("Who", ", ".join(people) + (f" + {req['guest_count']} guest{'s' if req['guest_count'] != 1 else ''}" + (f" ({req['guest_names']})" if req["guest_names"] else "") if req["guest_count"] else "")),
                ("Others can join", "Yes, up to " + str(OPEN_TRAINING_MAX_PARTICIPANTS - 1) + " more" if req["is_open"] else "No, closed"),
            ]
            if req["notes"]:
                rows.append(("Note", req["notes"]))
            detail = {
                "heading": title, "rows": rows, "links": [],
                "manage": {"id": req["id"], "start_time": req["start_time"], "is_open": req["is_open"], "notes": req["notes"] or ""},
            }
            if status == "pending":
                detail["decide_request_id"] = req["id"]
            elif req["approved_class_id"]:
                detail["links"].append(("View bookings", url_for("admin_attendance", class_id=req["approved_class_id"])))
            items.append({
                "start": start_dt, "end": end_dt, "kind": "ot_open" if req["is_open"] else "ot_closed",
                "title": title, "sub": name + (" \u00b7 pending" if status == "pending" else ""), "detail": detail,
            })
    for block in db.execute("SELECT id, start_time, end_time, note FROM studio_blocks").fetchall():
        try:
            start_dt, end_dt = datetime.fromisoformat(block["start_time"]), datetime.fromisoformat(block["end_time"])
        except (TypeError, ValueError):
            continue
        rows = [("When", when_label(start_dt, end_dt))]
        if block["note"]:
            rows.append(("Note", block["note"]))
        items.append({
            "start": start_dt, "end": end_dt, "kind": "blocked", "title": block["note"] or "Studio booked", "sub": "Busy",
            "detail": {"heading": "Studio booked", "rows": rows + [("Members see", "Busy")], "links": [], "remove_block_id": block["id"]},
        })

    days = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        blocks, track_ends = [], []
        for item in sorted((i for i in items if i["start"].date() == day), key=lambda i: i["start"]):
            start_dt, end_dt = item["start"], item["end"]
            s_min = max(start_dt.hour * 60 + start_dt.minute, open_min)
            e_min = min(end_dt.hour * 60 + end_dt.minute if end_dt.date() == day else 24 * 60, close_min)
            if e_min <= s_min:
                continue
            track = next((i for i, end in enumerate(track_ends) if end <= s_min), len(track_ends))
            if track == len(track_ends):
                track_ends.append(e_min)
            else:
                track_ends[track] = e_min
            blocks.append({
                "left": round((s_min - open_min) / 60 * ADMIN_CAL_PX_PER_HOUR),
                "width": max(round((e_min - s_min) / 60 * ADMIN_CAL_PX_PER_HOUR) - 3, 24),
                "track": track,
                "kind": item["kind"],
                "title": item["title"],
                "sub": item["sub"],
                "time": f"{start_dt.strftime('%H:%M')}\u2013{end_dt.strftime('%H:%M')}",
                "past": end_dt <= now_value,
                "detail": item["detail"],
            })
        days.append({
            "date": day.isoformat(),
            "weekday": day.strftime("%a"),
            "day": day.day,
            "is_today": day == now_value.date(),
            "tracks": max(len(track_ends), 1),
            "blocks": blocks,
        })
    first, last = week_start, week_end - timedelta(days=1)
    return {
        "days": days,
        "hours": [f"{h:02d}" for h in range(OPEN_TRAINING_OPEN_HOUR, OPEN_TRAINING_CLOSE_HOUR + 1)],
        "px_per_hour": ADMIN_CAL_PX_PER_HOUR,
        "width": (OPEN_TRAINING_CLOSE_HOUR - OPEN_TRAINING_OPEN_HOUR) * ADMIN_CAL_PX_PER_HOUR,
        "label": f"{first.day} {first.strftime('%b')} \u2013 {last.day} {last.strftime('%b')}",
        "prev": (week_start - timedelta(days=7)).isoformat(),
        "next": week_end.isoformat(),
        "is_current": week_start == get_week_start_for_date(now_value.date()),
    }


def open_training_slot_is_available(db, start_dt, ignore_request_id=None):
    now_value = get_current_time()
    if start_dt < now_value + timedelta(minutes=OPEN_TRAINING_MIN_LEAD_MINUTES):
        return False
    if start_dt.second or start_dt.microsecond or start_dt.minute % OPEN_TRAINING_STEP_MINUTES:
        return False

    end_dt = start_dt + timedelta(hours=OPEN_TRAINING_DURATION_HOURS)
    day_open = datetime.combine(start_dt.date(), datetime.min.time()).replace(hour=OPEN_TRAINING_OPEN_HOUR)
    day_close = datetime.combine(start_dt.date(), datetime.min.time()).replace(hour=OPEN_TRAINING_CLOSE_HOUR)
    if start_dt < day_open or end_dt > day_close:
        return False

    for busy_start, busy_end, _kind, _label in get_open_training_busy_intervals(db, ignore_request_id):
        if start_dt < busy_end and end_dt > busy_start:
            return False
    return True


def build_open_training_timeline(db):
    """Data for the draggable 90-minute timeline: bookable days + busy blocks per day."""
    now_value = get_current_time()
    today = now_value.date()
    busy_by_day = {}
    for busy_start, busy_end, kind, label in get_open_training_busy_intervals(db):
        if busy_end <= now_value or busy_start.date() > today + timedelta(days=OPEN_TRAINING_BOOKING_DAYS_AHEAD):
            continue
        busy_by_day.setdefault(busy_start.date().isoformat(), []).append(
            {
                "start": busy_start.strftime("%H:%M"),
                "end": busy_end.strftime("%H:%M"),
                "kind": kind,
                "label": label,
            }
        )

    days = []
    for offset in range(OPEN_TRAINING_BOOKING_DAYS_AHEAD + 1):
        day = today + timedelta(days=offset)
        days.append(
            {
                "date": day.isoformat(),
                "weekday": day.strftime("%a"),
                "label": day.strftime("%d %b"),
                "busy": sorted(busy_by_day.get(day.isoformat(), []), key=lambda item: item["start"]),
            }
        )
    return {
        "days": days,
        "open_hour": OPEN_TRAINING_OPEN_HOUR,
        "close_hour": OPEN_TRAINING_CLOSE_HOUR,
        "step_minutes": OPEN_TRAINING_STEP_MINUTES,
        "duration_minutes": int(OPEN_TRAINING_DURATION_HOURS * 60),
        "min_lead_minutes": OPEN_TRAINING_MIN_LEAD_MINUTES,
        "now": now_value.strftime("%Y-%m-%dT%H:%M"),
    }


def list_user_options(db, exclude_user_id=None):
    return db.execute(
        """
        SELECT id, full_name, email
        FROM users
        WHERE role IN ('user', 'instructor') AND id != COALESCE(?, -1)
        ORDER BY full_name COLLATE NOCASE, email
        """,
        (exclude_user_id,),
    ).fetchall()


def _parse_open_training_start(date_str, time_str):
    date_str = (date_str or "").strip()
    time_str = (time_str or "").strip()
    if not date_str or not time_str:
        return None
    try:
        return datetime.fromisoformat(f"{date_str}T{time_str}")
    except ValueError:
        return None


def get_open_training_requests(db, status=None, requester_user_id=None):
    where = []
    params = []
    if status:
        where.append("r.status = ?")
        params.append(status)
    if requester_user_id:
        where.append("r.requester_user_id = ?")
        params.append(requester_user_id)
    sql = """
        SELECT r.id, r.requester_user_id, r.start_time, r.status, r.notes,
               r.created_at, r.decided_at, r.approved_class_id, r.price_ron,
               r.guest_count, r.guest_names, r.is_open,
               u.full_name AS requester_name, u.email AS requester_email
        FROM open_training_requests r
        JOIN users u ON u.id = r.requester_user_id
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY datetime(r.start_time) ASC, r.id ASC"
    rows = db.execute(sql, params).fetchall()
    if not rows:
        return []
    ids = [row["id"] for row in rows]
    placeholders = ",".join("?" for _ in ids)
    participant_rows = db.execute(
        f"""
        SELECT p.request_id, u.id, u.full_name, u.email
        FROM open_training_request_participants p
        JOIN users u ON u.id = p.user_id
        WHERE p.request_id IN ({placeholders})
        ORDER BY u.full_name COLLATE NOCASE
        """,
        ids,
    ).fetchall()
    participants_by_request = {}
    for row in participant_rows:
        participants_by_request.setdefault(row["request_id"], []).append(
            {"id": row["id"], "full_name": row["full_name"], "email": row["email"]}
        )
    out = []
    for row in rows:
        item = dict(row)
        try:
            start_dt = datetime.fromisoformat(row["start_time"])
            item["date_label"] = start_dt.strftime("%a, %d %b %Y")
            item["short_date_label"] = f"{start_dt.strftime('%a')} {start_dt.day} {start_dt.strftime('%b')}"
            item["time_label"] = start_dt.strftime("%H:%M")
            item["end_time_label"] = (start_dt + timedelta(hours=OPEN_TRAINING_DURATION_HOURS)).strftime("%H:%M")
        except ValueError:
            item["date_label"] = row["start_time"][:10]
            item["short_date_label"] = row["start_time"][:10]
            item["time_label"] = row["start_time"][11:16]
            item["end_time_label"] = ""
        item["participants"] = participants_by_request.get(row["id"], [])
        out.append(item)
    return out


def get_user_bingo_state(db, user_id):
    # Auto-assign a card if this user has none, and top up cards that have fewer than BINGO_SIZE squares
    on_card = db.execute(
        "SELECT COUNT(*) FROM user_bingo_cards WHERE user_id=?", (user_id,)
    ).fetchone()[0]
    if on_card < BINGO_SIZE:
        _assign_bingo_card(db, user_id)
        db.commit()

    # Load card from user_bingo_cards joined with bingo_items
    card_rows = db.execute(
        """
        SELECT ubc.position, bi.text,
               (SELECT 1 FROM user_bingo_state ubs
                WHERE ubs.user_id = ubc.user_id AND ubs.square_index = ubc.position
                  AND ubs.is_completed = 1) AS is_completed,
               (SELECT 1 FROM user_bingo_checked ubch
                WHERE ubch.user_id = ubc.user_id AND ubch.bingo_item_id = ubc.bingo_item_id) AS checked_old
        FROM user_bingo_cards ubc
        JOIN bingo_items bi ON bi.id = ubc.bingo_item_id
        WHERE ubc.user_id = ?
        ORDER BY ubc.position ASC
        """,
        (user_id,),
    ).fetchall()

    # Fallback to shared pool if user_bingo_cards is still empty (no items in pool)
    if not card_rows:
        bingo_item_rows = db.execute(
            "SELECT text FROM bingo_items ORDER BY sort_order ASC, id ASC"
        ).fetchall()
        labels = [r["text"] for r in bingo_item_rows] if bingo_item_rows else BINGO_DEFAULT_GOALS
        labels = labels[:BINGO_SIZE]
        while len(labels) < BINGO_SIZE:
            labels.append("")
        completions_rows = db.execute(
            "SELECT square_index, is_completed FROM user_bingo_state WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        by_index = {row["square_index"]: bool(row["is_completed"]) for row in completions_rows}
        return [
            {"index": i, "number": i + 1, "label": labels[i], "is_completed": by_index.get(i, False)}
            for i in range(BINGO_SIZE)
        ]

    squares = []
    for row in card_rows:
        idx = row["position"]
        # Support both user_bingo_state and legacy user_bingo_checked
        is_done = bool(row["is_completed"]) or bool(row["checked_old"])
        squares.append({
            "index": idx,
            "number": idx + 1,
            "label": row["text"] or "",
            "is_completed": is_done,
        })
    return squares


def _bingo_has_four_in_a_row(completed_set):
    grid_size = 4
    lines = []
    for row in range(grid_size):
        lines.append([row * grid_size + col for col in range(grid_size)])
    for col in range(grid_size):
        lines.append([row * grid_size + col for row in range(grid_size)])
    lines.append([i * grid_size + i for i in range(grid_size)])
    lines.append([i * grid_size + (grid_size - 1 - i) for i in range(grid_size)])
    return any(all(idx in completed_set for idx in line) for line in lines)


def _normalize_iso_date(value):
    value = (value or "").strip()
    if not value:
        return None
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return value


@app.post("/user/notifications")
@user_required
def update_user_notifications():
    """Email notifications on or off. Choices are saved even while the studio has member notifications paused."""
    if is_write_rate_limited("user-notifications"):
        flash("Please wait a few seconds.", "error")
        return redirect(url_for("user_account", tab="myinfo", open="notify"))
    db = get_db()
    turn_on = request.form.get("notifications_opt_in") in ("1", "on", "true")
    db.execute("UPDATE users SET notifications_opt_in = ? WHERE id = ?", (1 if turn_on else 0, session.get("user_id")))
    db.commit()
    row = db.execute("SELECT device_notifications_opt_in FROM users WHERE id = ?", (session.get("user_id"),)).fetchone()
    if turn_on and row and row["device_notifications_opt_in"]:
        flash("Email notifications are on. You won't get emails while device notifications are on.", "success")
    elif turn_on:
        flash("Email notifications are on.", "success")
    else:
        flash("Email notifications are off.", "success")
    return redirect(url_for("user_account", tab="myinfo", open="notify"))


@app.post("/user/profile/my-info")
@user_required
def update_user_my_info():
    db = get_db()
    preferred_name = (request.form.get("preferred_name") or "").strip()
    date_of_birth = _normalize_iso_date(request.form.get("date_of_birth"))
    pole_start_date = _normalize_iso_date(request.form.get("pole_start_date"))
    studio_start_date = _normalize_iso_date(request.form.get("studio_start_date"))
    gender = (request.form.get("gender") or "").strip().lower()
    aerial_experience = (request.form.get("aerial_experience") or "").strip()
    instructor_attention_notes = (request.form.get("instructor_attention_notes") or "").strip()

    if date_of_birth is False or pole_start_date is False or studio_start_date is False:
        flash("Please provide valid dates.", "error")
        return redirect(url_for("user_account", tab="myinfo", open="personal"))

    if gender and gender not in GENDER_OPTIONS:
        flash("Please choose a valid gender option.", "error")
        return redirect(url_for("user_account", tab="myinfo", open="personal"))

    db.execute(
        """
        UPDATE users
        SET preferred_name = ?,
            date_of_birth = ?,
            gender = ?,
            pole_start_date = ?,
            studio_start_date = ?,
            aerial_experience = ?,
            instructor_attention_notes = ?
        WHERE id = ?
        """,
        (
            preferred_name or None,
            date_of_birth,
            gender or None,
            pole_start_date,
            studio_start_date,
            aerial_experience or None,
            instructor_attention_notes or None,
            session.get("user_id"),
        ),
    )
    db.commit()
    flash("Your info has been updated.", "success")
    return redirect(url_for("user_account", tab="myinfo", open="personal"))


@app.post("/user/bingo/toggle")
@user_required
def toggle_user_bingo_square():
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in (
        request.headers.get("Accept") or ""
    )

    try:
        square_index = int((request.form.get("square_index") or "").strip())
    except (TypeError, ValueError):
        if wants_json:
            return jsonify({"ok": False, "message": "Invalid square."}), 400
        flash("Invalid bingo square.", "error")
        return redirect(url_for("user_account", tab="bingo"))

    if square_index < 0 or square_index >= BINGO_SIZE:
        if wants_json:
            return jsonify({"ok": False, "message": "Square out of range."}), 400
        flash("Invalid bingo square.", "error")
        return redirect(url_for("user_account", tab="bingo"))

    db = get_db()
    existing = db.execute(
        "SELECT is_completed FROM user_bingo_state WHERE user_id = ? AND square_index = ?",
        (session.get("user_id"), square_index),
    ).fetchone()
    new_completed = not (existing and existing["is_completed"])
    db.execute(
        """
        INSERT INTO user_bingo_state (user_id, square_index, is_completed, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, square_index)
        DO UPDATE SET is_completed = excluded.is_completed, updated_at = excluded.updated_at
        """,
        (session.get("user_id"), square_index, 1 if new_completed else 0, datetime.utcnow().isoformat()),
    )
    db.commit()

    if wants_json:
        squares = get_user_bingo_state(db, session.get("user_id"))
        completed_set = {sq["index"] for sq in squares if sq["is_completed"]}
        return jsonify(
            {
                "ok": True,
                "square_index": square_index,
                "is_completed": new_completed,
                "completed": len(completed_set),
                "remaining": BINGO_SIZE - len(completed_set),
                "has_bingo": _bingo_has_four_in_a_row(completed_set),
            }
        )
    return redirect(url_for("user_account", tab="bingo"))


@app.post("/user/bingo/reset")
@user_required
def reset_user_bingo():
    db = get_db()
    user_id = session.get("user_id")
    back = (
        url_for("user_bingo") if request.form.get("next") == "explore"
        else url_for("user_account", tab="bingo")
    )
    if get_bingo_resets_left(db, user_id) <= 0:
        flash(
            f"You've used all {BINGO_RESETS_PER_MONTH} resets for this month. They come back on the 1st.",
            "error",
        )
        return redirect(back)

    now_local = get_current_time()
    db.execute(
        "INSERT INTO bingo_resets (user_id, month_key, created_at) VALUES (?, ?, ?)",
        (user_id, now_local.strftime("%Y-%m"), datetime.utcnow().isoformat()),
    )
    db.execute("DELETE FROM user_bingo_state WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM user_bingo_checked WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM user_bingo_cards WHERE user_id = ?", (user_id,))
    db.commit()
    # Re-assign a fresh randomly shuffled card
    _assign_bingo_card(db, user_id)
    db.commit()
    left = get_bingo_resets_left(db, user_id)
    flash(f"Bingo board reset. You have {left} reset{'' if left == 1 else 's'} left this month.", "info")
    return redirect(back)


@app.post("/user/terms/<terms_kind>/accept")
@user_required
def accept_user_terms(terms_kind):
    meta = TERMS_KINDS.get((terms_kind or "").strip().lower())
    if not meta:
        flash("Unknown terms type.", "error")
        return redirect(url_for("user_account", tab="myinfo", open="terms"))

    db = get_db()
    db.execute(
        f"UPDATE users SET {meta['column']} = ? WHERE id = ?",
        (datetime.utcnow().isoformat(), session.get("user_id")),
    )
    db.commit()
    flash(f"{meta['label']} accepted.", "success")
    return redirect(url_for("user_account", tab="myinfo", open="terms"))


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
    return redirect(url_for("admin_settings", tab="ux"))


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
    valid_statuses = {"achieved", "in_progress", "wishlist", "both_sides", "none"}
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
        like_count = db.execute(
            "SELECT COUNT(*) FROM user_move_status WHERE pole_move_id = ? AND status = 'wishlist'",
            (move_id,),
        ).fetchone()[0]
        return jsonify(
            {
                "ok": True,
                "status": new_status,
                "label": (new_status or "none").replace("_", " ").title(),
                "like_count": like_count,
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
        day_arg = (request.form.get("day") or "").strip() or None
        if source == "schedule":
            if week_start:
                return redirect(url_for("schedule", week_start=week_start, day=day_arg))
            return redirect(url_for("schedule", day=day_arg))
        return redirect(url_for("user_account", tab="classes"))

    db = get_db()
    source = (request.form.get("source") or "").strip().lower()
    week_start = (request.form.get("week_start") or "").strip()
    day_arg = (request.form.get("day") or "").strip() or None

    def redirect_after_drop():
        if source == "schedule":
            if week_start:
                return redirect(url_for("schedule", week_start=week_start, day=day_arg))
            return redirect(url_for("schedule", day=day_arg))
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
        # Re-activate the most-recent past membership (per category) that still has classes
        # left and hasn't expired — a drop may have freed up a class that was the last one.
        for past_mem in db.execute(
            """
            SELECT id, price_option_id, membership_name, availability_window,
                   classes_count, classes_used_offset, start_date, end_date,
                   COALESCE(category, 'pole_sport') AS category
            FROM user_memberships
            WHERE user_id = ? AND status = 'past'
              AND (end_date IS NULL OR date(end_date) >= date('now'))
            ORDER BY id DESC
            """,
            (user_id,),
        ).fetchall():
            already_active = db.execute(
                "SELECT 1 FROM user_memberships WHERE user_id = ? AND status = 'active' AND COALESCE(category, 'pole_sport') = ?",
                (user_id, past_mem["category"]),
            ).fetchone()
            if already_active:
                continue
            remaining, _ = compute_membership_classes_left(db, user_email, past_mem)
            if remaining > 0:
                db.execute("UPDATE user_memberships SET status = 'active' WHERE id = ?", (past_mem["id"],))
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
        send_admin_push(
            db, "Class drop-out",
            f"{dropper_name} left {class_item_full['title']} ({hours_until:.1f}h before).",
            url="/admin/classes", tag=f"drop-{enrollment['class_id']}-{enrollment_id}",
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


# ─────────────────────────────────────────
#  BINGO — admin routes
# ─────────────────────────────────────────

@app.get("/admin/bingo")
@admin_required
def admin_bingo():
    return redirect(url_for("admin_settings", tab="bingo"))


@app.post("/admin/bingo/items/add")
@admin_required
def admin_bingo_item_add():
    text = (request.form.get("text") or "").strip()[:200]
    if not text:
        flash("Item text is required.", "error")
        return redirect(url_for("admin_bingo"))
    db = get_db()
    max_sort = db.execute("SELECT COALESCE(MAX(sort_order),0) FROM bingo_items").fetchone()[0]
    db.execute(
        "INSERT INTO bingo_items (text, sort_order, created_at) VALUES (?,?,?)",
        (text, max_sort + 1, datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Bingo item added.", "success")
    return redirect(url_for("admin_bingo"))


@app.post("/admin/bingo/items/<int:item_id>/edit")
@admin_required
def admin_bingo_item_edit(item_id):
    text = (request.form.get("text") or "").strip()[:200]
    if not text:
        flash("Item text is required.", "error")
        return redirect(url_for("admin_bingo"))
    db = get_db()
    db.execute("UPDATE bingo_items SET text=? WHERE id=?", (text, item_id))
    db.commit()
    flash("Item updated.", "success")
    return redirect(url_for("admin_bingo"))


@app.post("/admin/bingo/items/<int:item_id>/delete")
@admin_required
def admin_bingo_item_delete(item_id):
    db = get_db()
    db.execute("DELETE FROM user_bingo_cards WHERE bingo_item_id=?", (item_id,))
    db.execute("DELETE FROM user_bingo_checked WHERE bingo_item_id=?", (item_id,))
    db.execute("DELETE FROM bingo_items WHERE id=?", (item_id,))
    db.commit()
    flash("Item deleted.", "info")
    return redirect(url_for("admin_bingo"))


@app.get("/admin/bingo/users/<int:user_id>")
@admin_required
def admin_bingo_user(user_id):
    db = get_db()
    user = db.execute("SELECT id, full_name, email FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for("admin_bingo"))

    # Auto-assign card if the user hasn't visited bingo yet
    on_card = db.execute("SELECT COUNT(*) FROM user_bingo_cards WHERE user_id=?", (user_id,)).fetchone()[0]
    if on_card < BINGO_SIZE:
        _assign_bingo_card(db, user_id)
        db.commit()

    card = db.execute(
        """SELECT ubc.position, bi.id AS item_id, bi.text,
                  CASE WHEN (
                      SELECT 1 FROM user_bingo_state ubs
                      WHERE ubs.user_id = ubc.user_id AND ubs.square_index = ubc.position AND ubs.is_completed = 1
                  ) IS NOT NULL OR (
                      SELECT 1 FROM user_bingo_checked ubch
                      WHERE ubch.user_id = ubc.user_id AND ubch.bingo_item_id = ubc.bingo_item_id
                  ) IS NOT NULL THEN 1 ELSE 0 END AS checked
           FROM user_bingo_cards ubc
           JOIN bingo_items bi ON bi.id = ubc.bingo_item_id
           WHERE ubc.user_id = ?
           ORDER BY ubc.position""",
        (user_id,),
    ).fetchall()
    return render_template(
        "admin_bingo.html",
        active_admin_tab="bingo",
        viewing_user=user,
        user_card=card,
    )


# ─────────────────────────────────────────
#  BINGO — user route
# ─────────────────────────────────────────

def _assign_bingo_card(db, user_id):
    """Fill a user's card up to BINGO_SIZE squares with random items from the pool.

    Safe to call on a partial card: existing squares keep their position and
    completion state, only the missing positions are added. If the pool has fewer
    than BINGO_SIZE items, the missing ones are topped up from BINGO_DEFAULT_GOALS.
    """
    import random
    now_iso = datetime.utcnow().isoformat()
    items = db.execute("SELECT id, text FROM bingo_items ORDER BY id").fetchall()
    if not items:
        return
    if len(items) < BINGO_SIZE:
        have_text = {(r["text"] or "").strip().lower() for r in items}
        missing = len(items)
        for goal in BINGO_DEFAULT_GOALS:
            if missing >= BINGO_SIZE:
                break
            if goal.lower() in have_text:
                continue
            db.execute(
                "INSERT INTO bingo_items (text, sort_order, created_at) VALUES (?, ?, ?)",
                (goal, 0, now_iso),
            )
            missing += 1
        items = db.execute("SELECT id, text FROM bingo_items ORDER BY id").fetchall()

    on_card = db.execute(
        "SELECT bingo_item_id, position FROM user_bingo_cards WHERE user_id = ?", (user_id,)
    ).fetchall()
    used_items = {r["bingo_item_id"] for r in on_card}
    free_positions = [p for p in range(BINGO_SIZE) if p not in {r["position"] for r in on_card}]
    candidates = [r["id"] for r in items if r["id"] not in used_items]
    random.shuffle(candidates)
    for pos, item_id in zip(free_positions, candidates):
        db.execute(
            "INSERT OR IGNORE INTO user_bingo_cards (user_id, bingo_item_id, position, assigned_at) VALUES (?,?,?,?)",
            (user_id, item_id, pos, now_iso),
        )
    db.commit()


@app.get("/bingo")
def user_bingo():
    if not session.get("user_id"):
        return redirect(url_for("login", next="/bingo"))
    user_id = session["user_id"]
    db = get_db()
    # Auto-assign card if needed, and top up cards that have fewer than BINGO_SIZE squares
    on_card = db.execute("SELECT COUNT(*) FROM user_bingo_cards WHERE user_id=?", (user_id,)).fetchone()[0]
    if on_card < BINGO_SIZE:
        _assign_bingo_card(db, user_id)
    card = db.execute(
        """SELECT ubc.position, bi.id AS item_id, bi.text,
                  CASE WHEN ubch.user_id IS NOT NULL THEN 1 ELSE 0 END AS checked
           FROM user_bingo_cards ubc
           JOIN bingo_items bi ON bi.id = ubc.bingo_item_id
           LEFT JOIN user_bingo_checked ubch
                  ON ubch.user_id = ubc.user_id AND ubch.bingo_item_id = ubc.bingo_item_id
           WHERE ubc.user_id = ?
           ORDER BY ubc.position""",
        (user_id,),
    ).fetchall()
    return render_template("bingo.html", card=card, has_bingo=_bingo_has_four_in_a_row({c["position"] for c in card if c["checked"]}), resets_left=get_bingo_resets_left(db, user_id), resets_max=BINGO_RESETS_PER_MONTH)


def _user_card_has_bingo(db, user_id):
    rows = db.execute(
        """SELECT ubc.position FROM user_bingo_cards ubc
           JOIN user_bingo_checked ubch
             ON ubch.user_id = ubc.user_id AND ubch.bingo_item_id = ubc.bingo_item_id
           WHERE ubc.user_id = ?""",
        (user_id,),
    ).fetchall()
    return _bingo_has_four_in_a_row({r["position"] for r in rows})


@app.post("/bingo/check/<int:item_id>")
def user_bingo_check(item_id):
    if not session.get("user_id"):
        return jsonify({"error": "not_logged_in"}), 401
    user_id = session["user_id"]
    db = get_db()
    # Verify the item is on this user's card
    owned = db.execute(
        "SELECT 1 FROM user_bingo_cards WHERE user_id=? AND bingo_item_id=?", (user_id, item_id)
    ).fetchone()
    if not owned:
        return jsonify({"error": "not_on_card"}), 403
    already = db.execute(
        "SELECT 1 FROM user_bingo_checked WHERE user_id=? AND bingo_item_id=?", (user_id, item_id)
    ).fetchone()
    if already:
        db.execute("DELETE FROM user_bingo_checked WHERE user_id=? AND bingo_item_id=?", (user_id, item_id))
        db.commit()
        return jsonify({"checked": False, "has_bingo": _user_card_has_bingo(db, user_id)})
    db.execute(
        "INSERT INTO user_bingo_checked (user_id, bingo_item_id, checked_at) VALUES (?,?,?)",
        (user_id, item_id, datetime.utcnow().isoformat()),
    )
    db.commit()
    return jsonify({"checked": True, "has_bingo": _user_card_has_bingo(db, user_id)})


def _admin_planned_class_ids(db):
    """Ids of classes that have at least one enrollment with assigned moves."""
    return {
        row[0]
        for row in db.execute(
            """
            SELECT DISTINCT e.class_id
            FROM enrollment_moves em
            JOIN enrollments e ON e.id = em.enrollment_id
            """
        ).fetchall()
    }


def _admin_short_day(day_value, today):
    delta = (day_value - today).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Tomorrow"
    return f"{day_value.strftime('%a')} {day_value.day} {day_value.strftime('%b')}"


def _is_pole_sport_class(item):
    """Only Pole Sport classes are planned; open training and any other type never are.
    A class listing several types, e.g. 'Pole Sport, Open Training', still counts."""
    # Open trainings are sometimes saved with the Pole Sport type but are still titled "Open training".
    if (item.get("title") or "").strip().lower() == "open training" or (item.get("instructor") or "").strip().lower() == "open training":
        return False
    types = [t.strip().lower() for t in (item.get("class_type") or "").split(",")]
    return "pole sport" in types


def _admin_session_card(item, now_local, planned_ids):
    """Admin-facing summary of one schedule row (shared by Today and Classes)."""
    start = parse_class_time(item["start_time"])
    end = start + timedelta(minutes=item.get("duration_minutes") or 90)
    if now_local >= end:
        state, state_label = "done", "Finished"
    elif now_local >= start:
        state, state_label = "live", "In progress"
    elif item["is_full"]:
        state, state_label = "full", "Full"
    elif not item["is_open"]:
        state, state_label = "closed", (item["opens_in_label"].capitalize() if item["opens_in_label"] else "Closed")
    else:
        state, state_label = "open", "Open"
    instructor = (item.get("instructor") or "").strip()
    is_event = bool(item.get("is_event"))
    upcoming = start > now_local
    plannable = not is_event and _is_pole_sport_class(item)
    # A class needs planning when it starts within a week, has bookings, and has
    # neither planning notes nor any moves assigned to its participants.
    needs_planning = (
        plannable
        and upcoming
        and start <= now_local + timedelta(days=7)
        and item["enrolled_count"] > 0
        and not (item.get("planning_notes") or "").strip()
        and item["id"] not in planned_ids
    )
    return {
        "id": item["id"],
        "title": item["title"],
        "start": start,
        "day_label": _admin_short_day(start.date(), now_local.date()),
        "start_label": start.strftime("%H:%M"),
        "end_label": end.strftime("%H:%M"),
        "instructor": instructor if instructor and instructor != "Staff" else "",
        "is_event": is_event,
        "enrolled": item["enrolled_count"],
        "waiting": item["waiting_count"],
        "capacity": item["capacity"],
        "state": state,
        "state_label": state_label,
        "needs_planning": needs_planning,
        # The plan and edit routes reject classes that have already started.
        "can_edit": upcoming,
        "can_plan": upcoming and plannable,
    }


@app.route("/admin", methods=["GET"])
@admin_required
def admin_dashboard():
    """Today: what needs attention, what is happening today, what to do next."""
    db = get_db()
    now_local = get_current_time()
    today = now_local.date()

    schedule_rows = get_schedule_rows()
    planned_ids = _admin_planned_class_ids(db)

    def short_day(day_value):
        return _admin_short_day(day_value, today)

    def session_row(item):
        return _admin_session_card(item, now_local, planned_ids)

    rows = [session_row(item) for item in schedule_rows]
    today_sessions = [r for r in rows if r["start"].date() == today]
    upcoming = [r for r in rows if r["start"] > now_local and r["start"].date() > today]
    upcoming_window = [r for r in upcoming if r["is_event"] and r["start"].date() <= today + timedelta(days=14)]
    # Sessions that need preparation come first; each group stays chronological.
    coming_up = sorted(upcoming_window, key=lambda r: (not r["needs_planning"], r["start"]))[:6]

    # --- Needs your attention ----------------------------------------------
    attention = []
    pending_requests = db.execute(
        "SELECT COUNT(*) AS n, MIN(start_time) AS first_start FROM open_training_requests WHERE status = 'pending'"
    ).fetchone()
    if pending_requests["n"]:
        detail = "Approve or decline"
        try:
            first = parse_class_time(pending_requests["first_start"])
            detail = f"Earliest: {short_day(first.date())}, {first.strftime('%H:%M')}"
        except (TypeError, ValueError):
            pass
        attention.append({
            "count": pending_requests["n"],
            "title": "Open training request" + ("" if pending_requests["n"] == 1 else "s"),
            "detail": detail,
            "url": url_for("admin_requests"),
            "cta": "Review",
        })

    pending_enquiries = db.execute("SELECT COUNT(*) FROM studio_enquiries WHERE status = 'new'").fetchone()[0]
    if pending_enquiries:
        attention.append({
            "count": pending_enquiries,
            "title": "Studio enquiry" if pending_enquiries == 1 else "Studio enquiries",
            "detail": "Someone asked to book the studio",
            "url": url_for("admin_requests"),
            "cta": "Review",
        })

    to_plan = sorted((r for r in rows if r["needs_planning"]), key=lambda r: r["start"])
    if to_plan:
        first = to_plan[0]
        attention.append({
            "count": len(to_plan),
            "title": ("Class needs" if len(to_plan) == 1 else "Classes need") + " planning",
            "detail": f"Next: {first['title']}, {first['day_label']} {first['start_label']}",
            "url": url_for("admin_plan_class", class_id=first["id"]) if len(to_plan) == 1 else url_for("admin_class_planning"),
            "cta": "Plan",
        })

    return render_template(
        "admin_today.html",
        active_admin_tab="overview",
        today_label=f"{now_local.strftime('%a')} {now_local.day} {now_local.strftime('%b')}",
        attention=attention,
        today_sessions=today_sessions,
        coming_up=coming_up,
    )


def _piggy_figures(db):
    """Piggy Bank month figures, exactly as the Piggy Bank page defines them.

    Class revenue = revenue entries of non-event classes, grouped by the class's start month.
    Net = class revenue - expenses + other income (any non-expense adjustment counts as income).
    Shared by the Piggy Bank page and the Business landing so the numbers cannot drift."""
    class_rows = db.execute(
        "SELECT id, start_time FROM classes WHERE is_event = 0 ORDER BY start_time DESC"
    ).fetchall()
    class_month_map = {row["id"]: (row["start_time"] or "")[:7] for row in class_rows}
    class_months = []
    for row in class_rows:
        month_key = (row["start_time"] or "")[:7]
        if month_key and month_key not in class_months:
            class_months.append(month_key)

    revenue_by_month = {}
    entry_count_by_month = {}
    for entry in db.execute("SELECT class_id, amount_ron FROM revenue_entries").fetchall():
        month_key = class_month_map.get(entry["class_id"], "")
        if month_key:
            revenue_by_month[month_key] = revenue_by_month.get(month_key, 0.0) + (entry["amount_ron"] or 0)
            entry_count_by_month[month_key] = entry_count_by_month.get(month_key, 0) + 1

    expenses_by_month = {}
    incomes_by_month = {}
    adjustment_count = 0
    net_by_month = dict(revenue_by_month)
    for adj in db.execute("SELECT month, adj_type, amount_ron FROM piggy_month_adjustments").fetchall():
        adjustment_count += 1
        month_key = adj["month"]
        amount = adj["amount_ron"] or 0
        if adj["adj_type"] == "expense":
            expenses_by_month[month_key] = expenses_by_month.get(month_key, 0.0) + amount
            amount = -amount
        elif adj["adj_type"] == "income":
            incomes_by_month[month_key] = incomes_by_month.get(month_key, 0.0) + amount
        net_by_month[month_key] = net_by_month.get(month_key, 0.0) + amount

    return {
        "class_months": class_months,  # newest first, classes only (matches the Piggy Bank month strip)
        "revenue_by_month": revenue_by_month,
        "expenses_by_month": expenses_by_month,
        "incomes_by_month": incomes_by_month,
        "net_by_month": net_by_month,
        "net_total": sum(net_by_month.values()),
        "entry_count_by_month": entry_count_by_month,
        "adjustment_count": adjustment_count,
    }


@app.get("/admin/piggy-bank")
@admin_required
def admin_piggy_bank():
    db = get_db()
    selected_month = request.args.get("month", "")

    classes = db.execute(
        "SELECT id, title, start_time, instructor, class_type FROM classes WHERE is_event = 0 ORDER BY start_time DESC"
    ).fetchall()

    all_entries = db.execute(
        """SELECT re.id, re.class_id, re.participant_label, re.amount_ron, re.entry_type, re.note, re.created_at
           FROM revenue_entries re ORDER BY re.created_at ASC"""
    ).fetchall()

    # Group classes by month
    months_seen = []
    classes_by_month = {}
    for cls in classes:
        mk = (cls["start_time"] or "")[:7]
        if not mk:
            continue
        if mk not in classes_by_month:
            months_seen.append(mk)
            classes_by_month[mk] = []
        classes_by_month[mk].append(dict(cls))

    # Format month labels
    months_labeled = []
    for mk in months_seen:
        try:
            label = datetime.strptime(mk, "%Y-%m").strftime("%B %Y")
        except Exception:
            label = mk
        months_labeled.append((mk, label))

    # Revenue entries by class_id
    entries_by_class = {}
    for entry in all_entries:
        entries_by_class.setdefault(entry["class_id"], []).append(dict(entry))

    # Month totals (shared with the Business landing)
    figures = _piggy_figures(db)
    revenue_by_month = figures["revenue_by_month"]

    revenue_by_class = {cid: sum(e["amount_ron"] or 0 for e in ents) for cid, ents in entries_by_class.items()}

    # Enrollments by class
    class_ids = [cls["id"] for cls in classes]
    enrollments_by_class = {}
    if class_ids:
        ph = ",".join("?" for _ in class_ids)
        for enr in db.execute(
            f"SELECT id, class_id, participant_name, status FROM enrollments WHERE class_id IN ({ph}) ORDER BY status, participant_name",
            class_ids,
        ).fetchall():
            enrollments_by_class.setdefault(enr["class_id"], []).append(dict(enr))

    if not selected_month and months_seen:
        selected_month = months_seen[0]

    # Adjustments (expenses / other income) per month
    all_adjustments = db.execute(
        "SELECT * FROM piggy_month_adjustments ORDER BY created_at ASC"
    ).fetchall()
    adjustments_by_month = {}
    for adj in all_adjustments:
        adjustments_by_month.setdefault(adj["month"], []).append(dict(adj))

    # Net monthly totals (class revenue +/- adjustments)
    net_by_month = figures["net_by_month"]
    total_all_time_net = figures["net_total"]

    return render_template(
        "admin_piggy_bank.html",
        months_labeled=months_labeled,
        classes_by_month=classes_by_month,
        entries_by_class=entries_by_class,
        revenue_by_month=revenue_by_month,
        net_by_month=net_by_month,
        revenue_by_class=revenue_by_class,
        total_all_time=total_all_time_net,
        enrollments_by_class=enrollments_by_class,
        selected_month=selected_month,
        adjustments_by_month=adjustments_by_month,
        price_options=get_price_options(),
        active_admin_tab="piggy_bank",
    )


@app.post("/admin/piggy-bank/adjustment/add")
@admin_required
def admin_piggy_bank_add_adjustment():
    month = request.form.get("month", "").strip()
    adj_type = request.form.get("adj_type", "expense").strip()
    label = request.form.get("label", "").strip()
    amount_ron = request.form.get("amount_ron", type=float)
    note = request.form.get("note", "").strip() or None
    if not month or not label or amount_ron is None:
        return jsonify({"ok": False, "error": "Missing fields"}), 400
    db = get_db()
    db.execute(
        "INSERT INTO piggy_month_adjustments (month, adj_type, label, amount_ron, note, created_at) VALUES (?,?,?,?,?,?)",
        (month, adj_type, label, amount_ron, note, datetime.utcnow().isoformat()),
    )
    db.commit()
    new_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    net = _piggy_net_for_month(db, month)
    return jsonify({"ok": True, "id": new_id, "label": label, "adj_type": adj_type,
                    "amount_ron": amount_ron, "note": note or "",
                    "net": net["net"], "expenses": net["expenses"], "incomes": net["incomes"]})


@app.post("/admin/piggy-bank/adjustment/<int:adj_id>/delete")
@admin_required
def admin_piggy_bank_delete_adjustment(adj_id):
    db = get_db()
    row = db.execute("SELECT month FROM piggy_month_adjustments WHERE id=?", (adj_id,)).fetchone()
    month = row["month"] if row else ""
    db.execute("DELETE FROM piggy_month_adjustments WHERE id=?", (adj_id,))
    db.commit()
    net = _piggy_net_for_month(db, month)
    return jsonify({"ok": True, "net": net["net"], "expenses": net["expenses"], "incomes": net["incomes"]})


def _piggy_net_for_month(db, month):
    cids = [r[0] for r in db.execute(
        "SELECT id FROM classes WHERE substr(start_time,1,7)=? AND is_event=0", (month,)
    ).fetchall()]
    revenue = 0.0
    if cids:
        ph = ",".join("?" for _ in cids)
        revenue = db.execute(f"SELECT COALESCE(SUM(amount_ron),0) FROM revenue_entries WHERE class_id IN ({ph})", cids).fetchone()[0] or 0
    adjs = db.execute("SELECT adj_type, amount_ron FROM piggy_month_adjustments WHERE month=?", (month,)).fetchall()
    expenses = sum(r["amount_ron"] for r in adjs if r["adj_type"] == "expense")
    incomes  = sum(r["amount_ron"] for r in adjs if r["adj_type"] == "income")
    net = revenue - expenses + incomes
    return {"net": net, "expenses": expenses, "incomes": incomes, "revenue": revenue}


@app.post("/admin/piggy-bank/entry/add")
@admin_required
def admin_piggy_bank_add_entry():
    class_id = request.form.get("class_id", type=int)
    participant_label = request.form.get("participant_label", "").strip()
    amount_ron = request.form.get("amount_ron", type=float)
    entry_type = request.form.get("entry_type", "class").strip()
    plan_label = request.form.get("plan_label", "").strip() or None
    plan_option_id = request.form.get("plan_option_id", type=int)
    note = request.form.get("note", "").strip()
    month = request.form.get("month", "")
    is_ajax = request.form.get('redirect_to') == 'ajax'
    entry_error_url = (
        url_for("admin_piggy_bank", month=month) + (f"#class-{class_id}" if class_id else "")
        if request.form.get('redirect_to') == 'piggy'
        else url_for("admin_classes")
    )
    if not class_id or not participant_label or amount_ron is None:
        if is_ajax:
            return jsonify({"ok": False, "error": "Missing required fields."}), 400
        flash("Missing required fields.", "error")
        return redirect(url_for("admin_piggy_bank", month=month))
    db = get_db()
    class_row = db.execute("SELECT class_type FROM classes WHERE id = ?", (class_id,)).fetchone()
    class_type_value = (class_row["class_type"] if class_row else "") or ""
    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
        allowed_types = {t.strip().lower() for t in (instructor_types or set())}
        if class_type_value.strip().lower() not in allowed_types:
            if is_ajax:
                return jsonify({"ok": False, "error": "You don't have access to add revenue for this class."}), 403
            flash("You don't have access to add revenue for this class.", "error")
            return redirect(url_for("admin_classes"))

    if entry_type == "membership":
        if not plan_option_id:
            if is_ajax:
                return jsonify({"ok": False, "error": "Please choose a valid membership plan."}), 400
            flash("Please choose a valid membership plan.", "error")
            return redirect(entry_error_url)

        plan_option = db.execute(
            """
            SELECT
                id,
                name,
                is_membership,
                plan_category,
                plan_categories,
                amount_ron,
                classes_count,
                ROUND(CAST(amount_ron AS REAL) / classes_count, 2) AS price_per_class_ron
            FROM price_options
            WHERE id = ?
            LIMIT 1
            """,
            (plan_option_id,),
        ).fetchone()
        if not plan_option or not plan_option["is_membership"]:
            if is_ajax:
                return jsonify({"ok": False, "error": "Selected membership plan was not found."}), 400
            flash("Selected membership plan was not found.", "error")
            return redirect(entry_error_url)

        if not _price_option_matches_class_type(dict(plan_option), class_type_value):
            if is_ajax:
                return jsonify({"ok": False, "error": "This membership is not allowed for this class type."}), 403
            flash("This membership is not allowed for this class type.", "error")
            return redirect(entry_error_url)

        per_class_amount = plan_option["price_per_class_ron"]
        if per_class_amount is None:
            classes_count = plan_option["classes_count"] or 0
            if classes_count and classes_count > 0:
                per_class_amount = round(float(plan_option["amount_ron"] or 0) / float(classes_count), 2)
        if per_class_amount is None:
            if is_ajax:
                return jsonify({"ok": False, "error": "Membership plan is missing classes count for per-class pricing."}), 400
            flash("Membership plan is missing classes count for per-class pricing.", "error")
            return redirect(entry_error_url)

        amount_ron = float(per_class_amount)
        plan_label = plan_option["name"]
    db.execute(
        "INSERT INTO revenue_entries (class_id, participant_label, amount_ron, entry_type, plan_label, note, created_at) VALUES (?,?,?,?,?,?,?)",
        (class_id, participant_label, amount_ron, entry_type, plan_label, note or None, datetime.utcnow().isoformat()),
    )
    db.commit()
    # Compute new total for this class
    new_total = db.execute(
        "SELECT COALESCE(SUM(amount_ron),0) FROM revenue_entries WHERE class_id=?", (int(class_id),)
    ).fetchone()[0] or 0
    last_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    if is_ajax:
        return jsonify({"ok": True, "id": last_id, "participant_label": participant_label,
                "amount_ron": amount_ron, "entry_type": entry_type, "new_total": new_total})
    if request.form.get('redirect_to') == 'admin_classes':
        return redirect(url_for('admin_classes', past_month=month) + f'#class-{class_id}')
    return redirect(url_for("admin_piggy_bank", month=month) + f"#class-{class_id}")


@app.post("/admin/piggy-bank/entry/<int:entry_id>/update")
@admin_required
def admin_piggy_bank_update_entry(entry_id):
    participant_label = request.form.get("participant_label", "").strip()
    amount_ron = request.form.get("amount_ron", type=float)
    entry_type = request.form.get("entry_type", "class").strip()
    note = request.form.get("note", "").strip()
    month = request.form.get("month", "")
    if not participant_label or amount_ron is None:
        flash("Missing required fields.", "error")
        return redirect(url_for("admin_piggy_bank", month=month))
    db = get_db()
    row = db.execute("SELECT class_id FROM revenue_entries WHERE id = ?", (entry_id,)).fetchone()
    class_id = row["class_id"] if row else None
    db.execute(
        "UPDATE revenue_entries SET participant_label=?, amount_ron=?, entry_type=?, note=? WHERE id=?",
        (participant_label, amount_ron, entry_type, note or None, entry_id),
    )
    db.commit()
    return redirect(url_for("admin_piggy_bank", month=month) + (f"#class-{class_id}" if class_id else ""))


@app.post("/admin/piggy-bank/entry/<int:entry_id>/delete")
@admin_required
def admin_piggy_bank_delete_entry(entry_id):
    month = request.form.get("month", "")
    is_ajax = request.form.get('redirect_to') == 'ajax'
    db = get_db()
    row = db.execute("SELECT class_id FROM revenue_entries WHERE id = ?", (entry_id,)).fetchone()
    class_id = row["class_id"] if row else None
    if session.get("role") == "instructor" and class_id is not None:
        class_row = db.execute("SELECT class_type FROM classes WHERE id = ?", (class_id,)).fetchone()
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
        allowed_types = {t.strip().lower() for t in (instructor_types or set())}
        class_type_value = (class_row["class_type"] if class_row else "") or ""
        if class_type_value.strip().lower() not in allowed_types:
            if is_ajax:
                return jsonify({"ok": False, "error": "You don't have access to delete revenue for this class."}), 403
            flash("You don't have access to delete revenue for this class.", "error")
            return redirect(url_for("admin_classes"))
    db.execute("DELETE FROM revenue_entries WHERE id = ?", (entry_id,))
    db.commit()
    new_total = db.execute(
        "SELECT COALESCE(SUM(amount_ron),0) FROM revenue_entries WHERE class_id=?", (class_id or 0,)
    ).fetchone()[0] or 0
    if is_ajax:
        return jsonify({"ok": True, "new_total": new_total})
    if request.form.get('redirect_to') == 'admin_classes':
        return redirect(url_for('admin_classes', past_month=month) + (f'#class-{class_id}' if class_id else ''))
    return redirect(url_for("admin_piggy_bank", month=month) + (f"#class-{class_id}" if class_id else ""))



def _reports_overview(db):
    """Figures of Business > Reports, exactly as the Reports tab defines them.
    Revenue here comes from every class that has revenue entries (events included)."""
    total_classes_held = db.execute("SELECT COUNT(*) FROM classes WHERE datetime(start_time) < datetime('now')").fetchone()[0]
    total_attendances = db.execute(
        "SELECT COUNT(*) FROM enrollments e JOIN classes c ON c.id = e.class_id WHERE e.status='enrolled' AND datetime(c.start_time)<datetime('now')"
    ).fetchone()[0]
    total_unique_attendees = db.execute(
        "SELECT COUNT(DISTINCT lower(e.participant_email)) FROM enrollments e JOIN classes c ON c.id = e.class_id WHERE e.status='enrolled' AND datetime(c.start_time)<datetime('now')"
    ).fetchone()[0]
    total_moves_achieved = db.execute("SELECT COUNT(*) FROM user_move_status WHERE status='achieved'").fetchone()[0]
    revenue_rows = db.execute(
        """SELECT substr(c.start_time,1,7) AS month, re.entry_type,
                  COALESCE(re.plan_label, re.entry_type) AS plan_label,
                  COUNT(*) AS cnt, SUM(re.amount_ron) AS total_ron
           FROM revenue_entries re JOIN classes c ON c.id = re.class_id
           GROUP BY month, plan_label ORDER BY month DESC, total_ron DESC"""
    ).fetchall()
    revenue_by_month_plan = {}
    for row in revenue_rows:
        revenue_by_month_plan.setdefault(row["month"], []).append(dict(row))
    return {
        "total_classes_held": total_classes_held,
        "total_attendances": total_attendances,
        "total_unique_attendees": total_unique_attendees,
        "total_moves_achieved": total_moves_achieved,
        "revenue_by_month_plan": revenue_by_month_plan,
        "revenue_months": list(revenue_by_month_plan.keys()),
    }


def _month_label(month_key):
    try:
        return datetime.strptime(month_key, "%Y-%m").strftime("%B %Y")
    except (TypeError, ValueError):
        return month_key or ""


@app.get("/admin/business")
@admin_required
def admin_business():
    """Business landing: Piggy Bank first, a Reports preview, then Vertical plans.
    Every figure comes from the same recorded data and maths as the full pages."""
    db = get_db()

    # Piggy Bank
    figures = _piggy_figures(db)
    month_rows = []
    for month_key in figures["class_months"][:4]:
        month_rows.append({
            "key": month_key,
            "label": _month_label(month_key),
            "net": figures["net_by_month"].get(month_key, 0),
            "url": url_for("admin_piggy_bank", month=month_key),
        })
    current_month = figures["class_months"][0] if figures["class_months"] else ""
    piggy = {
        "has_data": bool(figures["entry_count_by_month"] or figures["adjustment_count"]),
        "net_total": figures["net_total"],
        "month": current_month,
        "month_label": _month_label(current_month),
        "revenue": figures["revenue_by_month"].get(current_month, 0),
        "expenses": figures["expenses_by_month"].get(current_month, 0),
        "incomes": figures["incomes_by_month"].get(current_month, 0),
        "net": figures["net_by_month"].get(current_month, 0),
        "entries": figures["entry_count_by_month"].get(current_month, 0),
        "months": month_rows,
        "url": url_for("admin_piggy_bank", month=current_month) if current_month else url_for("admin_piggy_bank"),
    }

    # Reports preview
    reports = _reports_overview(db)
    report_month = reports["revenue_months"][0] if reports["revenue_months"] else ""
    report_rows = reports["revenue_by_month_plan"].get(report_month, [])
    # Average bookings per class held.
    attendance_rate = (
        round(reports["total_attendances"] / reports["total_classes_held"], 1)
        if reports["total_classes_held"] else 0
    )
    reports_view = {
        "stats": [
            ("Classes held", reports["total_classes_held"]),
            ("Unique attendees", reports["total_unique_attendees"]),
            ("Moves achieved", reports["total_moves_achieved"]),
            ("Attendance rate", f"{attendance_rate:g}"),
        ],
        "month": report_month,
        "month_label": _month_label(report_month),
        "rows": report_rows[:3],
        "more_rows": max(len(report_rows) - 3, 0),
        "month_total": sum(row["total_ron"] or 0 for row in report_rows),
    }

    # Vertical plans
    active_by_plan = {
        row["price_option_id"]: row["cnt"]
        for row in db.execute(
            """
            SELECT price_option_id, COUNT(*) AS cnt FROM user_memberships
            WHERE status='active' AND (end_date IS NULL OR end_date = '' OR date(end_date) >= date('now'))
            GROUP BY price_option_id
            """
        ).fetchall()
    }
    plan_class_types = [
        row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ]
    all_plans = [dict(option) for option in get_price_options()]
    for plan in all_plans:
        plan["active_count"] = active_by_plan.get(plan["id"], 0)
        plan["class_types"] = _plan_class_type_names(plan, plan_class_types)
    reports_view["memberships"] = [
        {"name": plan["name"], "count": plan["active_count"]} for plan in all_plans if plan["is_membership"]
    ]
    reports_view["memberships_total"] = sum(item["count"] for item in reports_view["memberships"])

    return render_template(
        "admin_business.html",
        piggy=piggy,
        reports=reports_view,
        plans=all_plans,
        plan_class_types=plan_class_types,
        plan_type_counts={name: sum(1 for plan in all_plans if name in plan["class_types"]) for name in plan_class_types},
        plan_total=len(all_plans),
        availability_options=PRICE_AVAILABILITY_OPTIONS,
    )


def _plan_class_type_names(plan, valid_names):
    """Class types a plan covers: its plan_categories list, or the legacy single plan_category."""
    chosen = [c.strip() for c in (plan.get("plan_categories") or "").split(",") if c.strip()]
    if not chosen and plan.get("plan_category"):
        legacy = str(plan["plan_category"]).replace("_", " ").strip().lower()
        chosen = [name for name in valid_names if name.lower() == legacy]
    return [name for name in valid_names if name in chosen]


def _terms_view(db):
    terms = {}
    for kind, meta in TERMS_KINDS.items():
        row = db.execute("SELECT label, text, updated_at FROM studio_terms WHERE kind = ?", (kind,)).fetchone()
        terms[kind] = {
            "label": row["label"] if row else meta["label"],
            "text": row["text"] if row else TERMS_TEXT.get(kind, ""),
            "updated_at": row["updated_at"][:10] if row and row["updated_at"] else "never",
            "description": meta["description"],
            "column": meta["column"],
        }
    return terms


@app.get("/admin/settings")
@admin_required
def admin_settings():
    db = get_db()
    tab = request.args.get("tab", "reports")

    # Bingo and Promo cards have their own full pages (no Settings header or tab bar).
    if tab == "bingo":
        bingo_items = db.execute("SELECT * FROM bingo_items ORDER BY sort_order, id").fetchall()
        bingo_users = []
        for u in db.execute("SELECT id, full_name, email FROM users WHERE role='user' ORDER BY full_name").fetchall():
            state = db.execute("SELECT COUNT(*) FROM user_bingo_state WHERE user_id=? AND is_completed=1", (u["id"],)).fetchone()[0]
            checked = db.execute("SELECT COUNT(*) FROM user_bingo_checked WHERE user_id=?", (u["id"],)).fetchone()[0]
            has_card = db.execute("SELECT COUNT(*) FROM user_bingo_cards WHERE user_id=?", (u["id"],)).fetchone()[0]
            bingo_users.append(dict(u) | {"completed": max(state, checked), "has_card": has_card > 0})
        return render_template(
            "admin_bingo.html",
            active_admin_tab="bingo",
            bingo_items=bingo_items,
            bingo_users=bingo_users,
            bingo_size=BINGO_SIZE,
            viewing_user=None,
        )
    if tab == "promo":
        promo_cards = []
        for row in db.execute("SELECT * FROM home_promo_cards ORDER BY sort_order ASC, id ASC").fetchall():
            card = dict(row)
            accent = (card.get("accent_color") or "").strip()
            card["accent"] = accent if re.fullmatch(r"#[0-9a-fA-F]{6}", accent) else "#6b1f4a"
            url = (card.get("cta_url") or "").strip()
            # The student home only shows the button for these link forms.
            card["cta_ok"] = (url.startswith("/") and not url.startswith("//")) or url.startswith(("https://", "http://"))
            promo_cards.append(card)
        return render_template(
            "admin_promo_cards.html",
            active_admin_tab="promo",
            promo_cards=promo_cards,
        )

    # Terms, User experience and Notifications also have their own full pages.
    if tab == "terms":
        terms = _terms_view(db)
        members = db.execute(
            "SELECT id, full_name, email, class_terms_accepted_at, pt_terms_accepted_at FROM users WHERE role='user' ORDER BY full_name COLLATE NOCASE, email"
        ).fetchall()
        accepted = {kind: sum(1 for m in members if m[data["column"]]) for kind, data in terms.items()}
        return render_template(
            "admin_terms.html",
            active_admin_tab="terms",
            terms=terms,
            members=members,
            accepted=accepted,
        )
    if tab == "ux":
        field_config = get_user_experience_fields(db)
        return render_template(
            "admin_user_experience.html",
            active_admin_tab="ux",
            basic_fields=field_config.get("basic", []),
            oracol_fields=field_config.get("oracol", []),
        )
    if tab == "notifications":
        admin_log = db.execute(
            "SELECT * FROM notification_log WHERE direction = 'admin' ORDER BY id DESC LIMIT 50"
        ).fetchall()
        member_log = db.execute(
            "SELECT * FROM notification_log WHERE direction = 'member' ORDER BY id DESC LIMIT 50"
        ).fetchall()
        return render_template(
            "admin_notifications.html",
            active_admin_tab="notifications",
            push_enabled=push_is_configured(),
            push_public_key=push_vapid_public_key(),
            push_preferences=get_push_preferences(db, session.get("admin_user_id")),
            student_notifications_on=student_notifications_enabled(),
            admin_log=admin_log,
            member_log=member_log,
        )

    # Anything else shows Reports (the only legacy tab left).
    reports = _reports_overview(db)
    return render_template(
        "admin_settings.html",
        active_admin_tab="settings",
        total_classes_held=reports["total_classes_held"],
        total_attendances=reports["total_attendances"],
        total_unique_attendees=reports["total_unique_attendees"],
        total_moves_achieved=reports["total_moves_achieved"],
        revenue_by_month_plan=reports["revenue_by_month_plan"],
        revenue_months=reports["revenue_months"],
    )


@app.post("/admin/notifications/member-switch")
@admin_required
def admin_member_notifications_switch():
    turn_on = request.form.get("state") == "on"
    db = get_db()
    db.execute(
        "INSERT INTO app_settings (key, value) VALUES ('member_notifications', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("on" if turn_on else "off",),
    )
    db.commit()
    flash("Member notifications are now on." if turn_on else "Member notifications are now off.", "success")
    return redirect(url_for("admin_settings", tab="notifications") + "#member-notifications")


@app.route("/admin/terms", methods=["GET", "POST"])
@admin_required
def admin_terms():
    db = get_db()
    if request.method == "POST":
        kind = request.form.get("kind", "").strip().lower()
        if kind not in TERMS_KINDS:
            flash("Unknown terms type.", "error")
            return redirect(url_for("admin_settings", tab="terms"))
        text = request.form.get("text", "").strip()
        label = request.form.get("label", "").strip() or TERMS_KINDS[kind]["label"]
        db.execute(
            """INSERT INTO studio_terms (kind, label, text, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(kind) DO UPDATE SET label=excluded.label, text=excluded.text, updated_at=excluded.updated_at""",
            (kind, label, text, datetime.utcnow().isoformat()),
        )
        db.commit()
        flash(f"Terms updated: {label}", "success")
        return redirect(url_for("admin_settings", tab="terms"))

    return redirect(url_for("admin_settings", tab="terms"))


@app.route("/admin/promo-cards", methods=["GET", "POST"])
@admin_required
def admin_promo_cards():
    db = get_db()

    def sort_order_value():
        try:
            return int(request.form.get("sort_order", 0) or 0)
        except ValueError:
            return 0

    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "add":
            db.execute(
                "INSERT INTO home_promo_cards (tag,title,body,cta_label,cta_url,accent_color,sort_order,is_active,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (request.form.get("tag","CHECKOUT").strip(),
                 request.form.get("title","").strip(),
                 request.form.get("body","").strip() or None,
                 request.form.get("cta_label","").strip() or None,
                 request.form.get("cta_url","").strip() or None,
                 request.form.get("accent_color","#6b1f4a").strip(),
                 sort_order_value(),
                 1 if request.form.get("is_active") else 0,
                 datetime.utcnow().isoformat())
            )
            db.commit()
        elif action == "edit":
            card_id = request.form.get("card_id", type=int)
            if card_id:
                db.execute(
                    "UPDATE home_promo_cards SET tag=?, title=?, body=?, cta_label=?, cta_url=?, accent_color=?, sort_order=?, is_active=? WHERE id=?",
                    (request.form.get("tag", "CHECKOUT").strip(),
                     request.form.get("title", "").strip(),
                     request.form.get("body", "").strip() or None,
                     request.form.get("cta_label", "").strip() or None,
                     request.form.get("cta_url", "").strip() or None,
                     request.form.get("accent_color", "#6b1f4a").strip(),
                     sort_order_value(),
                     1 if request.form.get("is_active") else 0,
                     card_id)
                )
                db.commit()
        elif action == "delete":
            card_id = request.form.get("card_id",type=int)
            if card_id:
                db.execute("DELETE FROM home_promo_cards WHERE id=?", (card_id,))
                db.commit()
        elif action == "toggle":
            card_id = request.form.get("card_id",type=int)
            if card_id:
                db.execute("UPDATE home_promo_cards SET is_active = CASE WHEN is_active=1 THEN 0 ELSE 1 END WHERE id=?", (card_id,))
                db.commit()
        return redirect(url_for("admin_promo_cards"))
    cards = db.execute("SELECT * FROM home_promo_cards ORDER BY sort_order ASC, id ASC").fetchall()
    return redirect(url_for("admin_settings", tab="promo"))


def _clip_text(value, limit):
    text = (value or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


@app.get("/admin/studio/overview")
@admin_required
def admin_studio_overview():
    """Studio landing: the student experience first, then content tiles, then configuration.
    Every figure is counted from existing tables; nothing is estimated."""
    db = get_db()

    # Student experience: what the student Home shows right now (same rules as home()).
    upcoming = [c for c in get_schedule_rows() if not c["is_past"]]
    promo_rows = db.execute("SELECT * FROM home_promo_cards ORDER BY sort_order ASC, id ASC").fetchall()
    live_promos = [r for r in promo_rows if r["is_active"]]
    featured = live_promos[0] if live_promos else None
    plans_shown = [o for o in get_price_options() if (o["name"] or "").strip().lower() != "firemsn pass"]
    student = {
        "classes": sum(1 for c in upcoming if not c.get("is_event")),
        "events": sum(1 for c in upcoming if c.get("is_event")),
        "plans": len(plans_shown),
        "live_promos": len(live_promos),
        "featured": {
            "tag": _clip_text(featured["tag"], 24),
            "title": _clip_text(featured["title"], 90),
            "body": _clip_text(featured["body"], 140),
            "cta_label": _clip_text(featured["cta_label"], 30),
        } if featured else None,
        "view_url": url_for("home", preview=1),
    }

    # Polibrary
    cat_counts = {
        r["category"]: r["cnt"]
        for r in db.execute("SELECT category, COUNT(*) AS cnt FROM pole_moves GROUP BY category").fetchall()
    }
    combos = cat_counts.get("combos", 0)
    transitions = cat_counts.get("transitions", 0)
    polibrary_tile = {
        "moves": sum(cnt for key, cnt in cat_counts.items() if key not in ("combos", "transitions")),
        "combos": combos,
        "transitions": transitions,
    }

    # Bingo
    bingo_items = db.execute("SELECT COUNT(*) FROM bingo_items").fetchone()[0]
    bingo_tile = {
        "item_count": bingo_items,
        "players": db.execute("SELECT COUNT(DISTINCT user_id) FROM user_bingo_cards").fetchone()[0],
        "card_size": BINGO_SIZE,
        "short_by": max(BINGO_SIZE - bingo_items, 0) if bingo_items else 0,
    }

    # Promo cards
    promo_tile = {
        "total": len(promo_rows),
        "live": len(live_promos),
        "featured": student["featured"],
    }

    # Studio info
    studio = db.execute("SELECT description, owners FROM studio WHERE id = 1").fetchone()
    studio_tile = {
        "description": _clip_text(studio["description"] if studio else "", 140),
        "owners": _clip_text(studio["owners"] if studio else "", 80),
        "announcements": db.execute("SELECT COUNT(*) FROM announcements").fetchone()[0],
    }

    # Configuration
    terms_updated = db.execute("SELECT MAX(updated_at) FROM studio_terms").fetchone()[0]
    members_total = db.execute("SELECT COUNT(*) FROM users WHERE role = 'user'").fetchone()[0]
    class_terms_ok = db.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'user' AND class_terms_accepted_at IS NOT NULL AND class_terms_accepted_at != ''"
    ).fetchone()[0]
    ux_fields = get_user_experience_fields(db)
    config = {
        "terms_updated": (terms_updated or "")[:10],
        "members_total": members_total,
        "class_terms_ok": class_terms_ok,
        "ux_basic_on": sum(1 for f in ux_fields["basic"] if f["is_enabled"]),
        "ux_basic_total": len(ux_fields["basic"]),
        "ux_oracol_on": sum(1 for f in ux_fields["oracol"] if f["is_enabled"]),
        "ux_oracol_total": len(ux_fields["oracol"]),
        "member_notifications": student_notifications_enabled(),
        "push_configured": push_is_configured(),
    }

    wrapped_start, wrapped_end = get_wrapped_range(db)
    wrapped_settings = {
        "enabled": wrapped_enabled(),
        "start": wrapped_start.isoformat(),
        "end": wrapped_end.isoformat(),
        "edition": period_info(wrapped_start, wrapped_end)["edition"],
        "students": db.execute(
            "SELECT id, full_name, email FROM users WHERE role IN ('user', 'instructor')"
            " ORDER BY full_name COLLATE NOCASE, id"
        ).fetchall(),
        "samples": [
            ("full", "Busy student"),
            ("new", "New member"),
            ("empty", "No activity"),
        ],
    }

    return render_template(
        "admin_studio_overview.html",
        student=student,
        polibrary=polibrary_tile,
        bingo=bingo_tile,
        promos=promo_tile,
        studio=studio_tile,
        config=config,
        wrapped=wrapped_settings,
    )


@app.post("/admin/wrapped/settings")
@admin_required
def admin_wrapped_settings():
    """Save the student switch and the recap dates together; nothing is saved unless both are valid."""
    back = url_for("admin_studio_overview") + "#wrapped"
    state = request.form.get("state")
    if state not in {"on", "off"}:
        flash("Choose whether Wrapped is on or off for students.", "error")
        return redirect(back)
    start, end, error = parse_wrapped_range(request.form.get("start"), request.form.get("end"))
    if error:
        flash(error, "error")
        return redirect(back)
    db = get_db()
    for key, value in (("wrapped_enabled", state), ("wrapped_start", start.isoformat()), ("wrapped_end", end.isoformat())):
        db.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
    db.commit()
    flash(f"Wrapped is {state} for students, covering {start.isoformat()} to {end.isoformat()}.", "success")
    return redirect(back)


@app.route("/admin/studio", methods=["GET", "POST"])
@admin_required
def admin_studio():
    """Studio info + announcements editor (used to live on /admin)."""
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
        return redirect(url_for("admin_studio"))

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
        return redirect(f"{url_for('admin_studio')}#announcements")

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
    return redirect(f"{url_for('admin_studio')}#announcements")


@app.post("/admin/announcements/<int:announcement_id>/edit")
@admin_required
def admin_edit_announcement(announcement_id):
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    if not title or not body:
        flash("Announcement title and text are required.", "error")
        return redirect(f"{url_for('admin_studio')}#announcements")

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
    return redirect(f"{url_for('admin_studio')}#announcements")


@app.post("/admin/announcements/<int:announcement_id>/move")
@admin_required
def admin_move_announcement(announcement_id):
    direction = (request.form.get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        flash("Invalid move direction.", "error")
        return redirect(f"{url_for('admin_studio')}#announcements")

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
        return redirect(f"{url_for('admin_studio')}#announcements")

    current_index = announcement_ids.index(announcement_id)
    if direction == "up":
        if current_index == 0:
            flash("Announcement is already at the top.", "info")
            return redirect(f"{url_for('admin_studio')}#announcements")
        swap_index = current_index - 1
    else:
        if current_index == len(announcements) - 1:
            flash("Announcement is already at the bottom.", "info")
            return redirect(f"{url_for('admin_studio')}#announcements")
        swap_index = current_index + 1

    current_item = announcements[current_index]
    swap_item = announcements[swap_index]
    db.execute("UPDATE announcements SET sort_order = ? WHERE id = ?", (swap_item["sort_order"], current_item["id"]))
    db.execute("UPDATE announcements SET sort_order = ? WHERE id = ?", (current_item["sort_order"], swap_item["id"]))
    db.commit()
    flash("Announcement order updated.", "success")
    return redirect(f"{url_for('admin_studio')}#announcements")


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
    return redirect(f"{url_for('admin_studio')}#announcements")


# --- Vertical Deals (admin CRUD) --------------------------------------------
@app.post("/admin/deals/add")
@admin_required
def admin_add_deal():
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    valid_until = (request.form.get("valid_until", "") or "").strip() or None
    availability_window = (request.form.get("availability_window", "") or "").strip() or None
    if availability_window and availability_window not in DEAL_AVAILABILITY_OPTIONS:
        availability_window = None
    if not title or not body:
        flash("Deal title and text are required.", "error")
        return redirect(f"{url_for('admin_price_options')}#deals")

    db = get_db()
    next_sort_order = db.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM deals"
    ).fetchone()[0]
    db.execute(
        "INSERT INTO deals (title, body, valid_until, availability_window, sort_order, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (title, body, valid_until, availability_window, next_sort_order, datetime.utcnow().isoformat()),
    )
    db.commit()
    flash("Deal added.", "success")
    return redirect(url_for("memberships_page"))


@app.post("/admin/deals/<int:deal_id>/edit")
@admin_required
def admin_edit_deal(deal_id):
    title = request.form.get("title", "").strip()
    body = request.form.get("body", "").strip()
    valid_until = (request.form.get("valid_until", "") or "").strip() or None
    availability_window = (request.form.get("availability_window", "") or "").strip() or None
    if availability_window and availability_window not in DEAL_AVAILABILITY_OPTIONS:
        availability_window = None
    if not title or not body:
        flash("Deal title and text are required.", "error")
        return redirect(f"{url_for('admin_price_options')}#deals")

    db = get_db()
    updated_rows = db.execute(
        "UPDATE deals SET title = ?, body = ?, valid_until = ?, availability_window = ? WHERE id = ?",
        (title, body, valid_until, availability_window, deal_id),
    ).rowcount
    db.commit()
    if updated_rows:
        flash("Deal updated.", "success")
    else:
        flash("Deal not found.", "error")
    return redirect(url_for("memberships_page"))


@app.post("/admin/deals/<int:deal_id>/move")
@admin_required
def admin_move_deal(deal_id):
    direction = (request.form.get("direction") or "").strip().lower()
    if direction not in {"up", "down"}:
        flash("Invalid move direction.", "error")
        return redirect(f"{url_for('admin_price_options')}#deals")

    db = get_db()
    rows = db.execute(
        """
        SELECT id, sort_order, created_at
        FROM deals
        ORDER BY sort_order DESC, datetime(created_at) DESC, id DESC
        """
    ).fetchall()
    ids = [row["id"] for row in rows]
    if deal_id not in ids:
        flash("Deal not found.", "error")
        return redirect(f"{url_for('admin_price_options')}#deals")

    current_index = ids.index(deal_id)
    if direction == "up":
        if current_index == 0:
            flash("Deal is already at the top.", "info")
            return redirect(f"{url_for('admin_price_options')}#deals")
        swap_index = current_index - 1
    else:
        if current_index == len(rows) - 1:
            flash("Deal is already at the bottom.", "info")
            return redirect(f"{url_for('admin_price_options')}#deals")
        swap_index = current_index + 1

    current_item = rows[current_index]
    swap_item = rows[swap_index]
    db.execute("UPDATE deals SET sort_order = ? WHERE id = ?", (swap_item["sort_order"], current_item["id"]))
    db.execute("UPDATE deals SET sort_order = ? WHERE id = ?", (current_item["sort_order"], swap_item["id"]))
    db.commit()
    flash("Deal order updated.", "success")
    return redirect(f"{url_for('admin_price_options')}#deals")


@app.post("/admin/deals/<int:deal_id>/delete")
@admin_required
def admin_delete_deal(deal_id):
    db = get_db()
    deleted_rows = db.execute(
        "DELETE FROM deals WHERE id = ?",
        (deal_id,),
    ).rowcount
    db.commit()
    if deleted_rows:
        flash("Deal deleted.", "info")
    else:
        flash("Deal not found.", "error")
    return redirect(f"{url_for('admin_price_options')}#deals")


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
        deal_availability_options=DEAL_AVAILABILITY_OPTIONS,
        expiring_soon=expiring_soon,
        recently_activated=recently_activated,
        membership_stats=membership_stats,
        deals=get_deals(db),
        active_admin_tab="memberships",
        class_types=db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall(),
    )


@app.get("/admin/pole-dictionary")
@admin_or_instructor_required
def admin_pole_dictionary():
    category = get_valid_pole_category(request.args.get("category", "").strip())
    edit_combo_id = request.args.get("edit_combo_id", "").strip()
    edit_transition_id = request.args.get("edit_transition_id", "").strip()
    edit_move_id = request.args.get("edit_move_id", "").strip()
    labels = {key: label for key, label in POLE_MOVE_CATEGORIES}
    combo_source_moves_by_category = get_combo_source_moves_by_category() if category == "combos" else {}
    combo_source_categories = [
        {"key": key, "label": labels.get(key, key)} for key in COMBO_SOURCE_CATEGORIES
    ]
    transition_source_moves_by_category = get_transition_source_moves_by_category() if category == "transitions" else {}
    transition_source_categories = [
        {"key": key, "label": labels.get(key, key)} for key in TRANSITION_SOURCE_CATEGORIES
    ]
    moves = get_admin_pole_dictionary_moves(category)
    edit_combo = None
    if category == "combos" and edit_combo_id.isdigit():
        target_id = int(edit_combo_id)
        edit_combo = next((item for item in moves if item["id"] == target_id), None)
    edit_transition = None
    if category == "transitions" and edit_transition_id.isdigit():
        target_id = int(edit_transition_id)
        edit_transition = next((item for item in moves if item["id"] == target_id), None)
    edit_move = None
    if edit_move_id.isdigit():
        target_id = int(edit_move_id)
        edit_move = next((item for item in moves if item["id"] == target_id), None)

    db = get_db()
    category_counts = {
        row["category"]: row["total"]
        for row in db.execute("SELECT category, COUNT(*) AS total FROM pole_moves GROUP BY category").fetchall()
    }

    # Admins get the v2 layout; instructors keep the legacy page (they have no v2 shell).
    template_name = (
        "admin_pole_dictionary.html"
        if session.get("role") == "admin"
        else "admin_pole_dictionary_legacy.html"
    )
    return render_template(
        template_name,
        category_counts=category_counts,
        category_labels=labels,
        active_admin_tab="pole_dictionary",
        pole_categories=get_pole_categories(),
        active_dictionary_tab=category,
        active_dictionary_label=labels.get(category, category),
        moves=moves,
        edit_move=edit_move,
        edit_combo=edit_combo,
        combo_levels=COMBO_LEVEL_OPTIONS,
        combo_source_categories=combo_source_categories,
        combo_source_moves_by_category=combo_source_moves_by_category,
        edit_transition=edit_transition,
        transition_source_categories=transition_source_categories,
        transition_source_moves_by_category=transition_source_moves_by_category,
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
        "stats.html",
        **_stats_leaderboards(db),
    )


def _instructor_name_keys(user):
    """Lowercase names a class's free-text "instructor" can use for this person: full name, nickname or first name."""
    full = (user["full_name"] or "").strip().lower()
    keys = {full, (user["preferred_name"] or "").strip().lower()}
    if full:
        keys.add(full.split()[0])
    keys.discard("")
    return keys


def _instructor_class_type_names(db, user_id):
    rows = db.execute(
        """
        SELECT ict.class_type_name AS name
        FROM instructor_class_types ict
        LEFT JOIN class_types ct ON lower(ct.name) = lower(ict.class_type_name)
        WHERE ict.instructor_user_id = ? AND COALESCE(ct.is_event, 0) = 0
        ORDER BY ict.class_type_name COLLATE NOCASE
        """,
        (user_id,),
    ).fetchall()
    return [row["name"] for row in rows]


def _instructor_past_classes(db, user, now_local):
    """Past classes in this instructor's class types, plus any listed under their name, newest first,
    with who attended and what the class earned."""
    keys = sorted(_instructor_name_keys(user))
    types = [name.lower() for name in _instructor_class_type_names(db, user["id"])]
    conditions, params = [], []
    if types:
        conditions.append(f"(lower(trim(class_type)) IN ({','.join('?' for _ in types)}) AND COALESCE(is_event, 0) = 0)")
        params.extend(types)
    if keys:
        conditions.append(f"lower(trim(instructor)) IN ({','.join('?' for _ in keys)})")
        params.extend(keys)
    if not conditions:
        return [], 0
    class_rows = db.execute(
        f"""
        SELECT id, title, start_time, duration_minutes, class_type
        FROM classes
        WHERE {' OR '.join(conditions)}
        ORDER BY start_time DESC
        """,
        params,
    ).fetchall()
    past = []
    for row in class_rows:
        try:
            start = parse_class_time(row["start_time"])
        except ValueError:
            continue
        if start < now_local:
            past.append((row, start))
    past = past[:40]
    if not past:
        return [], 0
    ids = [row["id"] for row, _start in past]
    id_placeholders = ",".join("?" for _ in ids)
    people_by_class = {}
    for person in db.execute(
        f"""
        SELECT id, class_id, participant_name, participant_email, status, paid_today, price_ron, price_option_id
        FROM enrollments
        WHERE class_id IN ({id_placeholders})
        ORDER BY created_at ASC
        """,
        ids,
    ).fetchall():
        people_by_class.setdefault(person["class_id"], []).append(person)
    cards = []
    grand_total = 0
    my_types = set(types)
    price_options = [dict(option) for option in get_price_options()]
    emails = {
        (person["participant_email"] or "").strip().lower()
        for people in people_by_class.values() for person in people
        if (person["participant_email"] or "").strip()
    }
    user_by_email = {}
    if emails:
        user_by_email = {
            row["email"]: row["id"] for row in db.execute(
                f"SELECT id, lower(email) AS email FROM users WHERE lower(email) IN ({','.join('?' for _ in emails)})",
                list(emails),
            ).fetchall()
        }
    active_lanes = {
        (row["user_id"], row["lane"]) for row in db.execute(
            "SELECT user_id, lower(category) AS lane FROM user_memberships WHERE status = 'active'"
        ).fetchall()
    }
    for row, start in past:
        people = people_by_class.get(row["id"], [])
        class_type = (row["class_type"] or "").strip()
        can_manage = class_type.lower() in my_types
        attendees = []
        rows_for_form = []
        candidates = []
        seen = set()
        for person in people:
            if person["status"] != "enrolled":
                continue
            name = (person["participant_name"] or "").strip()
            if not name:
                name = (person["participant_email"] or "").split("@")[0] or "Guest"
            attendees.append(name)
            rows_for_form.append({
                "enrollment_id": person["id"], "name": name,
                "price_option_id": person["price_option_id"], "paid": bool(person["paid_today"]),
            })
            email = (person["participant_email"] or "").strip().lower()
            uid = user_by_email.get(email)
            if uid and email not in seen and (uid, class_type.lower()) not in active_lanes:
                seen.add(email)
                candidates.append({"email": email, "name": name})
        plans = [
            {"id": option["id"], "name": option["name"]}
            for option in price_options
            if option.get("is_membership") and _price_option_matches_class_type(option, class_type)
        ]
        earned = sum((person["price_ron"] or 0) for person in people if person["paid_today"])
        grand_total += earned
        end = start + timedelta(minutes=row["duration_minutes"] or 90)
        cards.append({
            "title": row["title"],
            "class_type": row["class_type"],
            "date_label": f"{start.strftime('%a')} {start.day} {start.strftime('%b')}",
            "time_range": f"{start.strftime('%H:%M')}\u2013{end.strftime('%H:%M')}",
            "id": row["id"],
            "date_iso": start.date().isoformat(),
            "attendees": attendees,
            "people": rows_for_form,
            "candidates": candidates,
            "plans": plans,
            "can_manage": can_manage,
            "earned": earned,
        })
    return cards, grand_total


def _instructor_stats(db, user, now_local):
    """Totals for the hub header, over every past class in the instructor's class types (or under their name)."""
    keys = sorted(_instructor_name_keys(user))
    types = [name.lower() for name in _instructor_class_type_names(db, user["id"])]
    conditions, params = [], []
    if types:
        conditions.append(f"(lower(trim(class_type)) IN ({','.join('?' for _ in types)}) AND COALESCE(is_event, 0) = 0)")
        params.extend(types)
    if keys:
        conditions.append(f"lower(trim(instructor)) IN ({','.join('?' for _ in keys)})")
        params.extend(keys)
    stats = {"classes": 0, "members": 0, "earned": 0}
    if not conditions:
        return stats
    past_ids = []
    for row in db.execute(f"SELECT id, start_time FROM classes WHERE {' OR '.join(conditions)}", params).fetchall():
        try:
            if parse_class_time(row["start_time"]) < now_local:
                past_ids.append(row["id"])
        except ValueError:
            continue
    stats["classes"] = len(past_ids)
    if not past_ids:
        return stats
    marks = ",".join("?" for _ in past_ids)
    stats["members"] = db.execute(
        f"""
        SELECT COUNT(DISTINCT u.id)
        FROM enrollments e JOIN users u ON lower(u.email) = lower(e.participant_email)
        WHERE e.class_id IN ({marks}) AND e.status = 'enrolled'
        """,
        past_ids,
    ).fetchone()[0]
    stats["earned"] = db.execute(
        f"SELECT COALESCE(SUM(price_ron), 0) FROM enrollments WHERE class_id IN ({marks}) AND paid_today = 1",
        past_ids,
    ).fetchone()[0]
    return stats


def _instructor_upcoming_classes(db, user_id, now_local):
    """Upcoming classes of the instructor's own class types, soonest first, with booking counts."""
    types = [name.lower() for name in _instructor_class_type_names(db, user_id)]
    if not types:
        return []
    placeholders = ",".join("?" for _ in types)
    rows = db.execute(
        f"""
        SELECT c.id, c.title, c.start_time, c.duration_minutes, c.capacity, c.class_type, c.instructor,
               SUM(CASE WHEN e.status = 'enrolled' THEN 1 ELSE 0 END) AS booked,
               SUM(CASE WHEN e.status = 'waiting' THEN 1 ELSE 0 END) AS waiting
        FROM classes c
        LEFT JOIN enrollments e ON e.class_id = c.id
        WHERE lower(trim(c.class_type)) IN ({placeholders}) AND COALESCE(c.is_event, 0) = 0
        GROUP BY c.id
        ORDER BY c.start_time ASC
        """,
        types,
    ).fetchall()
    cards = []
    for row in rows:
        try:
            start = parse_class_time(row["start_time"])
        except ValueError:
            continue
        if start < now_local:
            continue
        end = start + timedelta(minutes=row["duration_minutes"] or 90)
        instructor = (row["instructor"] or "").strip()
        cards.append({
            "id": row["id"],
            "title": row["title"],
            "class_type": row["class_type"],
            "instructor": instructor if instructor and instructor != "Staff" else "",
            "date_label": f"{start.strftime('%a')} {start.day} {start.strftime('%b')}",
            "time_range": f"{start.strftime('%H:%M')}\u2013{end.strftime('%H:%M')}",
            "booked": row["booked"] or 0,
            "waiting": row["waiting"] or 0,
            "capacity": row["capacity"],
        })
        if len(cards) == 20:
            break
    return cards


def _render_instructor_hub(form=None, error=None, open_add=False):
    db = get_db()
    user = db.execute(
        "SELECT id, full_name, preferred_name, bio, specialty FROM users WHERE id = ?", (session.get("user_id"),)
    ).fetchone()
    if not user:
        clear_user_session()
        return redirect(url_for("login"))
    past_classes, _shown_earned = _instructor_past_classes(db, user, get_current_time())
    stats = _instructor_stats(db, user, get_current_time())
    total_earned = stats["earned"]
    return render_template(
        "instructor_hub.html",
        me=user,
        class_types=_instructor_class_type_names(db, user["id"]),
        level_options=CLASS_LEVEL_OPTIONS,
        upcoming_classes=_instructor_upcoming_classes(db, user["id"], get_current_time()),
        past_classes=past_classes,
        price_options=[dict(option) for option in get_price_options()],
        total_earned=total_earned,
        stats=stats,
        form=form or {},
        add_error=error,
        open_add=open_add,
    )


@app.get("/instructor")
@instructor_required
def instructor_hub():
    return _render_instructor_hub()


@app.post("/instructor/classes/add")
@instructor_required
def instructor_add_class():
    db = get_db()
    user = db.execute("SELECT id, full_name FROM users WHERE id = ?", (session.get("user_id"),)).fetchone()
    form = {key: (request.form.get(key) or "").strip() for key in
            ("class_type", "title", "class_level", "description", "start_time", "capacity", "duration_minutes",
             "enrollment_status", "opens_at_local", "enrollment_opens_at")}

    def fail(message):
        return _render_instructor_hub(form=form, error=message, open_add=True)

    allowed = {name.lower(): name for name in _instructor_class_type_names(db, user["id"])}
    class_type = allowed.get(form["class_type"].lower())
    if not class_type:
        return fail("Choose one of your own class types.")
    title = form["title"][:120]
    if not title:
        return fail("Give the class a title.")
    try:
        datetime.fromisoformat(form["start_time"])
    except ValueError:
        return fail("Pick a valid date and time.")
    try:
        capacity = int(form["capacity"] or 12)
        duration = int(form["duration_minutes"] or 90)
    except ValueError:
        return fail("Capacity and length must be numbers.")
    if not 1 <= capacity <= 200:
        return fail("Capacity must be between 1 and 200.")
    if not 15 <= duration <= 480:
        return fail("Length must be between 15 and 480 minutes.")
    enrollment_status = get_valid_class_enrollment_status(form["enrollment_status"])
    opens_at = None
    if enrollment_status == "closed" and form["enrollment_opens_at"]:
        # The browser sends this already converted to UTC, the same as the admin class form.
        try:
            datetime.fromisoformat(form["enrollment_opens_at"])
        except ValueError:
            return fail("Pick a valid time for bookings to open.")
        opens_at = form["enrollment_opens_at"]
    if is_write_rate_limited("instructor-add-class"):
        return fail("Please wait a few seconds and try again.")

    db.execute(
        """
        INSERT INTO classes (title, description, instructor, start_time, capacity, enrollment_status,
                             enrollment_opens_at, class_type, class_level, is_event, duration_minutes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (title, form["description"][:1000], user["full_name"], form["start_time"], capacity,
         enrollment_status, opens_at, class_type, get_valid_class_level(form["class_level"]), duration),
    )
    db.commit()
    flash("Class added. It's on the schedule now.", "success")
    return redirect(url_for("instructor_hub"))


@app.post("/instructor/bio")
@instructor_required
def instructor_save_bio():
    if is_write_rate_limited("instructor-bio"):
        flash("Please wait a few seconds.", "error")
        return redirect(url_for("instructor_hub", open="bio"))
    bio = (request.form.get("bio") or "").strip()[:2000] or None
    specialty = (request.form.get("specialty") or "").strip()[:200] or None
    db = get_db()
    db.execute("UPDATE users SET bio = ?, specialty = ? WHERE id = ?", (bio, specialty, session.get("user_id")))
    db.commit()
    flash("Your bio is saved.", "success")
    return redirect(url_for("instructor_hub", open="bio"))


def send_studio_enquiry_email(enquiry):
    admin_email = os.getenv("ADMIN_EMAIL", "").strip()
    if not admin_email:
        return

    lines = [
        f"From: {enquiry['name']} ({enquiry['email']})",
        f"Phone: {enquiry['phone'] or '-'}",
        f"What for: {enquiry['purpose'] or '-'}",
        f"Preferred date: {enquiry['preferred_date'] or '-'}",
        f"People: {enquiry['people'] or '-'}",
        "",
        enquiry["message"],
    ]
    message = EmailMessage()
    message["Subject"] = f"Studio enquiry from {enquiry['name']}"
    message["To"] = admin_email
    message["Reply-To"] = enquiry["email"]
    message.set_content(
        "Someone asked about booking the studio.\n\n"
        + "\n".join(lines)
        + "\n\nYou can also find it on the admin Requests page:\n"
        "https://verticalarts.ro/admin/requests"
    )
    _smtp_send(message)


STUDIO_ENQUIRY_PURPOSES = ["Private party", "Photo or video shoot", "Workshop or class", "Team event", "Something else"]


@app.route("/book-the-studio", methods=["GET", "POST"])
def book_studio():
    form = {
        "name": (session.get("user_name") or "").strip(),
        "email": (session.get("user_email") or "").strip(),
        "phone": "",
        "purpose": "",
        "preferred_date": "",
        "people": "",
        "message": "",
    }
    errors = {}
    if request.method == "POST":
        for key in form:
            form[key] = (request.form.get(key) or "").strip()
        form["name"] = form["name"][:120]
        form["email"] = form["email"][:200]
        form["phone"] = form["phone"][:40]
        form["message"] = form["message"][:2000]

        if not form["name"]:
            errors["name"] = "Please tell us your name."
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", form["email"]):
            errors["email"] = "Please enter a valid email."
        if not form["message"]:
            errors["message"] = "Tell us a bit about what you have in mind."
        purpose = form["purpose"] if form["purpose"] in STUDIO_ENQUIRY_PURPOSES else ""
        preferred_date = ""
        if form["preferred_date"]:
            try:
                preferred_date = _date.fromisoformat(form["preferred_date"]).isoformat()
            except ValueError:
                errors["preferred_date"] = "Please pick a valid date."
        people = None
        if form["people"]:
            if form["people"].isdigit() and 1 <= int(form["people"]) <= 500:
                people = int(form["people"])
            else:
                errors["people"] = "Please enter how many people, as a number."

        if not errors and is_write_rate_limited("studio-enquiry"):
            errors["form"] = "Too many requests in a row. Please wait a moment and try again."

        if not errors:
            db = get_db()
            db.execute(
                """
                INSERT INTO studio_enquiries (user_id, name, email, phone, purpose, preferred_date, people, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.get("user_id"),
                    form["name"],
                    form["email"],
                    form["phone"] or None,
                    purpose or None,
                    preferred_date or None,
                    people,
                    form["message"],
                    datetime.utcnow().isoformat(),
                ),
            )
            db.commit()
            send_studio_enquiry_email({
                "name": form["name"],
                "email": form["email"],
                "phone": form["phone"],
                "purpose": purpose,
                "preferred_date": preferred_date,
                "people": people,
                "message": form["message"],
            })
            return redirect(url_for("book_studio", sent=1))

    return render_template(
        "book_studio.html",
        form=form,
        errors=errors,
        sent=request.method == "GET" and request.args.get("sent") == "1",
        purposes=STUDIO_ENQUIRY_PURPOSES,
    )


@app.get("/admin/requests")
@admin_required
def admin_requests():
    db = get_db()
    studio_enquiries = [
        dict(row) for row in db.execute(
            "SELECT * FROM studio_enquiries WHERE status = 'new' ORDER BY datetime(created_at) ASC"
        ).fetchall()
    ]
    for item in studio_enquiries:
        try:
            item["created_label"] = datetime.fromisoformat(item["created_at"]).strftime("%a %d %b, %H:%M")
        except (TypeError, ValueError):
            item["created_label"] = ""
    studio_blocks = []
    now_value = get_current_time()
    for row in db.execute("SELECT * FROM studio_blocks ORDER BY start_time ASC").fetchall():
        try:
            start_dt, end_dt = datetime.fromisoformat(row["start_time"]), datetime.fromisoformat(row["end_time"])
        except ValueError:
            continue
        if end_dt > now_value:
            studio_blocks.append({
                "id": row["id"],
                "note": row["note"],
                "date_label": start_dt.strftime("%a %d %b"),
                "time_label": f"{start_dt.strftime('%H:%M')}\u2013{end_dt.strftime('%H:%M')}",
            })
    return render_template(
        "admin_requests.html",
        active_admin_tab="requests",
        calendar=build_admin_week_calendar(db, get_requested_week_start(request.args.get("week_start"))),
        studio_blocks=studio_blocks,
        today_iso=now_value.date().isoformat(),
        studio_enquiries=studio_enquiries,
        pending_open_training=get_open_training_requests(db, status="pending"),
        approved_open_training=get_open_training_requests(db, status="approved"),
        rejected_open_training=get_open_training_requests(db, status="rejected"),
        open_training_duration_hours=OPEN_TRAINING_DURATION_HOURS,
    )


@app.post("/admin/studio-blocks")
@admin_required
def admin_add_studio_block():
    """Book the studio for a stretch of time. It is not a class: members just see it as busy."""
    db = get_db()
    day = (request.form.get("block_date") or "").strip()
    start_raw = (request.form.get("block_start") or "").strip()
    end_raw = (request.form.get("block_end") or "").strip()
    try:
        start_dt = datetime.fromisoformat(f"{day}T{start_raw}")
        end_dt = datetime.fromisoformat(f"{day}T{end_raw}")
    except ValueError:
        flash("Please choose a date, a start time and an end time.", "error")
        return redirect(url_for("admin_requests"))
    if end_dt <= start_dt:
        flash("The end time must be after the start time.", "error")
        return redirect(url_for("admin_requests"))
    if end_dt <= get_current_time():
        flash("That time has already passed.", "error")
        return redirect(url_for("admin_requests"))
    overlaps = [
        label for busy_start, busy_end, _kind, label in get_open_training_busy_intervals(db)
        if start_dt < busy_end and end_dt > busy_start
    ]
    db.execute(
        "INSERT INTO studio_blocks (start_time, end_time, note, created_by_user_id, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            start_dt.isoformat(timespec="minutes"),
            end_dt.isoformat(timespec="minutes"),
            " ".join((request.form.get("block_note") or "").split())[:200] or None,
            session.get("admin_user_id") or session.get("user_id"),
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    flash("Studio booked. Members can't request open training in that time.", "success")
    if overlaps:
        flash(f"Heads up: it overlaps {', '.join(sorted(set(overlaps)))}. Those stay as they are.", "info")
    return redirect(url_for("admin_requests"))


@app.post("/admin/studio-blocks/<int:block_id>/delete")
@admin_required
def admin_delete_studio_block(block_id):
    db = get_db()
    db.execute("DELETE FROM studio_blocks WHERE id = ?", (block_id,))
    db.commit()
    flash("Studio booking removed. That time is free again.", "success")
    return redirect(url_for("admin_requests"))


@app.get("/admin/requests/past")
@admin_required
def admin_requests_past():
    """User requests: what needs review, what is coming up, and what already happened (by month, read only)."""
    db = get_db()
    now_value = get_current_time()
    duration = timedelta(hours=OPEN_TRAINING_DURATION_HOURS)
    upcoming, past_by_month = [], []
    for item in get_open_training_requests(db, status="approved"):
        try:
            start_dt = datetime.fromisoformat(item["start_time"])
        except ValueError:
            continue
        if start_dt + duration > now_value:
            upcoming.append(item)
        else:
            if not past_by_month or past_by_month[-1]["key"] != start_dt.strftime("%Y-%m"):
                past_by_month.append({"key": start_dt.strftime("%Y-%m"), "label": start_dt.strftime("%B %Y"), "items": []})
            past_by_month[-1]["items"].append(item)
    # get_open_training_requests is oldest first: show the newest month, and the newest booking in it, first.
    past_by_month.reverse()
    for month in past_by_month:
        month["items"].reverse()
    return render_template(
        "admin_requests_past.html",
        active_admin_tab="requests",
        pending_requests=get_open_training_requests(db, status="pending"),
        upcoming_bookings=upcoming,
        past_by_month=past_by_month,
        past_count=sum(len(m["items"]) for m in past_by_month),
    )


@app.post("/admin/studio-enquiries/<int:enquiry_id>/handled")
@admin_required
def admin_studio_enquiry_handled(enquiry_id):
    db = get_db()
    db.execute(
        "UPDATE studio_enquiries SET status = 'handled', handled_at = ? WHERE id = ? AND status = 'new'",
        (datetime.utcnow().isoformat(), enquiry_id),
    )
    db.commit()
    flash("Studio enquiry marked as handled.", "info")
    return redirect(url_for("admin_requests"))


@app.get("/admin/bookings")
@admin_required
def admin_bookings():
    db = get_db()
    bookings = get_open_training_requests(db, status="approved")
    pending = get_open_training_requests(db, status="pending")
    all_users = db.execute(
        "SELECT id, full_name, email FROM users WHERE role = 'user' ORDER BY full_name COLLATE NOCASE"
    ).fetchall()
    return render_template(
        "admin_bookings.html",
        active_admin_tab="bookings",
        bookings=bookings,
        pending=pending,
        all_users=all_users,
        open_training_duration_hours=OPEN_TRAINING_DURATION_HOURS,
    )


@app.post("/admin/bookings/<int:booking_id>/set-price")
@admin_required
def admin_booking_set_price(booking_id):
    price_raw = request.form.get("price_ron", "").strip()
    price = None
    if price_raw:
        try:
            price = float(price_raw)
        except ValueError:
            flash("Invalid price.", "error")
            return redirect(url_for("admin_bookings"))
    get_db().execute(
        "UPDATE open_training_requests SET price_ron = ? WHERE id = ? AND status = 'approved'",
        (price, booking_id),
    )
    get_db().commit()
    flash("Price updated.", "success")
    return redirect(url_for("admin_bookings"))


@app.post("/admin/bookings/add")
@admin_required
def admin_booking_add():
    db = get_db()
    start_time_raw = request.form.get("start_time", "").strip()
    notes = request.form.get("notes", "").strip()
    price_raw = request.form.get("price_ron", "").strip()
    requester_id_raw = request.form.get("requester_user_id", "").strip()
    participant_ids = request.form.getlist("participant_ids")

    if not start_time_raw or not requester_id_raw.isdigit():
        flash("Start time and requester are required.", "error")
        return redirect(url_for("admin_bookings"))
    try:
        datetime.fromisoformat(start_time_raw)
    except ValueError:
        flash("Invalid start time.", "error")
        return redirect(url_for("admin_bookings"))

    price = None
    if price_raw:
        try:
            price = float(price_raw)
        except ValueError:
            flash("Invalid price.", "error")
            return redirect(url_for("admin_bookings"))

    now_iso = datetime.utcnow().isoformat()
    admin_id = session.get("admin_user_id") or session.get("user_id")
    cursor = db.execute(
        """INSERT INTO open_training_requests
           (requester_user_id, start_time, status, notes, price_ron, created_at, decided_at, decided_by_user_id)
           VALUES (?, ?, 'approved', ?, ?, ?, ?, ?)""",
        (int(requester_id_raw), start_time_raw, notes or None, price, now_iso, now_iso, admin_id),
    )
    req_id = cursor.lastrowid
    for pid in participant_ids:
        if pid.isdigit() and int(pid) != int(requester_id_raw):
            db.execute(
                "INSERT OR IGNORE INTO open_training_request_participants (request_id, user_id) VALUES (?, ?)",
                (req_id, int(pid)),
            )
    db.commit()
    flash("Booking added.", "success")
    return redirect(url_for("admin_bookings"))


@app.post("/admin/bookings/<int:booking_id>/edit")
@admin_required
def admin_booking_edit(booking_id):
    db = get_db()
    start_time_raw = request.form.get("start_time", "").strip()
    notes = request.form.get("notes", "").strip()
    price_raw = request.form.get("price_ron", "").strip()

    if start_time_raw:
        try:
            datetime.fromisoformat(start_time_raw)
        except ValueError:
            flash("Invalid start time.", "error")
            return redirect(url_for("admin_bookings"))

    price = None
    if price_raw:
        try:
            price = float(price_raw)
        except ValueError:
            flash("Invalid price.", "error")
            return redirect(url_for("admin_bookings"))

    db.execute(
        """UPDATE open_training_requests
           SET start_time = COALESCE(NULLIF(?, ''), start_time),
               notes = ?, price_ron = ?
           WHERE id = ?""",
        (start_time_raw, notes or None, price, booking_id),
    )
    db.commit()
    flash("Booking updated.", "success")
    return redirect(url_for("admin_bookings"))


@app.post("/admin/bookings/<int:booking_id>/delete")
@admin_required
def admin_booking_delete(booking_id):
    db = get_db()
    row = db.execute("SELECT * FROM open_training_requests WHERE id = ?", (booking_id,)).fetchone()
    if row:
        _delete_open_training(db, row)
        db.commit()
    flash("Booking deleted.", "success")
    return redirect(url_for("admin_bookings"))


# --- Class Catalog (admin only) ---------------------------------------------

CATALOG_TONE_OPTIONS = ["olive", "mustard", "plum", "cream"]


def get_class_catalog(db, only_active=False):
    rows = db.execute(
        """
        SELECT id, name, description, level, class_type, default_duration_minutes,
               default_capacity, color_tone, is_active, sort_order, created_at
        FROM class_catalog
        ORDER BY sort_order ASC, name COLLATE NOCASE
        """
    ).fetchall()
    items = []
    for row in rows:
        if only_active and not row["is_active"]:
            continue
        items.append(dict(row))
    return items


@app.get("/admin/catalog")
@admin_required
def admin_class_catalog():
    db = get_db()
    return render_template(
        "admin_class_catalog.html",
        active_admin_tab="catalog",
        catalog_items=get_class_catalog(db),
        class_types=db.execute(
            "SELECT * FROM class_types WHERE COALESCE(is_event, 0) = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall(),
        catalog_tab="templates" if request.args.get("tab") == "templates" else "types",
        class_type_options=CLASS_TYPE_OPTIONS,
        class_level_options=CLASS_LEVEL_OPTIONS,
        color_tone_options=CATALOG_TONE_OPTIONS,
    )


def _parse_int(value, default=None, minimum=None, maximum=None):
    raw = (value or "").strip()
    if not raw:
        return default
    try:
        result = int(raw)
    except ValueError:
        return default
    if minimum is not None and result < minimum:
        return default
    if maximum is not None and result > maximum:
        return default
    return result


@app.post("/admin/catalog/add")
@admin_required
def admin_add_catalog_item():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Class name is required.", "error")
        return redirect(url_for("admin_class_catalog", tab="templates"))
    db = get_db()
    next_sort = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM class_catalog").fetchone()[0]
    db.execute(
        """
        INSERT INTO class_catalog (
            name, description, level, class_type, default_duration_minutes,
            default_capacity, color_tone, is_active, sort_order, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (
            name[:120],
            (request.form.get("description") or "").strip()[:600] or None,
            get_valid_class_level(request.form.get("level")),
            get_valid_class_type(request.form.get("class_type")),
            _parse_int(request.form.get("default_duration_minutes"), default=90, minimum=15, maximum=240),
            _parse_int(request.form.get("default_capacity"), default=8, minimum=1, maximum=40),
            (request.form.get("color_tone") or "olive").strip().lower() if (request.form.get("color_tone") or "").strip().lower() in CATALOG_TONE_OPTIONS else "olive",
            next_sort,
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    flash("Class type added to the catalog.", "success")
    return redirect(url_for("admin_class_catalog", tab="templates"))


@app.post("/admin/catalog/<int:item_id>/edit")
@admin_required
def admin_edit_catalog_item(item_id):
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Class name is required.", "error")
        return redirect(url_for("admin_class_catalog", tab="templates"))
    color = (request.form.get("color_tone") or "olive").strip().lower()
    if color not in CATALOG_TONE_OPTIONS:
        color = "olive"
    db = get_db()
    updated = db.execute(
        """
        UPDATE class_catalog
        SET name = ?, description = ?, level = ?, class_type = ?,
            default_duration_minutes = ?, default_capacity = ?,
            color_tone = ?, is_active = ?
        WHERE id = ?
        """,
        (
            name[:120],
            (request.form.get("description") or "").strip()[:600] or None,
            get_valid_class_level(request.form.get("level")),
            get_valid_class_type(request.form.get("class_type")),
            _parse_int(request.form.get("default_duration_minutes"), default=90, minimum=15, maximum=240),
            _parse_int(request.form.get("default_capacity"), default=8, minimum=1, maximum=40),
            color,
            1 if request.form.get("is_active") == "on" else 0,
            item_id,
        ),
    ).rowcount
    db.commit()
    if updated:
        flash("Class type updated.", "success")
    else:
        flash("Class type not found.", "error")
    return redirect(url_for("admin_class_catalog", tab="templates"))


@app.post("/admin/catalog/<int:item_id>/delete")
@admin_required
def admin_delete_catalog_item(item_id):
    db = get_db()
    deleted = db.execute("DELETE FROM class_catalog WHERE id = ?", (item_id,)).rowcount
    db.commit()
    if deleted:
        flash("Class type removed.", "info")
    else:
        flash("Class type not found.", "error")
    return redirect(url_for("admin_class_catalog", tab="templates"))


# --- Team (instructors) -----------------------------------------------------

def get_instructor_profiles(db):
    rows = db.execute(
        """
        SELECT id, full_name, email, role, bio, specialty, instructor_photo_path,
               created_at
        FROM users
        WHERE role = 'instructor'
        ORDER BY full_name COLLATE NOCASE, email
        """
    ).fetchall()
    return [dict(row) for row in rows]


@app.route("/admin/bio", methods=["GET", "POST"])
@admin_or_instructor_required
def admin_bio():
    db = get_db()
    user_id = session.get("admin_user_id") or session.get("user_id")
    user = db.execute(
        "SELECT id, full_name, bio, specialty, instructor_photo_path FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if not user:
        flash("Profile not found.", "error")
        return redirect(url_for("admin_classes"))

    if request.method == "POST":
        action = request.form.get("action", "").strip()

        if action == "save_profile":
            bio = (request.form.get("bio") or "").strip() or None
            specialty = (request.form.get("specialty") or "").strip() or None
            photo_file = request.files.get("photo")
            photo_path = user["instructor_photo_path"]

            if photo_file and photo_file.filename:
                ext = os.path.splitext(photo_file.filename)[1].lower()
                if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                    flash("Photo must be jpg, png, webp or gif.", "error")
                    return redirect(url_for("admin_bio"))
                fname = f"profile_{user_id}{ext}"
                photo_file.save(os.path.join(INSTRUCTOR_UPLOAD_DIR, fname))
                photo_path = fname

            db.execute(
                "UPDATE users SET bio = ?, specialty = ?, instructor_photo_path = ? WHERE id = ?",
                (bio, specialty, photo_path, user_id),
            )
            db.commit()
            flash("Profile saved.", "success")
            return redirect(url_for("admin_bio"))

        if action == "add_gallery":
            img_file = request.files.get("gallery_image")
            caption = (request.form.get("caption") or "").strip() or None
            if not img_file or not img_file.filename:
                flash("Please select an image.", "error")
                return redirect(url_for("admin_bio"))
            ext = os.path.splitext(img_file.filename)[1].lower()
            if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                flash("Image must be jpg, png, webp or gif.", "error")
                return redirect(url_for("admin_bio"))
            import uuid
            fname = f"gallery_{user_id}_{uuid.uuid4().hex[:8]}{ext}"
            img_file.save(os.path.join(INSTRUCTOR_UPLOAD_DIR, fname))
            next_sort = db.execute(
                "SELECT COALESCE(MAX(sort_order),0)+1 FROM instructor_gallery WHERE user_id=?",
                (user_id,),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO instructor_gallery (user_id, image_path, caption, sort_order, created_at) VALUES (?,?,?,?,?)",
                (user_id, fname, caption, next_sort, datetime.utcnow().isoformat()),
            )
            db.commit()
            flash("Image added.", "success")
            return redirect(url_for("admin_bio"))

        if action == "delete_gallery":
            item_id = request.form.get("item_id", "").strip()
            if item_id.isdigit():
                row = db.execute(
                    "SELECT image_path FROM instructor_gallery WHERE id=? AND user_id=?",
                    (int(item_id), user_id),
                ).fetchone()
                if row:
                    try:
                        os.remove(os.path.join(INSTRUCTOR_UPLOAD_DIR, row["image_path"]))
                    except OSError:
                        pass
                    db.execute("DELETE FROM instructor_gallery WHERE id=?", (int(item_id),))
                    db.commit()
                    flash("Image removed.", "info")
            return redirect(url_for("admin_bio"))

        return redirect(url_for("admin_bio"))

    gallery = db.execute(
        "SELECT id, image_path, caption FROM instructor_gallery WHERE user_id=? ORDER BY sort_order ASC, id ASC",
        (user_id,),
    ).fetchall()
    return render_template(
        "admin_bio.html",
        active_admin_tab="bio",
        user=user,
        gallery=gallery,
    )


@app.get("/admin/team")
@admin_required
def admin_team():
    db = get_db()
    return render_template(
        "admin_team.html",
        active_admin_tab="team",
        instructors=get_instructor_profiles(db),
    )


@app.route("/admin/instructors", methods=["GET", "POST"])
@admin_required
def admin_instructors():
    db = get_db()
    if request.method == "POST":
        instructor_id = request.form.get("instructor_id", "").strip()
        if not instructor_id.isdigit():
            flash("Invalid instructor.", "error")
            return redirect(url_for("admin_instructors"))
        instructor_id = int(instructor_id)
        user = db.execute("SELECT id, role FROM users WHERE id = ?", (instructor_id,)).fetchone()
        if not user or user["role"] != "instructor":
            flash("Instructor not found.", "error")
            return redirect(url_for("admin_instructors"))
        db.execute("DELETE FROM instructor_class_types WHERE instructor_user_id = ?", (instructor_id,))
        assigned = request.form.getlist("class_types")
        valid_types = {row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0"
        ).fetchall()}
        for ct in assigned:
            if ct in valid_types:
                db.execute(
                    "INSERT OR IGNORE INTO instructor_class_types (instructor_user_id, class_type_name) VALUES (?, ?)",
                    (instructor_id, ct),
                )
        db.commit()
        flash("Class type assignments updated.", "success")
        return redirect(url_for("admin_instructors"))

    instructors = db.execute(
        """
        SELECT id, full_name, email, bio, specialty, instructor_photo_path
        FROM users WHERE role = 'instructor' ORDER BY full_name COLLATE NOCASE
        """
    ).fetchall()
    class_types = [
        row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ]
    assignments = {}
    for row in db.execute("SELECT instructor_user_id, class_type_name FROM instructor_class_types").fetchall():
        assignments.setdefault(row["instructor_user_id"], [])
        assignments[row["instructor_user_id"]].append(row["class_type_name"])
    members = db.execute(
        "SELECT id, full_name, email FROM users WHERE role = 'user' ORDER BY full_name COLLATE NOCASE"
    ).fetchall()
    return render_template(
        "admin_instructors.html",
        active_admin_tab="instructors",
        instructors=instructors,
        class_types=class_types,
        assignments=assignments,
        members=members,
    )


@app.post("/admin/team/add")
@admin_required
def admin_add_instructor():
    full_name = (request.form.get("full_name") or "").strip()
    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    specialty = (request.form.get("specialty") or "").strip() or None
    bio = (request.form.get("bio") or "").strip() or None

    if not full_name or not email or not password:
        flash("Name, email, and password are required.", "error")
        return redirect(url_for("admin_team"))
    if len(password) < 6:
        flash("Password must be at least 6 characters.", "error")
        return redirect(url_for("admin_team"))

    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE lower(email) = lower(?)", (email,)).fetchone()
    if existing:
        flash("A user with this email already exists.", "error")
        return redirect(url_for("admin_team"))

    db.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, membership_status, created_at, specialty, bio)
        VALUES (?, ?, ?, 'instructor', 'not_active', ?, ?, ?)
        """,
        (
            full_name,
            email,
            generate_password_hash(password),
            datetime.utcnow().isoformat(),
            specialty,
            bio,
        ),
    )
    db.commit()
    flash("Instructor account created.", "success")
    return redirect(url_for("admin_team"))


@app.post("/admin/team/<int:instructor_id>/edit")
@admin_required
def admin_edit_instructor(instructor_id):
    db = get_db()
    next_raw = (request.form.get("next") or "").strip()
    back_url = next_raw if is_safe_local_path(next_raw) and next_raw.startswith("/admin/") else url_for("admin_team")
    user_row = db.execute(
        "SELECT id, role FROM users WHERE id = ?",
        (instructor_id,),
    ).fetchone()
    if not user_row or user_row["role"] != "instructor":
        flash("Instructor not found.", "error")
        return redirect(back_url)

    full_name = (request.form.get("full_name") or "").strip()
    specialty = (request.form.get("specialty") or "").strip() or None
    bio = (request.form.get("bio") or "").strip() or None
    if not full_name:
        flash("Name is required.", "error")
        return redirect(back_url)

    db.execute(
        "UPDATE users SET full_name = ?, specialty = ?, bio = ? WHERE id = ?",
        (full_name, specialty, bio, instructor_id),
    )
    db.commit()
    flash("Instructor updated.", "success")
    return redirect(back_url)


@app.post("/admin/team/<int:instructor_id>/delete")
@admin_required
def admin_delete_instructor(instructor_id):
    db = get_db()
    user_row = db.execute(
        "SELECT id, role FROM users WHERE id = ?",
        (instructor_id,),
    ).fetchone()
    if not user_row or user_row["role"] != "instructor":
        flash("Instructor not found.", "error")
        return redirect(url_for("admin_team"))
    db.execute("DELETE FROM user_memberships WHERE user_id = ?", (instructor_id,))
    db.execute("DELETE FROM users WHERE id = ?", (instructor_id,))
    db.commit()
    flash("Instructor removed.", "info")
    return redirect(url_for("admin_team"))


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

    # ── Revenue stats (from piggy bank entries) ──────────────────────────────
    revenue_rows = db.execute(
        """
        SELECT substr(c.start_time,1,7) AS month,
               re.entry_type,
               COALESCE(re.plan_label, re.entry_type) AS plan_label,
               COUNT(*) AS cnt,
               SUM(re.amount_ron) AS total_ron
        FROM revenue_entries re
        JOIN classes c ON c.id = re.class_id
        GROUP BY month, plan_label
        ORDER BY month DESC, total_ron DESC
        """
    ).fetchall()

    revenue_by_month_plan = {}
    for row in revenue_rows:
        m = row["month"]
        revenue_by_month_plan.setdefault(m, []).append(dict(row))
    revenue_months = list(revenue_by_month_plan.keys())

    return redirect(url_for("admin_settings", tab="reports"))


@app.get("/admin/people")
@admin_required
def admin_people():
    """People: member overview first, then the community pulse."""
    db = get_db()
    now_local = get_current_time()
    today = now_local.date()

    # --- Members -----------------------------------------------------------
    total_members = db.execute("SELECT COUNT(*) FROM users WHERE role = 'user'").fetchone()[0]
    active_rows = db.execute(
        """
        SELECT m.id, m.user_id, m.membership_name, m.price_option_id, m.classes_count,
               m.classes_used_offset, m.start_date, m.end_date, m.category,
               u.full_name, u.email
        FROM user_memberships m
        JOIN users u ON u.id = m.user_id
        WHERE m.status = 'active'
          AND u.role = 'user'
          AND (m.end_date IS NULL OR date(m.end_date) >= date(?))
        ORDER BY m.id
        """,
        (today.isoformat(),),
    ).fetchall()
    plan_by_user = {}
    for row in active_rows:
        plan_by_user.setdefault(row["user_id"], row["membership_name"])
    members_with_plan = len(plan_by_user)
    cutoff = (datetime.utcnow() - timedelta(days=30)).isoformat()
    new_30d = db.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'user' AND datetime(created_at) >= datetime(?)",
        (cutoff,),
    ).fetchone()[0]
    instructor_count = db.execute("SELECT COUNT(*) FROM users WHERE role = 'instructor'").fetchone()[0]

    newest = []
    for row in db.execute(
        """
        SELECT id, full_name, email, created_at
        FROM users WHERE role = 'user'
        ORDER BY datetime(created_at) DESC, id DESC
        LIMIT 3
        """
    ).fetchall():
        try:
            joined_dt = datetime.fromisoformat(row["created_at"])
            joined = f"Joined {joined_dt.day} {joined_dt.strftime('%b')}"
        except (TypeError, ValueError):
            joined = ""
        newest.append({
            "name": (row["full_name"] or row["email"] or "Member").strip(),
            "joined": joined,
            "plan": plan_by_user.get(row["id"], ""),
            "url": url_for("admin_users", q=row["email"]),
        })

    # --- Instructors ---------------------------------------------------------
    class_types_by_instructor = {}
    for row in db.execute("SELECT instructor_user_id, class_type_name FROM instructor_class_types").fetchall():
        class_types_by_instructor.setdefault(row["instructor_user_id"], []).append(row["class_type_name"])
    now_iso = now_local.strftime("%Y-%m-%dT%H:%M:%S")
    horizon_iso = (now_local + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%S")
    upcoming_by_name = {
        (row[0] or "").strip().lower(): row[1]
        for row in db.execute(
            """
            SELECT instructor, COUNT(*) FROM classes
            WHERE datetime(start_time) >= datetime(?) AND datetime(start_time) < datetime(?)
            GROUP BY lower(trim(instructor))
            """,
            (now_iso, horizon_iso),
        ).fetchall()
    }
    instructors = []
    for row in db.execute(
        "SELECT id, full_name, email, specialty FROM users WHERE role = 'instructor' ORDER BY full_name COLLATE NOCASE"
    ).fetchall():
        name = (row["full_name"] or row["email"] or "Instructor").strip()
        instructors.append({
            "name": name,
            "specialty": row["specialty"] or "",
            "types": class_types_by_instructor.get(row["id"], []),
            "upcoming": upcoming_by_name.get(name.lower(), 0),
        })

    # --- Community pulse -----------------------------------------------------
    pulse = _community_pulse(db, session.get("user_id") or session.get("admin_user_id"), "admin")
    feed = []
    for entry in pulse["celebration_entries"]:
        feed.append({**entry, "kind": "celebrations", "kind_label": "Celebration"})
    for entry in pulse["wins_entries"]:
        feed.append({**entry, "kind": "wins", "kind_label": "Win"})
    feed.sort(key=lambda item: item["created_at"], reverse=True)

    # Member and Polibrary highlights: the leader of each board, from real data.
    board = _stats_leaderboards(db)
    top_move_row = db.execute(
        """
        SELECT pm.name, pm.category, COUNT(*) AS count
        FROM user_move_status ums
        JOIN pole_moves pm ON pm.id = ums.pole_move_id
        WHERE ums.status = 'achieved'
        GROUP BY ums.pole_move_id
        ORDER BY count DESC, pm.name
        LIMIT 1
        """
    ).fetchone()

    def _highlight(group, label, rows, unit_one, unit_many, count_key="count"):
        row = rows[0] if rows else None
        if row is None:
            return {"group": group, "label": label, "name": "", "sub": "", "value": None}
        value = row[count_key]
        keys = row.keys()
        return {
            "group": group,
            "label": label,
            "name": (row["name"] or "").strip() or "Unknown",
            "sub": (row["category"] or "").capitalize() if "category" in keys else "",
            "value": value,
            "unit": unit_one if value == 1 else unit_many,
        }

    highlights = [
        _highlight("members", "Most present in class", board["top_attendees"], "class", "classes"),
        _highlight("members", "Top of the waiting list", board["waiting_list_warriors"], "time", "times"),
        _highlight("members", "First to book", board["early_birds"], "time in the first 3", "times in the first 3"),
        _highlight("members", "Longest streak", board["longest_streaks"], "class in a row", "classes in a row", "longest_streak"),
        _highlight("members", "Most moves achieved", board["top_achievers"], "move", "moves"),
        _highlight("members", "Most moves in progress", board["hard_workers"], "move", "moves"),
        _highlight("moves", "Most achieved move", [top_move_row] if top_move_row else [], "student", "students"),
        _highlight("moves", "Trending move, last 30 days", board["popular_moves_30d"], "time in class", "times in class"),
        _highlight("moves", "Most wanted move", board["most_wanted_moves"], "student", "students"),
    ]

    return render_template(
        "admin_people.html",
        total_members=total_members,
        members_with_plan=members_with_plan,
        members_without_plan=max(total_members - members_with_plan, 0),
        new_30d=new_30d,
        instructor_count=instructor_count,
        newest=newest,
        instructors=instructors,
        feed=feed,
        upcoming_events=pulse["upcoming_events"],
        highlights=highlights,
    )


@app.get("/admin/people/search")
@admin_required
def admin_people_search():
    """Quick member lookup for the People landing (name or email)."""
    query = (request.args.get("q") or "").strip()[:80]
    if len(query) < 2:
        return jsonify({"results": []})
    db = get_db()
    # Matched in Python so accents and capitals fold the same way as the directory filter
    # (SQLite LIKE only folds ASCII case).
    needle = query.casefold()
    rows = [
        row for row in db.execute(
            "SELECT id, full_name, email, role FROM users ORDER BY full_name COLLATE NOCASE, email"
        ).fetchall()
        if needle in (row["full_name"] or "").casefold() or needle in (row["email"] or "").casefold()
    ][:8]
    plans = {}
    if rows:
        placeholders = ",".join("?" for _ in rows)
        for row in db.execute(
            f"""
            SELECT user_id, membership_name FROM user_memberships
            WHERE status = 'active' AND (end_date IS NULL OR date(end_date) >= date('now'))
              AND user_id IN ({placeholders})
            ORDER BY id
            """,
            [r["id"] for r in rows],
        ).fetchall():
            plans.setdefault(row["user_id"], row["membership_name"])
    return jsonify({"results": [
        {
            "name": (row["full_name"] or row["email"] or "").strip(),
            "email": row["email"],
            "role": row["role"],
            "plan": plans.get(row["id"], ""),
            "url": url_for("admin_users", q=row["email"]),
            "membership_url": url_for("admin_users", q=row["email"], open="membership"),
            "attendance_url": url_for("admin_users", q=row["email"], open="attendance"),
        }
        for row in rows
    ]})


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
        SELECT id, name, availability_window, classes_count,
               COALESCE(plan_categories, '') AS plan_categories,
               COALESCE(plan_category, 'pole_sport') AS plan_category
        FROM price_options
        WHERE is_membership = 1
          AND lower(name) != 'firemsn pass'
        ORDER BY sort_order ASC, id ASC
        """
    ).fetchall()

    active_membership_rows = db.execute(
        """
        SELECT id, user_id, price_option_id, membership_name, availability_window,
               classes_count, classes_used_offset, start_date, end_date, category
        FROM user_memberships
        WHERE status = 'active'
        """
    ).fetchall()
    # Build plan_categories lookup separately to avoid JOIN issues
    _po_cats = {row["id"]: (row["plan_categories"] or "") for row in db.execute(
        "SELECT id, COALESCE(plan_categories, '') AS plan_categories FROM price_options"
    ).fetchall()}
    active_membership_rows = [
        dict(row, plan_categories=_po_cats.get(row["price_option_id"], ""))
        for row in active_membership_rows
    ]
    # active_memberships_by_user: user_id → list of active membership rows (supports multiple categories)
    active_memberships_by_user = {}
    for row in active_membership_rows:
        active_memberships_by_user.setdefault(row["user_id"], []).append(row)
    # active_membership_by_user: user_id → first active row (backward-compat for simple display)
    active_membership_by_user = {uid: rows[0] for uid, rows in active_memberships_by_user.items()}
    past_membership_rows = db.execute(
        """
        SELECT id, user_id, membership_name, availability_window, classes_count,
               start_date, end_date, status, COALESCE(category, 'pole_sport') AS category
        FROM user_memberships
        WHERE status IN ('past', 'inactive')
        ORDER BY COALESCE(end_date, '9999-12-31') DESC, id DESC
        """
    ).fetchall()
    past_memberships_by_user = {}
    for row in past_membership_rows:
        past_memberships_by_user.setdefault(row["user_id"], []).append(dict(row))
    total_members = len(users)
    total_active_memberships = len(active_membership_rows)

    # classes_left keyed by membership id for per-row accuracy in the edit form
    classes_left_by_membership = {}
    classes_left_label_by_user = {}
    for membership in active_membership_rows:
        user_row = next((u for u in users if u["id"] == membership["user_id"]), None)
        if not user_row:
            continue
        remaining_classes, total_classes = compute_membership_classes_left(db, user_row["email"], membership)
        classes_left_by_membership[membership["id"]] = remaining_classes
        # Build per-user label: "5/10" for one, "PS 5/10 · OT 3/8" for two
        label = f"{remaining_classes}/{total_classes}"
        # Abbreviate the bound lane name: "Pole sport"->PS, "Open training"->OT,
        # "Spinning Pole"->SP. Handle legacy snake_case values too.
        _cat = (membership["category"] or "pole_sport")
        _cat_norm = _cat.replace("_", " ").strip()
        cat_prefix = "".join(w[0].upper() for w in _cat_norm.split() if w) or "PS"
        existing = classes_left_label_by_user.get(membership["user_id"])
        if existing:
            classes_left_label_by_user[membership["user_id"]] = f"{existing} · {cat_prefix} {label}"
        else:
            classes_left_label_by_user[membership["user_id"]] = label if len(active_memberships_by_user.get(membership["user_id"], [])) == 1 else f"{cat_prefix} {label}"

    return render_template(
        "admin_users.html",
        users=users,
        basic_fields=field_config.get("basic", []),
        oracol_fields=field_config.get("oracol", []),
        custom_values_by_user=custom_values_by_user,
        pole_diary_by_user=pole_diary_by_user,
        membership_options=membership_options,
        active_membership_by_user=active_membership_by_user,
        active_memberships_by_user=active_memberships_by_user,
        past_memberships_by_user=past_memberships_by_user,
        classes_left_by_user=classes_left_label_by_user,
        classes_left_numeric_by_user=classes_left_label_by_user,
        classes_left_by_membership=classes_left_by_membership,
        total_members=total_members,
        total_active_memberships=total_active_memberships,
        basic_builtin_keys=get_builtin_user_experience_keys("basic"),
        oracol_builtin_keys=get_builtin_user_experience_keys("oracol"),
        active_admin_tab="members",
        all_class_types=db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall(),
        instructor_class_types_by_user={
            uid: list({r["class_type_name"] for r in db.execute(
                "SELECT class_type_name FROM instructor_class_types WHERE instructor_user_id = ?", (uid,)
            ).fetchall()})
            for uid in [u["id"] for u in users if u["role"] == "instructor"]
        },
    )


@app.post("/admin/users/<int:user_id>/membership/assign")
@admin_required
def admin_assign_user_membership(user_id):
    membership_option_raw = request.form.get("membership_option_id", "").strip()
    start_date_raw = request.form.get("start_date", "").strip()
    classes_left_raw = request.form.get("classes_left", "").strip()
    new_status = request.form.get("membership_status", "active").strip()
    if new_status not in ("active", "inactive"):
        new_status = "active"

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
        SELECT id, name, availability_window, classes_count,
               COALESCE(plan_category, 'pole_sport') AS plan_category,
               COALESCE(plan_categories, '') AS plan_categories
        FROM price_options
        WHERE id = ? AND is_membership = 1
        """,
        (membership_option_id,),
    ).fetchone()
    if not membership_option:
        flash("Membership option not found.", "error")
        return redirect(url_for("admin_users"))

    # ── Determine the lane (class type) this membership is bound to ──
    # Each membership instance is bound to exactly ONE class-type lane
    # (e.g. "Pole sport", "Open training", "Spinning Pole"). A user may hold
    # one active membership per lane. The plan's plan_categories lists which
    # lanes it is *eligible* for; the admin picks one of those at assign time.
    valid_class_types = [
        row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ]
    eligible_lanes = [
        c.strip() for c in (membership_option["plan_categories"] or "").split(",")
        if c.strip() and c.strip() in valid_class_types
    ]
    if not eligible_lanes:
        # Legacy plan with no plan_categories set — fall back to its singular
        # plan_category mapped to a class-type name.
        _legacy = (membership_option["plan_category"] or "pole_sport").strip().lower()
        _legacy_name = "Open training" if _legacy == "open_training" else "Pole sport"
        eligible_lanes = [_legacy_name] if _legacy_name in valid_class_types else (valid_class_types[:1] or [_legacy_name])

    chosen_lane = (request.form.get("membership_category") or "").strip()
    if not chosen_lane:
        # If the plan only covers one lane, bind to it automatically.
        if len(eligible_lanes) == 1:
            chosen_lane = eligible_lanes[0]
        else:
            flash("Please choose which class type this membership is for.", "error")
            return redirect(url_for("admin_users"))
    # Case-insensitive resolution against the plan's eligible lanes
    _match = next((l for l in eligible_lanes if l.lower() == chosen_lane.lower()), None)
    if not _match:
        flash("Selected class type is not covered by this membership.", "error")
        return redirect(url_for("admin_users"))
    plan_category = _match

    classes_left = membership_option["classes_count"]
    if classes_left_raw:
        if not classes_left_raw.isdigit():
            flash("Classes left must be a number.", "error")
            return redirect(url_for("admin_users"))
        classes_left = int(classes_left_raw)
        if classes_left < 0:
            flash("Classes left must be 0 or more.", "error")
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
        "SELECT id FROM user_memberships WHERE user_id = ? AND status = 'active' AND lower(category) = lower(?) LIMIT 1",
        (user_id, plan_category),
    ).fetchone()
    if existing_active and new_status == 'active':
        flash(f"Cannot add a new active {plan_category} membership — the user already has one active for this class type. Deactivate or delete it first.", "error")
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
            category,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            new_status,
            plan_category,
            datetime.utcnow().isoformat(),
        ),
    )
    sync_user_membership_status(db, user_id)

    # Backfill price_option_id on future enrollments of the matching class-type
    # lane that have no membership linked yet.
    db.execute(
        """
        UPDATE enrollments
        SET price_option_id = ?
        WHERE price_option_id IS NULL
          AND lower(participant_email) = lower(?)
          AND class_id IN (
              SELECT id FROM classes
              WHERE datetime(start_time) >= datetime('now')
                AND lower(class_type) = lower(?)
          )
        """,
        (membership_option["id"], user["email"], plan_category),
    )

    db.commit()

    flash(f"Membership assigned ({new_status}).", "success")
    return redirect(url_for("admin_users", _anchor=f"member-{user_id}"))


@app.post("/admin/users/<int:user_id>/membership/edit")
@admin_required
def admin_edit_user_membership(user_id):
    membership_option_raw = request.form.get("membership_option_id", "").strip()
    start_date_raw = request.form.get("start_date", "").strip()
    classes_left_raw = request.form.get("classes_left", "").strip()
    membership_id_raw = request.form.get("membership_id", "").strip()
    new_status = request.form.get("membership_status", "").strip()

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

    # Support editing a specific membership by id, fallback to active
    if membership_id_raw.isdigit():
        target_membership = db.execute(
            "SELECT id, status, category FROM user_memberships WHERE id = ? AND user_id = ?",
            (int(membership_id_raw), user_id),
        ).fetchone()
    else:
        target_membership = db.execute(
            "SELECT id, status, category FROM user_memberships WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()

    if not target_membership:
        flash("Membership not found.", "error")
        return redirect(url_for("admin_users"))

    # Validate status transition: if changing to active, ensure no other active exists
    if new_status not in ("active", "inactive", "past"):
        new_status = target_membership["status"]  # keep existing if not provided

    membership_option = db.execute(
        """
        SELECT id, name, availability_window, classes_count,
               COALESCE(plan_category, 'pole_sport') AS plan_category,
               COALESCE(plan_categories, '') AS plan_categories
        FROM price_options WHERE id = ? AND is_membership = 1
        """,
        (membership_option_id,),
    ).fetchone()
    if not membership_option:
        flash("Membership option not found.", "error")
        return redirect(url_for("admin_users"))

    # Resolve the lane (class type) this membership is bound to. Prefer an
    # explicit choice from the form; otherwise keep the membership's current
    # lane; otherwise fall back to the plan's first eligible lane.
    valid_class_types = [
        row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ]
    eligible_lanes = [
        c.strip() for c in (membership_option["plan_categories"] or "").split(",")
        if c.strip() and c.strip() in valid_class_types
    ]
    if not eligible_lanes:
        _legacy = (membership_option["plan_category"] or "pole_sport").strip().lower()
        _legacy_name = "Open training" if _legacy == "open_training" else "Pole sport"
        eligible_lanes = [_legacy_name] if _legacy_name in valid_class_types else (valid_class_types[:1] or [_legacy_name])

    chosen_lane = (request.form.get("membership_category") or "").strip() or (target_membership["category"] or "").strip()
    _match = next((l for l in eligible_lanes if l.lower() == (chosen_lane or "").lower()), None)
    if not _match:
        _match = eligible_lanes[0]
    plan_category = _match

    if new_status == "active" and (target_membership["status"] != "active" or (target_membership["category"] or "").lower() != plan_category.lower()):
        other_active = db.execute(
            "SELECT id FROM user_memberships WHERE user_id = ? AND status = 'active' AND id != ? AND lower(category) = lower(?) LIMIT 1",
            (user_id, target_membership["id"], plan_category),
        ).fetchone()
        if other_active:
            flash(f"Cannot activate this membership — the user already has an active {plan_category} membership.", "error")
            return redirect(url_for("admin_users"))

    classes_left = membership_option["classes_count"]
    if classes_left_raw:
        if not classes_left_raw.isdigit():
            flash("Classes left must be a number.", "error")
            return redirect(url_for("admin_users"))
        classes_left = int(classes_left_raw)
        if classes_left < 0:
            flash("Classes left must be 0 or more.", "error")
            return redirect(url_for("admin_users"))

    end_date_raw = request.form.get("end_date", "").strip()
    if end_date_raw:
        try:
            datetime.fromisoformat(end_date_raw)
        except ValueError:
            flash("End date must be a valid date.", "error")
            return redirect(url_for("admin_users"))
    else:
        end_date_value = compute_membership_end_date(start_date, membership_option["availability_window"])
        if not end_date_value:
            flash("Could not calculate membership end date from availability.", "error")
            return redirect(url_for("admin_users"))
        end_date_raw = end_date_value.date().isoformat()

    user_email_row = db.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
    user_email = user_email_row["email"] if user_email_row else ""

    real_total = membership_option["classes_count"]

    # Build a temporary membership row with the new dates to compute date-filtered enrolled count
    # the same way compute_membership_classes_left does, so the offset is exact.
    temp_membership = {
        "id": target_membership["id"],
        "price_option_id": membership_option_id,
        "classes_count": real_total,
        "classes_used_offset": 0,  # neutral offset so we just get raw used count
        "start_date": start_date_raw,
        "end_date": end_date_raw,
        "category": plan_category,
    }
    _, _ = compute_membership_classes_left(db, user_email, temp_membership)
    # Recompute: used = total - remaining (with offset=0) → used = total - raw_remaining
    raw_remaining_no_offset, _ = compute_membership_classes_left(db, user_email, temp_membership)
    # used_excluding_offset = total - raw_remaining_no_offset
    used_excluding_offset = real_total - raw_remaining_no_offset
    # To achieve desired classes_left: offset = total - classes_left - used_excluding_offset
    classes_used_offset = max(0, real_total - classes_left - used_excluding_offset)

    db.execute(
        """UPDATE user_memberships
           SET price_option_id = ?, membership_name = ?, availability_window = ?,
               classes_count = ?, classes_used_offset = ?, start_date = ?, end_date = ?, status = ?,
               category = ?
           WHERE id = ?""",
        (membership_option["id"], membership_option["name"], membership_option["availability_window"],
         real_total, classes_used_offset, start_date_raw, end_date_raw, new_status, plan_category,
         target_membership["id"]),
    )
    sync_user_membership_status(db, user_id)
    db.commit()

    flash("Membership updated.", "success")
    return redirect(url_for("admin_users"))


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

    membership_id_raw = request.form.get("membership_id", "").strip()
    user_email = db.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()

    if membership_id_raw.isdigit():
        deleted_rows = db.execute(
            "DELETE FROM user_memberships WHERE id = ? AND user_id = ?",
            (int(membership_id_raw), user_id),
        ).rowcount
    else:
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


@app.post("/admin/users/<int:user_id>/set-role")
@admin_required
def admin_set_user_role(user_id):
    db = get_db()
    next_raw = (request.form.get("next") or "").strip()
    back_url = next_raw if is_safe_local_path(next_raw) and next_raw.startswith("/admin/") else url_for("admin_users")
    user = db.execute("SELECT id, role, full_name FROM users WHERE id = ?", (user_id,)).fetchone()
    if not user:
        flash("User not found.", "error")
        return redirect(back_url)
    if user["role"] == "admin":
        flash("Cannot change the role of an admin.", "error")
        return redirect(back_url)
    new_role = request.form.get("role", "").strip()
    if new_role not in ("user", "instructor"):
        flash("Invalid role.", "error")
        return redirect(back_url)
    db.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, user_id))
    # Save class type assignments for instructors
    db.execute("DELETE FROM instructor_class_types WHERE instructor_user_id = ?", (user_id,))
    if new_role == "instructor":
        assigned_types = request.form.getlist("class_types")
        valid_types = {row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0"
        ).fetchall()}
        for ct in assigned_types:
            if ct in valid_types:
                db.execute(
                    "INSERT OR IGNORE INTO instructor_class_types (instructor_user_id, class_type_name) VALUES (?, ?)",
                    (user_id, ct),
                )
    db.commit()
    label = "instructor" if new_role == "instructor" else "member"
    flash(f"{user['full_name']} is now a {label}.", "success")
    return redirect(back_url)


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
@admin_or_instructor_required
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
@admin_or_instructor_required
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
            return redirect_to_admin_move("transitions", move_id)
        if move_1_id == move_2_id:
            flash("A transition must consist of two different moves.", "error")
            return redirect_to_admin_move("transitions", move_id)
        placeholders = ",".join("?" for _ in TRANSITION_SOURCE_CATEGORIES)
        valid_moves = db.execute(
            f"SELECT id, name FROM pole_moves WHERE id IN (?, ?) AND category IN ({placeholders})",
            [move_1_id, move_2_id, *TRANSITION_SOURCE_CATEGORIES],
        ).fetchall()
        if len(valid_moves) != 2:
            flash("Both moves must be selected from beginner/intermediate/advanced.", "error")
            return redirect_to_admin_move("transitions", move_id)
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
        return redirect_to_admin_move("transitions", move_id)

    name = request.form.get("name", "").strip()
    if not name:
        flash("Move name is required.", "error")
        return redirect_to_admin_move(category, move_id)
    description = (request.form.get("description") or "").strip() or None
    try:
        image_scale = int(request.form.get("image_scale", 100))
        image_scale = max(50, min(200, image_scale))
    except (ValueError, TypeError):
        image_scale = 100

    if move["category"] == "combos":
        combo_level = (request.form.get("combo_level", "") or "").strip().lower()
        if combo_level not in COMBO_LEVEL_OPTIONS:
            flash("Please choose a valid combo level.", "error")
            return redirect_to_admin_move("combos", move_id)

        try:
            unique_move_ids = parse_combo_move_ids_ordered(request.form)
        except ValueError:
            flash("Invalid combo moves selection.", "error")
            return redirect_to_admin_move("combos", move_id)

        if not unique_move_ids:
            flash("Please choose at least one move for the combo.", "error")
            return redirect_to_admin_move("combos", move_id)
        if len(unique_move_ids) > 20:
            flash("A combo can include at most 20 moves.", "error")
            return redirect_to_admin_move("combos", move_id)

        placeholders = ",".join("?" for _ in unique_move_ids)
        valid_rows = db.execute(
            f"SELECT id FROM pole_moves WHERE id IN ({placeholders}) AND category IN ({','.join('?' for _ in COMBO_SOURCE_CATEGORIES)})",
            [*unique_move_ids, *COMBO_SOURCE_CATEGORIES],
        ).fetchall()
        if {row["id"] for row in valid_rows} != set(unique_move_ids):
            flash("Combo moves must be selected from beginner/intermediate/advanced/dynamic tricks.", "error")
            return redirect_to_admin_move("combos", move_id)

        db.execute("UPDATE pole_moves SET name = ?, combo_level = ? WHERE id = ?", (name, combo_level, move_id))
        db.execute("DELETE FROM combo_move_items WHERE combo_id = ?", (move_id,))
        db.executemany(
            "INSERT INTO combo_move_items (combo_id, move_id, sort_order) VALUES (?, ?, ?)",
            [(move_id, source_move_id, index) for index, source_move_id in enumerate(unique_move_ids)],
        )
        db.commit()
        flash("Combo updated.", "success")
        return redirect_to_admin_move("combos", move_id)

    db.execute("UPDATE pole_moves SET name = ?, description = ? WHERE id = ?", (name, description, move_id))
    db.commit()
    flash("Pole move updated.", "success")
    return redirect_to_admin_move(category, move_id)


@app.post("/admin/pole-dictionary/<int:move_id>/delete")
@admin_or_instructor_required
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
    db.execute("DELETE FROM user_move_status WHERE pole_move_id = ?", (move_id,))
    db.execute("DELETE FROM user_move_likes WHERE pole_move_id = ?", (move_id,))
    db.execute("DELETE FROM move_photos WHERE pole_move_id = ?", (move_id,))
    db.execute("DELETE FROM pole_moves WHERE id = ?", (move_id,))
    db.commit()
    flash("Pole move deleted.", "info")
    return redirect(url_for("admin_pole_dictionary", category=category))


@app.post("/admin/pole-dictionary/<int:move_id>/photo")
@admin_or_instructor_required
def admin_upload_pole_move_photo(move_id):
    db = get_db()
    move = db.execute("SELECT id, category FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        flash("Move not found.", "error")
        return redirect(url_for("admin_pole_dictionary"))

    image_file = request.files.get("photo")
    try:
        relative_path = save_uploaded_move_image(image_file, move_id, proposal=False)
    except ValueError as exc:
        if str(exc) == "missing_file":
            flash("Choose an image before saving.", "error")
        else:
            flash("Please upload a JPG, PNG, GIF, or WEBP image.", "error")
        return redirect_to_admin_move(get_move_redirect_category(move), move_id)

    db.execute(
        "UPDATE pole_moves SET official_image_path = ? WHERE id = ?",
        (relative_path, move_id),
    )
    db.commit()
    flash("Move photo updated.", "success")
    return redirect_to_admin_move(get_move_redirect_category(move), move_id)


@app.post("/admin/pole-dictionary/<int:move_id>/image-position")
@admin_or_instructor_required
def admin_set_move_image_position(move_id):
    db = get_db()
    move = db.execute("SELECT id, category FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        flash("Move not found.", "error")
        return redirect(url_for("admin_pole_dictionary"))
    valid_positions = {
        "left top", "center top", "right top",
        "left center", "center center", "right center",
        "left bottom", "center bottom", "right bottom",
    }
    position = (request.form.get("image_position") or "center center").strip()
    if position not in valid_positions:
        position = "center center"
    db.execute("UPDATE pole_moves SET image_position = ? WHERE id = ?", (position, move_id))
    db.commit()
    flash("Photo focus updated.", "success")
    return redirect_to_admin_move(get_move_redirect_category(move), move_id)


def _get_shared_move_photo(db, photo_id):
    return db.execute(
        """
        SELECT p.id, p.pole_move_id, p.image_path, m.category AS move_category
        FROM move_photos p
        JOIN pole_moves m ON m.id = p.pole_move_id
        WHERE p.id = ? AND p.shared_with_others = 1
        """,
        (photo_id,),
    ).fetchone()


@app.post("/admin/pole-dictionary/photos/<int:photo_id>/official")
@admin_or_instructor_required
def admin_make_move_photo_official(photo_id):
    db = get_db()
    photo = _get_shared_move_photo(db, photo_id)
    if not photo:
        flash("Shared photo not found.", "error")
        return redirect(url_for("admin_pole_dictionary"))

    redirect_url = redirect_to_admin_move(get_move_redirect_category({"category": photo["move_category"]}), photo["pole_move_id"])
    source_path = os.path.join(UPLOAD_ROOT, photo["image_path"])
    if not os.path.isfile(source_path):
        flash("The photo file is missing.", "error")
        return redirect_url

    # The official photo gets its own copy, so it survives if the member later deletes theirs.
    filename = build_pole_move_image_filename(photo["pole_move_id"], source_path, "move")
    shutil.copyfile(source_path, os.path.join(MOVE_UPLOAD_DIR, filename))
    db.execute(
        "UPDATE pole_moves SET official_image_path = ? WHERE id = ?",
        (f"moves/{filename}", photo["pole_move_id"]),
    )
    db.commit()
    flash("Photo is now the official photo of this move.", "success")
    return redirect_url


@app.post("/admin/pole-dictionary/photos/<int:photo_id>/unshare")
@admin_or_instructor_required
def admin_unshare_move_photo(photo_id):
    db = get_db()
    photo = _get_shared_move_photo(db, photo_id)
    if not photo:
        flash("Shared photo not found.", "error")
        return redirect(url_for("admin_pole_dictionary"))

    db.execute("UPDATE move_photos SET shared_with_others = 0 WHERE id = ?", (photo_id,))
    db.commit()
    flash("Photo is no longer shared. Only its owner can see it.", "info")
    return redirect_to_admin_move(get_move_redirect_category({"category": photo["move_category"]}), photo["pole_move_id"])


@app.post("/admin/pole-dictionary/photos/<int:photo_id>/remove")
@admin_or_instructor_required
def admin_remove_move_photo(photo_id):
    db = get_db()
    photo = _get_shared_move_photo(db, photo_id)
    if not photo:
        flash("Shared photo not found.", "error")
        return redirect(url_for("admin_pole_dictionary"))

    _delete_move_photo_file(photo["image_path"])
    db.execute("DELETE FROM move_photos WHERE id = ?", (photo_id,))
    db.commit()
    flash("Photo removed.", "info")
    return redirect_to_admin_move(get_move_redirect_category({"category": photo["move_category"]}), photo["pole_move_id"])


@app.post("/user/moves/<int:move_id>/like")
@user_required
def toggle_user_move_like(move_id):
    db = get_db()
    move = db.execute("SELECT id FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        return jsonify({"ok": False, "message": "Move not found."}), 404

    existing = db.execute(
        "SELECT 1 FROM user_move_likes WHERE user_id = ? AND pole_move_id = ?",
        (session.get("user_id"), move_id),
    ).fetchone()
    if existing:
        db.execute(
            "DELETE FROM user_move_likes WHERE user_id = ? AND pole_move_id = ?",
            (session.get("user_id"), move_id),
        )
        liked = False
    else:
        db.execute(
            "INSERT INTO user_move_likes (user_id, pole_move_id, created_at) VALUES (?, ?, ?)",
            (session.get("user_id"), move_id, datetime.utcnow().isoformat()),
        )
        liked = True
    db.commit()

    like_count = db.execute(
        "SELECT COUNT(*) FROM user_move_likes WHERE pole_move_id = ?",
        (move_id,),
    ).fetchone()[0]
    return jsonify({"ok": True, "liked": liked, "like_count": like_count})


def _delete_move_photo_file(image_path):
    if not image_path:
        return
    full_path = os.path.join(UPLOAD_ROOT, image_path)
    if os.path.isfile(full_path):
        try:
            os.remove(full_path)
        except OSError:
            pass


@app.post("/user/moves/<int:move_id>/photos")
@user_required
def add_user_move_photo(move_id):
    db = get_db()
    next_raw = (request.form.get("next") or "").strip()
    back_to = next_raw if is_safe_local_path(next_raw) else url_for("user_account", tab="dictionary")
    move = db.execute("SELECT id, name FROM pole_moves WHERE id = ?", (move_id,)).fetchone()
    if not move:
        flash("Move not found.", "error")
        return redirect(back_to)

    note = (request.form.get("note") or "").strip() or None
    image_file = request.files.get("photo")
    try:
        relative_path = save_uploaded_move_image(image_file, move_id, proposal=True)
    except ValueError as exc:
        if str(exc) == "missing_file":
            flash("Choose an image to add.", "error")
        else:
            flash("Please upload a JPG, PNG, GIF, or WEBP image.", "error")
        return redirect(back_to)

    proposer_name = (session.get("user_name") or session.get("user_email") or "User").strip()
    proposer_email = (session.get("user_email") or "").strip().lower() or None
    share_with_others = 1 if request.form.get("share_with_others") in ("1", "on", "true") else 0
    db.execute(
        """
        INSERT INTO move_photos (
            pole_move_id, user_id, proposer_name, proposer_email, image_path, note, shared_with_others, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            move_id,
            session.get("user_id"),
            proposer_name,
            proposer_email,
            relative_path,
            note,
            share_with_others,
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    if share_with_others:
        flash(f"Photo added for {move['name']} and shared with everyone.", "success")
    else:
        flash(f"Photo added for {move['name']}. Only you can see it.", "success")
    return redirect(back_to)


@app.post("/user/moves/photos/<int:photo_id>/share-toggle")
@user_required
def toggle_move_photo_share(photo_id):
    db = get_db()
    photo = db.execute(
        "SELECT id, shared_with_others FROM move_photos WHERE id=? AND user_id=?",
        (photo_id, session.get("user_id")),
    ).fetchone()
    if not photo:
        return jsonify({"ok": False}), 404
    new_val = 0 if photo["shared_with_others"] else 1
    db.execute("UPDATE move_photos SET shared_with_others=? WHERE id=?", (new_val, photo_id))
    db.commit()
    return jsonify({"ok": True, "shared": bool(new_val)})


@app.post("/user/moves/photos/<int:photo_id>/delete")
@user_required
def delete_move_photo(photo_id):
    db = get_db()
    photo = db.execute(
        "SELECT id, image_path FROM move_photos WHERE id=? AND user_id=?",
        (photo_id, session.get("user_id")),
    ).fetchone()
    if not photo:
        return jsonify({"ok": False}), 404
    _delete_move_photo_file(photo["image_path"])
    db.execute("DELETE FROM move_photos WHERE id=?", (photo_id,))
    db.commit()
    return jsonify({"ok": True})


# ─── ADMIN CLASS OVERVIEW (new Classes & Events page) ────────────────────────

@app.get("/about")
def about_us():
    db = get_db()
    studio = db.execute("SELECT * FROM studio WHERE id = 1").fetchone()
    instructors = db.execute(
        "SELECT id, full_name, preferred_name, email, role FROM users WHERE role = 'instructor' ORDER BY id ASC"
    ).fetchall()
    return render_template("about_us.html", studio=studio, instructors=instructors)


@app.post("/about/update")
@admin_required
def about_us_update():
    db = get_db()
    tagline = request.form.get("tagline", "").strip()
    description = request.form.get("description", "").strip()
    owners = request.form.get("owners", "").strip()
    team_bio = request.form.get("team_bio", "").strip()
    db.execute(
        "UPDATE studio SET tagline=?, description=?, owners=?, team_bio=? WHERE id=1",
        (tagline, description, owners, team_bio),
    )
    db.commit()
    flash("About Us updated.", "success")
    return redirect(url_for("about_us"))


TRICK_OF_WEEK_CATEGORIES = ("beginner", "intermediate", "advanced", "dynamic_tricks")


def pick_trick_of_the_week(moves_by_category, pole_categories, move_status_map):
    """Rotate through the library one move per week. Prefers moves that have a photo.

    Not curated by anyone: the pick only depends on the calendar week and the library.
    """
    labels = {c["key"]: c["label"] for c in pole_categories}
    pool = [
        (key, move)
        for key in TRICK_OF_WEEK_CATEGORIES
        for move in moves_by_category.get(key, [])
    ]
    if not pool:
        return None
    pool.sort(key=lambda item: item[1]["id"])
    with_photo = [item for item in pool if item[1]["shared_photos"] or item[1]["official_image_url"]]
    pool = with_photo or pool
    week_index = (get_current_time().date().toordinal() - 1) // 7
    key, move = pool[week_index % len(pool)]
    photo = move["official_image_url"] or (move["shared_photos"][0]["url"] if move["shared_photos"] else None)
    return {
        "id": move["id"],
        "name": move["name"],
        "category_label": labels.get(key, key),
        "image_url": photo,
        "image_position": move.get("image_position") or "center",
        "status": move_status_map.get(move["id"]),
        "category_key": key,
    }


def get_bingo_summary(db, user_id):
    """Progress on the member's own bingo card, or None when no bingo items exist."""
    if not db.execute("SELECT 1 FROM bingo_items LIMIT 1").fetchone():
        return None
    total = db.execute("SELECT COUNT(*) FROM user_bingo_cards WHERE user_id = ?", (user_id,)).fetchone()[0]
    checked = db.execute(
        """SELECT COUNT(*) FROM user_bingo_checked ubch
           JOIN user_bingo_cards ubc ON ubc.user_id = ubch.user_id AND ubc.bingo_item_id = ubch.bingo_item_id
           WHERE ubch.user_id = ?""",
        (user_id,),
    ).fetchone()[0]
    return {"total": total, "checked": checked}


@app.get("/polibrary")
def polibrary():
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next=request.path))
    db = get_db()
    viewer_user_id = session.get("user_id")
    moves_by_category = get_pole_moves_by_category(viewer_user_id=viewer_user_id)
    move_status_map = {}
    status_lists = {"wishlist": [], "in_progress": [], "achieved": []}
    if viewer_user_id:
        status_rows = db.execute(
            "SELECT pole_move_id, status FROM user_move_status WHERE user_id = ?",
            (viewer_user_id,),
        ).fetchall()
        move_status_map = {row["pole_move_id"]: row["status"] for row in status_rows}
        for cat_moves in moves_by_category.values():
            for move in cat_moves:
                s = move_status_map.get(move["id"])
                if s in status_lists:
                    status_lists[s].append(move)
    pole_categories = get_pole_categories()
    category_cards = []
    for category in pole_categories:
        category_moves = moves_by_category.get(category["key"], [])
        category_cards.append({
            "key": category["key"],
            "label": category["label"],
            "total": len(category_moves),
            "achieved": sum(1 for m in category_moves if move_status_map.get(m["id"]) == "achieved"),
        })
    trick_of_week = pick_trick_of_the_week(moves_by_category, pole_categories, move_status_map)
    bingo_summary = get_bingo_summary(db, viewer_user_id) if viewer_user_id else None
    diary_stats = []
    for category_key, category_label in POLE_MOVE_CATEGORIES:
        if category_key not in {"beginner", "intermediate", "advanced", "dynamic_tricks"}:
            continue
        category_moves = moves_by_category.get(category_key, [])
        total_moves = len(category_moves)
        achieved_moves = sum(1 for move in category_moves if move_status_map.get(move["id"]) == "achieved")
        percentage = round((achieved_moves * 100 / total_moves), 1) if total_moves > 0 else 0
        diary_stats.append({"key": category_key, "label": category_label, "achieved": achieved_moves, "total": total_moves, "percentage": percentage})
    # Build photo map for template JS
    shared_photos_map = {}
    for _cat_moves in moves_by_category.values():
        for _m in _cat_moves:
            if _m["shared_photos"]:
                shared_photos_map[_m["id"]] = _m["shared_photos"]

    return render_template(
        "polibrary_user.html",
        pole_moves_by_category=moves_by_category,
        move_status_map=move_status_map,
        status_lists=status_lists,
        pole_categories=pole_categories,
        category_cards=category_cards,
        trick_of_week=trick_of_week,
        bingo_summary=bingo_summary,
        diary_stats=diary_stats,
        active_user_tab="dictionary",
        shared_photos_map=shared_photos_map,
    )


@app.get("/admin/class-overview")
def admin_class_overview():
    if not session.get("user_id") and session.get("role") != "admin":
        return redirect(url_for("login", next=request.path))
    db = get_db()
    class_types = db.execute(
        "SELECT * FROM class_types ORDER BY sort_order ASC, id ASC"
    ).fetchall()
    upcoming = db.execute(
        """
        SELECT c.*, SUM(CASE WHEN e.status='enrolled' THEN 1 ELSE 0 END) AS enrolled_count
        FROM classes c
        LEFT JOIN enrollments e ON e.class_id = c.id
        WHERE datetime(c.start_time) >= datetime('now')
          AND c.is_event = 1
        GROUP BY c.id
        ORDER BY c.start_time ASC
        LIMIT 20
        """
    ).fetchall()
    upcoming_list = []
    for row in upcoming:
        item = dict(row)
        start = parse_class_time(item["start_time"])
        item["date_label"] = start.strftime("%a, %b %d").lstrip("0").replace(" 0", " ").upper()
        item["time_label"] = start.strftime("%H:%M")
        upcoming_list.append(item)

    past_rows = db.execute(
        """
        SELECT c.*, SUM(CASE WHEN e.status='enrolled' THEN 1 ELSE 0 END) AS enrolled_count
        FROM classes c
        LEFT JOIN enrollments e ON e.class_id = c.id
        WHERE datetime(c.start_time) < datetime('now')
          AND c.is_event = 1
        GROUP BY c.id
        ORDER BY c.start_time DESC
        LIMIT 20
        """
    ).fetchall()
    past_list = []
    for row in past_rows:
        item = dict(row)
        start = parse_class_time(item["start_time"])
        item["date_label"] = start.strftime("%a, %b %d").lstrip("0").replace(" 0", " ").upper()
        item["time_label"] = start.strftime("%H:%M")
        past_list.append(item)

    # Which upcoming events has the current viewer (user/instructor) already joined?
    enrolled_event_ids = set()
    viewer_email = (session.get("user_email") or "").strip().lower()
    if viewer_email and upcoming_list:
        ev_ids = [item["id"] for item in upcoming_list]
        placeholders = ",".join("?" for _ in ev_ids)
        rows = db.execute(
            f"SELECT class_id FROM enrollments WHERE participant_email = ? COLLATE NOCASE AND class_id IN ({placeholders})",
            [viewer_email, *ev_ids],
        ).fetchall()
        enrolled_event_ids = {row["class_id"] for row in rows}

    if session.get("role") == "admin":
        overview_template = (
            "admin_class_overview.html"
            if request.endpoint == "admin_class_overview"
            else "admin_class_overview_legacy.html"
        )
    else:
        overview_template = "classes_events.html"
    return render_template(
        overview_template,
        class_types=class_types,
        upcoming=upcoming_list,
        past_events=past_list,
        enrolled_event_ids=enrolled_event_ids,
        class_totals_by_id={row["class_id"]: row["class_total"] or 0 for row in db.execute(
            "SELECT class_id, COALESCE(SUM(CASE WHEN paid_today=1 THEN COALESCE(price_ron,0) ELSE 0 END),0) AS class_total FROM enrollments GROUP BY class_id"
        ).fetchall()},
        level_options=["All levels", "Beginner", "High Beginner", "Intermediate", "Intermediate+", "Advanced", "Specialty"],
        active_admin_tab="classes",
    )


@app.post("/admin/class-types/add")
@admin_required
def admin_add_class_type():
    db = get_db()
    name = request.form.get("name", "").strip()
    if not name:
        flash("Class type name is required.", "error")
        return redirect(url_for("admin_class_catalog", tab="types"))
    description = request.form.get("description", "").strip() or None
    level = request.form.get("level", "All levels").strip()
    note = request.form.get("note", "").strip() or None
    slots = request.form.get("slots", "").strip() or None
    instructors = request.form.get("instructors", "").strip() or None
    is_popular = 1 if request.form.get("is_popular") == "on" else 0
    try:
        duration = int(request.form.get("duration_minutes", 60))
        capacity = int(request.form.get("capacity", 10))
    except ValueError:
        flash("Duration and capacity must be numbers.", "error")
        return redirect(url_for("admin_class_catalog", tab="types"))
    next_sort = db.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM class_types").fetchone()[0]
    db.execute(
        "INSERT INTO class_types (name, description, level, duration_minutes, capacity, note, slots, instructors, is_popular, is_event, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (name, description, level, duration, capacity, note, slots, instructors, is_popular, 0, next_sort),
    )
    db.commit()
    flash("Class type added.", "success")
    return redirect(url_for("admin_class_catalog", tab="types"))


@app.post("/admin/class-types/<int:ct_id>/update")
@admin_required
def admin_update_class_type(ct_id):
    db = get_db()
    row = db.execute("SELECT id FROM class_types WHERE id=?", (ct_id,)).fetchone()
    if not row:
        flash("Class type not found.", "error")
        return redirect(url_for("admin_class_catalog", tab="types"))
    name = request.form.get("name", "").strip()
    if not name:
        flash("Name is required.", "error")
        return redirect(url_for("admin_class_catalog", tab="types"))
    description = request.form.get("description", "").strip() or None
    level = request.form.get("level", "All levels").strip()
    note = request.form.get("note", "").strip() or None
    slots = request.form.get("slots", "").strip() or None
    instructors = request.form.get("instructors", "").strip() or None
    is_popular = 1 if request.form.get("is_popular") == "on" else 0
    try:
        duration = int(request.form.get("duration_minutes", 60))
        capacity = int(request.form.get("capacity", 10))
    except ValueError:
        flash("Duration and capacity must be numbers.", "error")
        return redirect(url_for("admin_class_catalog", tab="types"))
    db.execute(
        "UPDATE class_types SET name=?,description=?,level=?,duration_minutes=?,capacity=?,note=?,slots=?,instructors=?,is_popular=? WHERE id=?",
        (name, description, level, duration, capacity, note, slots, instructors, is_popular, ct_id),
    )
    db.commit()
    flash("Class type updated.", "success")
    return redirect(url_for("admin_class_catalog", tab="types"))


@app.post("/admin/class-types/<int:ct_id>/delete")
@admin_required
def admin_delete_class_type(ct_id):
    db = get_db()
    db.execute("DELETE FROM class_types WHERE id=?", (ct_id,))
    db.commit()
    flash("Class type deleted.", "success")
    return redirect(url_for("admin_class_catalog", tab="types"))


@app.get("/admin/classes")
@admin_or_instructor_required
def admin_classes():
    db = get_db()
    instructor_types = None
    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
        # Always enforce filtering for instructors — if no types assigned or DB says admin, show nothing
        if instructor_types is None:
            instructor_types = set()
    classes = get_schedule_rows(include_private=True)
    if instructor_types is not None:
        instructor_types_lower = {t.strip().lower() for t in instructor_types}
        # Also exclude classes with no class_type set
        classes = [c for c in classes if (c.get("class_type") or "").strip().lower() in instructor_types_lower]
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

    # Revenue entries from piggy bank for past classes
    past_class_ids = [c["id"] for c in past_classes]
    piggy_entries_by_class = {}
    piggy_totals_by_class = {}
    enrollments_by_past_class = {}
    membership_candidates_by_class_id = {}
    membership_plan_options_by_class_id = {}
    if past_class_ids:
        ph = ",".join("?" for _ in past_class_ids)
        for entry in db.execute(
            f"SELECT * FROM revenue_entries WHERE class_id IN ({ph}) ORDER BY created_at ASC",
            past_class_ids,
        ).fetchall():
            piggy_entries_by_class.setdefault(entry["class_id"], []).append(dict(entry))
            piggy_totals_by_class[entry["class_id"]] = piggy_totals_by_class.get(entry["class_id"], 0) + (entry["amount_ron"] or 0)
        for enr in db.execute(
            f"SELECT * FROM enrollments WHERE class_id IN ({ph}) ORDER BY status, participant_name",
            past_class_ids,
        ).fetchall():
            enrollments_by_past_class.setdefault(enr["class_id"], []).append(dict(enr))

    price_options = [dict(p) for p in get_price_options()]
    allowed_price_option_ids_by_class_id = {}
    if past_classes:
        participant_emails = {
            (enr.get("participant_email") or "").strip().lower()
            for class_id in past_class_ids
            for enr in enrollments_by_past_class.get(class_id, [])
            if (enr.get("participant_email") or "").strip()
        }
        users_by_email = {}
        if participant_emails:
            ph_users = ",".join("?" for _ in participant_emails)
            user_rows = db.execute(
                f"""
                SELECT id, full_name, lower(email) AS email
                FROM users
                WHERE lower(email) IN ({ph_users})
                """,
                list(participant_emails),
            ).fetchall()
            users_by_email = {row["email"]: dict(row) for row in user_rows}

        active_lane_rows = db.execute(
            """
            SELECT user_id, lower(category) AS lane
            FROM user_memberships
            WHERE status = 'active'
            """
        ).fetchall()
        active_lane_pairs = {(row["user_id"], row["lane"]) for row in active_lane_rows}

        for class_item in past_classes:
            class_id = class_item["id"]
            class_type = (class_item.get("class_type") or "").strip()
            class_type_lower = class_type.lower()

            membership_plan_options_by_class_id[class_id] = [
                option
                for option in price_options
                if option.get("is_membership") and _price_option_matches_class_type(option, class_type)
            ]

            seen_emails = set()
            class_candidates = []
            for enrollment in enrollments_by_past_class.get(class_id, []):
                if (enrollment.get("status") or "") != "enrolled":
                    continue
                participant_email = (enrollment.get("participant_email") or "").strip().lower()
                if not participant_email or participant_email in seen_emails:
                    continue
                seen_emails.add(participant_email)
                user_row = users_by_email.get(participant_email)
                if not user_row:
                    continue
                if (user_row["id"], class_type_lower) in active_lane_pairs:
                    continue
                class_candidates.append(
                    {
                        "user_id": user_row["id"],
                        "full_name": user_row.get("full_name") or enrollment.get("participant_name") or participant_email,
                        "participant_email": participant_email,
                    }
                )
            membership_candidates_by_class_id[class_id] = class_candidates

    if instructor_types is not None:
        for class_item in classes:
            class_id = class_item["id"]
            class_type = class_item.get("class_type") or ""
            allowed_ids = set()
            for option in price_options:
                if not option.get("is_membership") or _price_option_matches_class_type(option, class_type):
                    allowed_ids.add(option["id"])
            allowed_price_option_ids_by_class_id[class_id] = allowed_ids

    return render_template(
        "admin_classes_legacy.html" if session.get("role") == "instructor" else "admin_classes.html",
        upcoming_classes=upcoming_classes,
        past_classes=past_classes,
        past_class_months=past_class_months,
        selected_past_month=selected_past_month,
        selected_past_month_label=selected_past_month_label,
        class_totals_by_id={row["class_id"]: row["class_total"] or 0 for row in get_db().execute(
            "SELECT class_id, COALESCE(SUM(CASE WHEN paid_today=1 THEN COALESCE(price_ron,0) ELSE 0 END),0) AS class_total FROM enrollments GROUP BY class_id"
        ).fetchall()},
        piggy_entries_by_class=piggy_entries_by_class,
        piggy_totals_by_class=piggy_totals_by_class,
        enrollments_by_past_class=enrollments_by_past_class,
        membership_candidates_by_class_id=membership_candidates_by_class_id,
        membership_plan_options_by_class_id=membership_plan_options_by_class_id,
        price_options=price_options,
        allowed_price_option_ids_by_class_id=allowed_price_option_ids_by_class_id,
        active_admin_tab="classes",
    )


@app.post("/admin/classes/<int:class_id>/memberships/assign")
@admin_or_instructor_required
def admin_assign_membership_from_class(class_id):
    db = get_db()
    from_hub = session.get("role") == "instructor" and request.form.get("next") == "/instructor"

    def back(**kwargs):
        return redirect(url_for("instructor_hub", open="classes") if from_hub else url_for("admin_classes", **kwargs))

    class_item = db.execute(
        "SELECT id, class_type, start_time FROM classes WHERE id = ?",
        (class_id,),
    ).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return back()

    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
        allowed_types = {t.strip().lower() for t in (instructor_types or set())}
        if (class_item["class_type"] or "").strip().lower() not in allowed_types:
            flash("You don't have access to assign memberships for this class.", "error")
            return back()

    participant_email = (request.form.get("participant_email") or "").strip().lower()
    membership_option_raw = (request.form.get("membership_option_id") or "").strip()
    start_date_raw = (request.form.get("start_date") or "").strip()
    classes_left_raw = (request.form.get("classes_left") or "").strip()
    past_month = (request.form.get("past_month") or "all").strip() or "all"

    if not participant_email or not membership_option_raw.isdigit():
        flash("Choose a participant and a membership plan.", "error")
        return back(past_month=past_month)

    user_row = db.execute(
        "SELECT id, email FROM users WHERE lower(email) = ? LIMIT 1",
        (participant_email,),
    ).fetchone()
    if not user_row:
        flash("Selected participant is not a registered user.", "error")
        return back(past_month=past_month)

    membership_option_id = int(membership_option_raw)
    membership_option = db.execute(
        """
        SELECT id, name, availability_window, classes_count,
               COALESCE(plan_category, 'pole_sport') AS plan_category,
               COALESCE(plan_categories, '') AS plan_categories
        FROM price_options
        WHERE id = ? AND is_membership = 1
        """,
        (membership_option_id,),
    ).fetchone()
    if not membership_option:
        flash("Membership option not found.", "error")
        return back(past_month=past_month)

    class_type = (class_item["class_type"] or "").strip()
    if not _price_option_matches_class_type(dict(membership_option), class_type):
        flash("This membership is not allowed for the selected class type.", "error")
        return back(past_month=past_month)

    if start_date_raw:
        try:
            start_date = datetime.fromisoformat(start_date_raw)
        except ValueError:
            flash("Start date must be valid.", "error")
            return back(past_month=past_month)
    else:
        start_date = parse_class_time(class_item["start_time"])

    classes_left = membership_option["classes_count"]
    if classes_left_raw:
        if not classes_left_raw.isdigit():
            flash("Classes left must be a number.", "error")
            return back(past_month=past_month)
        classes_left = int(classes_left_raw)
        if classes_left < 0:
            flash("Classes left must be 0 or more.", "error")
            return back(past_month=past_month)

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
        (user_row["id"],),
    )

    existing_active = db.execute(
        """
        SELECT id
        FROM user_memberships
        WHERE user_id = ? AND status = 'active' AND lower(category) = lower(?)
        LIMIT 1
        """,
        (user_row["id"], class_type),
    ).fetchone()
    if existing_active:
        flash(f"This user already has an active {class_type} membership.", "error")
        db.commit()
        return back(past_month=past_month)

    end_date_value = compute_membership_end_date(start_date, membership_option["availability_window"])
    if not end_date_value:
        flash("Could not calculate membership end date from availability.", "error")
        return back(past_month=past_month)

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
            category,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_row["id"],
            membership_option["id"],
            membership_option["name"],
            membership_option["availability_window"],
            membership_option["classes_count"],
            classes_used_offset,
            start_date.date().isoformat(),
            end_date_value.date().isoformat(),
            "active",
            class_type,
            datetime.utcnow().isoformat(),
        ),
    )
    db.commit()
    sync_user_membership_status(db, user_row["id"])
    db.commit()

    flash("Membership assigned successfully.", "success")
    return back(past_month=past_month)


@app.get("/admin/class-planning")
@admin_or_instructor_required
def admin_class_planning():
    classes = get_schedule_rows(include_private=True)
    upcoming_classes = [class_item for class_item in classes if not class_item["is_past"]]
    if session.get("role") != "admin":
        # Instructors have no v2 shell, so they keep the original page.
        return render_template(
            "admin_class_planning_legacy.html",
            upcoming_classes=upcoming_classes,
            active_admin_tab="classes",
            active_admin_subtab="class_planning",
        )

    now_local = get_current_time()
    planned_ids = _admin_planned_class_ids(get_db())
    cards = []
    for class_item in upcoming_classes:
        card = _admin_session_card(class_item, now_local, planned_ids)
        card["planned"] = class_item["id"] in planned_ids or bool((class_item.get("planning_notes") or "").strip())
        cards.append(card)
    needs_planning = [card for card in cards if card["needs_planning"]]
    days = []
    for card in cards:
        if card["needs_planning"]:
            continue
        key = card["start"].date().isoformat()
        if not days or days[-1]["key"] != key:
            days.append({"key": key, "label": card["day_label"], "items": []})
        days[-1]["items"].append(card)
    return render_template(
        "admin_class_planning.html",
        needs_planning=needs_planning,
        days=days,
        total_upcoming=len(cards),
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


def _staff_home_url(default_endpoint="admin_dashboard"):
    """Where staff go when a class page can't be used: instructors have their own hub."""
    return url_for("instructor_hub") if session.get("role") == "instructor" else url_for(default_endpoint)


def _instructor_blocked(db, class_item):
    """True when the signed-in instructor does not teach this class's type."""
    if session.get("role") != "instructor":
        return False
    types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
    return types is not None and (class_item["class_type"] or "").strip().lower() not in {
        t.strip().lower() for t in types
    }


def _deny_instructor(db, class_item):
    """A redirect when an instructor opens a class outside their types, otherwise None."""
    if class_item and _instructor_blocked(db, class_item):
        flash("You don't have access to this class.", "error")
        return redirect(url_for("instructor_hub"))
    return None


@app.get("/admin/api/user-note-history")
@admin_required
def admin_user_note_history():
    email = request.args.get("email", "").strip().lower()
    if not email:
        return jsonify({"notes": []})
    db = get_db()
    rows = db.execute(
        """
        SELECT e.id, e.admin_notes, c.title AS class_title, c.start_time,
               (SELECT GROUP_CONCAT(pm.name, ', ')
                FROM enrollment_moves em
                JOIN pole_moves pm ON pm.id = em.pole_move_id
                WHERE em.enrollment_id = e.id
                ORDER BY pm.name) AS assigned_moves
        FROM enrollments e
        JOIN classes c ON c.id = e.class_id
        WHERE lower(e.participant_email) = ?
          AND (
            (e.admin_notes IS NOT NULL AND trim(e.admin_notes) != '')
            OR e.id IN (SELECT enrollment_id FROM enrollment_moves)
          )
        ORDER BY c.start_time DESC
        """,
        (email,),
    ).fetchall()
    notes = [
        {
            "class_title": row["class_title"],
            "class_date": (row["start_time"] or "")[:16].replace("T", " "),
            "admin_notes": row["admin_notes"] or "",
            "assigned_moves": row["assigned_moves"] or "",
        }
        for row in rows
    ]
    return jsonify({"notes": notes})


@app.get("/admin/classes/<int:class_id>/plan")
@admin_or_instructor_required
def admin_plan_class(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(_staff_home_url("admin_class_planning"))
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied

    if is_class_in_past(class_item):
        flash("Past classes cannot be planned.", "error")
        return redirect(_staff_home_url("admin_class_planning"))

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
    move_status_by_user_id = {}
    if user_id_by_email:
        user_ids = list(user_id_by_email.values())
        placeholders = ",".join("?" for _ in user_ids)
        diary_rows = db.execute(
            f"""
            SELECT ums.user_id, ums.status, pm.id AS move_id, pm.name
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
            )["achieved" if row["status"] == "both_sides" else row["status"]].append(row["name"])
            move_status_by_user_id.setdefault(row["user_id"], {})[row["move_id"]] = row["status"]

    for person in enrollments:
        email_key = (person.get("participant_email") or "").strip().lower()
        user_id = user_id_by_email.get(email_key)
        person["pole_diary"] = diary_by_user_id.get(
            user_id,
            {"achieved": [], "in_progress": [], "wishlist": []},
        )
        person["move_status"] = move_status_by_user_id.get(user_id, {})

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
@admin_or_instructor_required
def update_class_planning_notes(class_id):
    notes = request.form.get("planning_notes", "").strip()
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(_staff_home_url("admin_class_planning"))
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied

    if is_class_in_past(class_item):
        flash("Past classes are read-only.", "error")
        return redirect(_staff_home_url("admin_class_planning"))

    db.execute("UPDATE classes SET planning_notes = ? WHERE id = ?", (notes if notes else None, class_id))
    db.commit()
    flash("Class notes updated.", "success")
    return redirect(url_for("admin_plan_class", class_id=class_id))


def price_option_back_url(default_url):
    next_raw = (request.form.get("next") or "").strip()
    return next_raw if is_safe_local_path(next_raw) else default_url


@app.post("/admin/price-options/add")
@admin_required
def add_price_option():
    name = request.form.get("name", "").strip()
    label = request.form.get("label", "").strip()
    amount_raw = request.form.get("amount_ron", "").strip()
    classes_count_raw = request.form.get("classes_count", "").strip()
    availability_window = get_valid_price_availability(request.form.get("availability_window", ""))
    is_membership = request.form.get("is_membership") == "on"
    plan_category = request.form.get("plan_category", "").strip()
    plan_categories_raw = request.form.getlist("plan_categories")
    db = get_db()
    valid_categories = [
        row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ]
    if not valid_categories:
        valid_categories = ["pole_sport"]
    if plan_category not in valid_categories:
        plan_category = valid_categories[0]
    plan_categories = ",".join(c for c in plan_categories_raw if c in valid_categories) or plan_category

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
            plan_category,
            plan_categories,
            sort_order
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            name,
            label,
            amount_ron,
            classes_count,
            availability_window,
            1 if is_membership else 0,
            plan_category,
            plan_categories,
            next_sort,
        ),
    )
    db.commit()
    flash("Price option added.", "success")
    return redirect(url_for("memberships_page"))


@app.post("/admin/price-options/<int:option_id>/update")
@admin_required
def update_price_option(option_id):
    back_url = price_option_back_url(url_for("memberships_page"))
    error_url = price_option_back_url(url_for("admin_price_options"))
    name = request.form.get("name", "").strip()
    label = request.form.get("label", "").strip()
    amount_raw = request.form.get("amount_ron", "").strip()
    classes_count_raw = request.form.get("classes_count", "").strip()
    availability_window = get_valid_price_availability(request.form.get("availability_window", ""))
    is_membership = request.form.get("is_membership") == "on"
    plan_category = request.form.get("plan_category", "pole_sport").strip()
    plan_categories_raw = request.form.getlist("plan_categories")
    db = get_db()
    valid_ct = [
        row["name"] for row in db.execute(
            "SELECT name FROM class_types WHERE is_event = 0 ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    ] or ["pole_sport", "open_training"]
    if plan_category not in valid_ct:
        plan_category = valid_ct[0]
    plan_categories = ",".join(c for c in plan_categories_raw if c in valid_ct) or None
    keep_categories = (
        "categories_present" not in request.form
        and "plan_category" not in request.form
        and not plan_categories_raw
    )
    if "categories_present" in request.form and not plan_categories:
        flash("Choose at least one class type for this plan.", "error")
        return redirect(error_url)

    if not name:
        flash("Membership name is required.", "error")
        return redirect(error_url)

    if not label:
        flash("Membership description is required.", "error")
        return redirect(error_url)

    try:
        amount_ron = int(amount_raw)
        if amount_ron < 0:
            raise ValueError
    except ValueError:
        flash("Price option amount must be a non-negative integer.", "error")
        return redirect(error_url)

    try:
        classes_count = int(classes_count_raw)
        if classes_count <= 0:
            raise ValueError
    except ValueError:
        flash("Number of classes must be a positive integer.", "error")
        return redirect(error_url)

    if not availability_window:
        flash("Please choose a valid availability window.", "error")
        return redirect(error_url)

    db = get_db()
    existing = db.execute("SELECT id FROM price_options WHERE id = ?", (option_id,)).fetchone()
    if not existing:
        flash("Price option not found.", "error")
        return redirect(error_url)

    if keep_categories:
        # Forms that do not carry the category fields must not wipe them.
        current = db.execute(
            "SELECT plan_category, plan_categories FROM price_options WHERE id = ?", (option_id,)
        ).fetchone()
        plan_category = current["plan_category"]
        plan_categories = current["plan_categories"]

    db.execute(
        """
        UPDATE price_options
        SET name = ?,
            label = ?,
            amount_ron = ?,
            classes_count = ?,
            availability_window = ?,
            is_membership = ?,
            plan_category = ?,
            plan_categories = ?
        WHERE id = ?
        """,
        (
            name,
            label,
            amount_ron,
            classes_count,
            availability_window,
            1 if is_membership else 0,
            plan_category,
            plan_categories,
            option_id,
        ),
    )
    db.commit()
    flash("Price option updated.", "success")
    return redirect(back_url)


@app.post("/admin/price-options/<int:option_id>/delete")
@admin_required
def delete_price_option(option_id):
    back_url = price_option_back_url(url_for("memberships_page"))
    db = get_db()
    existing = db.execute("SELECT id FROM price_options WHERE id = ?", (option_id,)).fetchone()
    if not existing:
        flash("Price option not found.", "error")
        return redirect(back_url)

    db.execute("UPDATE enrollments SET price_option_id = NULL WHERE price_option_id = ?", (option_id,))
    db.execute("DELETE FROM price_options WHERE id = ?", (option_id,))
    db.commit()
    flash("Price option deleted.", "success")
    return redirect(back_url)


@app.route("/admin/classes/new", methods=["GET", "POST"])
@admin_or_instructor_required
def admin_new_class():
    if request.method == "POST":
        return save_class()
    db = get_db()
    instructor_types = None
    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
    db_class_types = db.execute(
        "SELECT name, is_event FROM class_types ORDER BY is_event ASC, sort_order ASC, id ASC"
    ).fetchall()
    if instructor_types is not None:
        allowed = {t.strip().lower() for t in instructor_types}
        db_class_types = [ct for ct in db_class_types if (ct["name"] or "").strip().lower() in allowed]
    return render_template(
        "class_form.html",
        title="Add Class",
        class_item=None,
        class_type_options=CLASS_TYPE_OPTIONS,
        db_class_types=db_class_types,
        class_level_options=CLASS_LEVEL_OPTIONS,
        active_admin_tab="classes",
    )


@app.route("/admin/classes/<int:class_id>/edit", methods=["GET", "POST"])
@admin_or_instructor_required
def admin_edit_class(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_classes"))
    # Instructors can only edit classes of their assigned types
    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
        if instructor_types is not None and (class_item["class_type"] or "").strip().lower() not in {
            t.strip().lower() for t in instructor_types
        }:
            flash("You don't have access to edit this class.", "error")
            return redirect(url_for("admin_classes"))
    if is_class_in_past(class_item):
        flash("Past classes cannot be edited.", "error")
        return redirect(url_for("admin_classes"))
    if request.method == "POST":
        return save_class(class_id)
    instructor_types = None
    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
    db_class_types = db.execute(
        "SELECT name, is_event FROM class_types ORDER BY is_event ASC, sort_order ASC, id ASC"
    ).fetchall()
    if instructor_types is not None:
        allowed = {t.strip().lower() for t in instructor_types}
        db_class_types = [ct for ct in db_class_types if (ct["name"] or "").strip().lower() in allowed]
    return render_template(
        "class_form.html",
        title="Edit Class",
        class_item=class_item,
        class_type_options=CLASS_TYPE_OPTIONS,
        db_class_types=db_class_types,
        class_level_options=CLASS_LEVEL_OPTIONS,
        active_admin_tab="classes",
    )


@app.post("/admin/classes/<int:class_id>/delete")
@admin_or_instructor_required
def admin_delete_class(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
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
@admin_or_instructor_required
def admin_attendance(class_id):
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(_staff_home_url())
    # Instructors can only view attendance for their assigned class types
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied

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
        WHERE u.role IN ('user', 'instructor')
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

    # Build membership name + classes-left info — only show the membership that matches this class type
    class_type_lower = (class_item["class_type"] or "").strip().lower()
    membership_info_by_email = {}
    # Map each participant to the plan they used to book THIS class (if any)
    enrollment_plan_by_email = {}
    for person in enrollments_view:
        _pe = (person.get("participant_email") or "").lower()
        if _pe and person.get("price_option_id"):
            enrollment_plan_by_email.setdefault(_pe, person["price_option_id"])
    participant_user_emails = [
        (person["participant_email"] or "").lower()
        for person in enrollments_view
        if person.get("participant_email")
    ]
    if participant_user_emails:
        class_start_time = class_item["start_time"]
        class_type_for_attendance = (class_item["class_type"] or "").strip().lower()

        def _used_before_class_for_membership(user_email, membership_row):
            filters = []
            params = [user_email, membership_row["price_option_id"], class_start_time]
            if membership_row["start_date"]:
                filters.append("datetime(c.start_time) >= datetime(?)")
                params.append(membership_row["start_date"])
            if membership_row["end_date"]:
                filters.append("datetime(c.start_time) <= datetime(?)")
                params.append(membership_row["end_date"] + "T23:59:59")
            lane_value = (membership_row["category"] or "").strip()
            if lane_value:
                filters.append("lower(c.class_type) = lower(?)")
                params.append(lane_value)

            extra_sql = ""
            if filters:
                extra_sql = " AND " + " AND ".join(filters)

            used_before = db.execute(
                f"""
                SELECT COUNT(*)
                FROM enrollments e
                JOIN classes c ON c.id = e.class_id
                WHERE e.participant_email = ? COLLATE NOCASE
                  AND e.price_option_id = ?
                  AND e.status = 'enrolled'
                  AND datetime(c.start_time) < datetime(?)
                  {extra_sql}
                """,
                params,
            ).fetchone()[0]

            penalty_filters = []
            penalty_params = [user_email, membership_row["price_option_id"], class_start_time]
            if membership_row["start_date"]:
                penalty_filters.append("datetime(ldc.class_start_time) >= datetime(?)")
                penalty_params.append(membership_row["start_date"])
            if membership_row["end_date"]:
                penalty_filters.append("datetime(ldc.class_start_time) <= datetime(?)")
                penalty_params.append(membership_row["end_date"] + "T23:59:59")
            penalty_filter_sql = ""
            if penalty_filters:
                penalty_filter_sql = " AND " + " AND ".join(penalty_filters)

            late_drops_before = db.execute(
                f"""
                SELECT COUNT(*)
                FROM late_drop_membership_charges ldc
                WHERE ldc.participant_email = ? COLLATE NOCASE
                  AND ldc.price_option_id = ?
                  AND datetime(ldc.class_start_time) < datetime(?)
                  {penalty_filter_sql}
                """,
                penalty_params,
            ).fetchone()[0]

            offset = membership_row["classes_used_offset"] or 0
            return used_before + late_drops_before + max(0, offset)

        def _lane_enrollments_before_class(user_email, membership_row):
            filters = ["lower(c.class_type) = lower(?)"]
            params = [user_email, class_start_time, class_type_for_attendance]
            if membership_row["start_date"]:
                filters.append("datetime(c.start_time) >= datetime(?)")
                params.append(membership_row["start_date"])
            if membership_row["end_date"]:
                filters.append("datetime(c.start_time) <= datetime(?)")
                params.append(membership_row["end_date"] + "T23:59:59")

            where_extra = ""
            if filters:
                where_extra = " AND " + " AND ".join(filters)

            lane_count = db.execute(
                f"""
                SELECT COUNT(*)
                FROM enrollments e
                JOIN classes c ON c.id = e.class_id
                WHERE e.participant_email = ? COLLATE NOCASE
                  AND e.status = 'enrolled'
                  AND datetime(c.start_time) < datetime(?)
                  {where_extra}
                """,
                params,
            ).fetchone()[0]
            return lane_count

        placeholders2 = ",".join("?" for _ in participant_user_emails)
        membership_rows = db.execute(
            f"""
            SELECT lower(u.email) AS email, um.id, um.user_id, um.price_option_id, um.status,
                   um.start_date, um.end_date, um.classes_used_offset,
                   COALESCE(um.category, '') AS category,
                   po.name AS membership_name, po.classes_count,
                   COALESCE(po.plan_categories, '') AS plan_categories,
                   COALESCE(po.plan_category, '') AS plan_category
            FROM users u
            JOIN user_memberships um ON um.user_id = u.id
            JOIN price_options po ON po.id = um.price_option_id
            WHERE um.status IN ('active', 'past')
              AND lower(u.email) IN ({placeholders2})
            ORDER BY CASE um.status WHEN 'active' THEN 0 ELSE 1 END, um.id DESC
            """,
            participant_user_emails,
        ).fetchall()
        legacy_category = _class_type_to_category(class_item["class_type"])
        seen = set()
        status_changed_user_ids = set()
        for row in membership_rows:
            email = row["email"]
            if email in seen:
                continue
            # A 'past' membership is only relevant here if it's the exact plan the
            # participant used to book THIS class (e.g. it just went 'past' because
            # this was their final class). Otherwise skip stale expired memberships.
            if row["status"] != "active" and enrollment_plan_by_email.get(email) != row["price_option_id"]:
                continue
            # Match by the membership's bound lane (class type). Fall back to the
            # plan's coverage list / legacy category only for un-migrated rows.
            bound = (row["category"] or "").strip().lower()
            if bound:
                if bound != class_type_lower:
                    continue
            else:
                cats = [c.strip().lower() for c in (row["plan_categories"] or "").split(",") if c.strip()]
                if not cats:
                    _LEGACY_CLASS_TYPES = {"pole sport", "open training"}
                    if class_type_lower not in _LEGACY_CLASS_TYPES:
                        continue
                    if row["plan_category"] != legacy_category:
                        continue
                elif class_type_lower not in cats:
                    continue
            remaining, total_classes = compute_membership_classes_left(db, email, row)
            # Exhausted memberships are only relevant in attendance when this
            # exact plan was used to book this class (the true "last class"
            # scenario). Otherwise hide stale exhausted memberships.
            if remaining <= 0:
                is_enrollment_plan_match = enrollment_plan_by_email.get(email) == row["price_option_id"]
                used_before = _used_before_class_for_membership(email, row) if total_classes > 0 else 0
                lane_used_before = _lane_enrollments_before_class(email, row) if total_classes > 0 else 0
                is_true_last_class_now = (
                    is_enrollment_plan_match
                    and total_classes > 0
                    and used_before == (total_classes - 1)
                    and lane_used_before == (total_classes - 1)
                )
                if is_true_last_class_now:
                    seen.add(email)
                    membership_info_by_email[email] = {
                        "name": row["membership_name"],
                        "classes_left": 0,
                    }
                    continue
                if row["status"] == "active":
                    db.execute("UPDATE user_memberships SET status = 'past' WHERE id = ?", (row["id"],))
                    status_changed_user_ids.add(row["user_id"])
                continue

            seen.add(email)
            membership_info_by_email[email] = {
                "name": row["membership_name"],
                "classes_left": remaining,
            }
        if status_changed_user_ids:
            for user_id in status_changed_user_ids:
                sync_user_membership_status(db, user_id)
            db.commit()

    # ── Pole diary per participant ──
    participant_emails = {
        (person.get("participant_email") or "").strip().lower()
        for person in enrollments_view
        if person.get("participant_email")
        and not (
            person["participant_email"].startswith("manual+")
            and person["participant_email"].endswith("@local")
        )
    }
    user_id_by_email = {}
    if participant_emails:
        _ph = ",".join("?" for _ in participant_emails)
        _rows = db.execute(
            f"SELECT id, lower(email) AS email_key FROM users WHERE lower(email) IN ({_ph})",
            list(participant_emails),
        ).fetchall()
        user_id_by_email = {r["email_key"]: r["id"] for r in _rows}
    diary_by_user_id = {}
    if user_id_by_email:
        _uids = list(user_id_by_email.values())
        _ph2 = ",".join("?" for _ in _uids)
        _diary_rows = db.execute(
            f"""
            SELECT ums.user_id, ums.status, pm.name
            FROM user_move_status ums
            JOIN pole_moves pm ON pm.id = ums.pole_move_id
            WHERE ums.user_id IN ({_ph2})
            ORDER BY pm.name ASC
            """,
            _uids,
        ).fetchall()
        for _r in _diary_rows:
            diary_by_user_id.setdefault(
                _r["user_id"], {"achieved": [], "in_progress": [], "wishlist": []}
            )[_r["status"]].append(_r["name"])
    for person in enrollments_view:
        _ek = (person.get("participant_email") or "").strip().lower()
        person["pole_diary"] = diary_by_user_id.get(
            user_id_by_email.get(_ek), {"achieved": [], "in_progress": [], "wishlist": []}
        )

    return render_template(
        "class_attendance.html",
        class_item=class_item,
        enrollments=enrollments_view,
        available_users=available_users,
        price_options_by_id=price_options_by_id,
        membership_info_by_email=membership_info_by_email,
        class_total=class_total,
        is_past_class=is_past_class,
        spots_left=class_spots_left(db, class_item),
        can_notify_spots=(
            not is_past_class
            and class_item["enrollment_status"] == "open"
            and class_spots_left(db, class_item) > 0
        ),
        notify_cooldown_minutes=spots_notify_cooldown_minutes_left(class_item),
        active_admin_tab="classes",
    )


@app.post("/admin/classes/<int:class_id>/notify-availability")
@admin_or_instructor_required
def admin_notify_class_availability(class_id):
    """Staff button: tell opted-in students that a class still has free spots."""
    db = get_db()
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    if not class_item:
        flash("Class not found.", "error")
        return redirect(url_for("admin_classes"))
    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(db, session.get("admin_user_id") or session.get("user_id"))
        if instructor_types is not None and (class_item["class_type"] or "").strip().lower() not in {
            t.strip().lower() for t in instructor_types
        }:
            flash("You don't have access to this class.", "error")
            return redirect(url_for("admin_classes"))

    back = redirect(url_for("admin_attendance", class_id=class_id))
    if is_class_in_past(class_item):
        flash("This class has already started.", "error")
        return back
    if class_item["enrollment_status"] != "open":
        flash("Open enrollment for this class first, then notify students.", "error")
        return back
    spots_left = class_spots_left(db, class_item)
    if spots_left < 1:
        flash("This class is full, so there is nothing to announce.", "info")
        return back
    if is_write_rate_limited("notify-availability"):
        flash("Please wait a few seconds.", "error")
        return back
    wait_minutes = spots_notify_cooldown_minutes_left(class_item)
    if wait_minutes:
        flash(f"Students were already notified recently. You can send again in {wait_minutes} min.", "info")
        return back

    sender_id = session.get("admin_user_id") or session.get("user_id")
    class_when = parse_class_time(class_item["start_time"]).strftime("%a %d %b, %H:%M")
    spots_label = f"{spots_left} spot{'s' if spots_left != 1 else ''}"
    audience = db.execute(
        """
        SELECT u.id, u.full_name, u.email
        FROM users u
        WHERE u.role IN ('user', 'instructor')
          AND u.id != COALESCE(?, -1)
          AND lower(u.email) NOT IN (
            SELECT lower(e.participant_email) FROM enrollments e WHERE e.class_id = ?
          )
        """,
        (sender_id, class_id),
    ).fetchall()
    pushed = 0
    pushed_emails = set()
    for person in audience:
        if send_push(
            db, person["id"], "spots",
            "Spots left", f"{spots_label} left in {class_item['title']} on {class_when}. Tap to join.",
            url="/schedule", tag=f"spots-left-{class_id}", force=True,
        ):
            pushed += 1
            pushed_emails.add((person["email"] or "").strip().lower())

    emailed = 0
    if smtp_is_configured():
        waiting = db.execute(
            """
            SELECT n.id, n.participant_name, n.participant_email
            FROM class_open_notifications n
            WHERE n.class_id = ? AND n.notified_at IS NULL
              AND lower(n.participant_email) NOT IN (
                SELECT lower(e.participant_email) FROM enrollments e WHERE e.class_id = ?
              )
            """,
            (class_id, class_id),
        ).fetchall()
        for row in waiting:
            # Members who have not opted in get nothing; the others get the push OR the email, never both.
            if not member_accepts_notifications(db, email=row["participant_email"]):
                continue
            if (row["participant_email"] or "").strip().lower() not in pushed_emails:
                if not member_wants_email(db, email=row["participant_email"]):
                    continue
                send_spots_left_email(row["participant_name"], row["participant_email"], class_item, spots_left)
                emailed += 1
            db.execute(
                "UPDATE class_open_notifications SET notified_at = ? WHERE id = ?",
                (datetime.utcnow().isoformat(), row["id"]),
            )

    if not pushed and not emailed:
        db.commit()
        flash("No one to notify yet: nobody has turned on notifications or asked to be told about this class.", "info")
        return back

    db.execute(
        "UPDATE classes SET availability_notified_at = ? WHERE id = ?",
        (get_current_time().isoformat(), class_id),
    )
    db.commit()
    parts = []
    if pushed:
        parts.append(f"push to {pushed}")
    if emailed:
        parts.append(f"email to {emailed}")
    flash(f"Students notified ({', '.join(parts)}): {spots_label} left.", "success")
    return back


@app.post("/admin/classes/<int:class_id>/participants/add")
@admin_or_instructor_required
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
            "SELECT id, full_name, email FROM users WHERE id = ? AND role IN ('user', 'instructor')",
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

        # Look up user's active membership matching the class type to pre-fill price_option_id
        attended_class = db.execute("SELECT class_type, is_event FROM classes WHERE id = ?", (class_id,)).fetchone()
        class_type_name = attended_class["class_type"] if attended_class else ""
        if attended_class and attended_class["is_event"]:
            membership_price_option_id = None
        else:
            membership_price_option_id = _find_active_membership_for_class(
                db, existing_user_id, class_type_name, class_item["start_time"]
            )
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
@admin_or_instructor_required
def update_enrollment_price(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT id, class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(_staff_home_url())

    source = request.form.get("source", "attendance").strip()

    def _redirect_target():
        if source == "instructor":
            return redirect(url_for("instructor_hub", open="classes"))
        if source == "calculator":
            return redirect(url_for("admin_class_calculator_detail", class_id=enrollment["class_id"]))
        return redirect(url_for("admin_attendance", class_id=enrollment["class_id"]))

    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
    if session.get("role") == "instructor":
        denied = _deny_instructor(db, class_item)
        if denied:
            return denied
        source = "instructor"
    if source not in {"calculator", "instructor"} and class_item and is_class_in_past(class_item):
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
@admin_or_instructor_required
def update_enrollment_moves(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT id, class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(_staff_home_url("admin_classes"))

    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied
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
@admin_or_instructor_required
def update_enrollment_admin_notes(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT id, class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(_staff_home_url("admin_classes"))

    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (enrollment["class_id"],)).fetchone()
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied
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
@admin_or_instructor_required
def update_enrollment_user_notes(enrollment_id):
    return update_enrollment_admin_notes(enrollment_id)


def _push_waitlist_promoted(db, enrollment, class_item):
    when_label = parse_class_time(class_item["start_time"]).strftime("%a %d %b, %H:%M")
    for user_id in push_user_ids_for_emails(db, [enrollment["participant_email"]]):
        notify_member(
            db, user_id, "spots",
            "A spot opened up", f"You're in {class_item['title']} on {when_label}.",
            url="/user/account?tab=classes", tag=f"promoted-{class_item['id']}",
        )


@app.post("/admin/enrollment/<int:enrollment_id>/promote")
@admin_or_instructor_required
def promote_waiting(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT * FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment or enrollment["status"] != "waiting":
        flash("Waiting list participant not found.", "error")
        return redirect(_staff_home_url())

    class_id = enrollment["class_id"]
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied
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
        if user_row and not (class_item and class_item["is_event"]):
            class_type_name = class_item["class_type"] if class_item and class_item["class_type"] else ""
            matched_price_option_id = _find_active_membership_for_class(
                db, user_row["id"], class_type_name, class_item["start_time"]
            )
            if matched_price_option_id:
                db.execute(
                    "UPDATE enrollments SET status = 'enrolled', price_option_id = ? WHERE id = ?",
                    (matched_price_option_id, enrollment_id),
                )
                db.commit()
                _push_waitlist_promoted(db, enrollment, class_item)
                flash("Participant moved from waiting list to enrolled.", "success")
                return redirect(url_for("admin_attendance", class_id=class_id))

    db.execute("UPDATE enrollments SET status = 'enrolled' WHERE id = ?", (enrollment_id,))
    db.commit()
    _push_waitlist_promoted(db, enrollment, class_item)
    flash("Participant moved from waiting list to enrolled.", "success")
    return redirect(url_for("admin_attendance", class_id=class_id))


@app.post("/admin/enrollment/<int:enrollment_id>/delete")
@admin_or_instructor_required
def delete_enrollment(enrollment_id):
    db = get_db()
    enrollment = db.execute("SELECT class_id FROM enrollments WHERE id = ?", (enrollment_id,)).fetchone()
    if not enrollment:
        flash("Participant not found.", "error")
        return redirect(_staff_home_url())

    class_id = enrollment["class_id"]
    class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
    denied = _deny_instructor(db, class_item)
    if denied:
        return denied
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
    enrollment_opens_at_raw = (request.form.get("enrollment_opens_at") or "").strip()
    enrollment_opens_at = None
    if enrollment_opens_at_raw:
        try:
            datetime.fromisoformat(enrollment_opens_at_raw)
            enrollment_opens_at = enrollment_opens_at_raw
        except ValueError:
            pass
    class_level = get_valid_class_level(request.form.get("class_level", ""))
    class_type = get_valid_class_type(request.form.get("class_type", ""))
    duration_minutes_raw = (request.form.get("duration_minutes") or "").strip()
    duration_minutes = 90  # default
    if duration_minutes_raw:
        try:
            duration_minutes = int(duration_minutes_raw)
            if duration_minutes <= 0:
                duration_minutes = 90
        except ValueError:
            pass
    event_fee_raw = (request.form.get("event_fee") or "").strip()
    event_fee = None
    if event_fee_raw:
        try:
            event_fee = float(event_fee_raw)
            if event_fee < 0:
                event_fee = None
        except ValueError:
            pass

    if not all([title, start_time, capacity_raw]):
        flash("Title, start time and capacity are required.", "error")
        return redirect(request.url)
    if not instructor:
        instructor = "Staff"

    try:
        capacity = int(capacity_raw)
        if capacity <= 0:
            raise ValueError
        datetime.fromisoformat(start_time)
    except ValueError:
        flash("Please provide a valid date/time and positive capacity.", "error")
        return redirect(request.url)

    db = get_db()

    if session.get("role") == "instructor":
        instructor_types = get_instructor_class_types(
            db, session.get("admin_user_id") or session.get("user_id")
        )
        allowed_types = {t.strip().lower() for t in (instructor_types or set())}
        if not class_type.strip().lower() in allowed_types:
            flash("You can only create or edit classes for your assigned class types.", "error")
            return redirect(request.url)

    previous_status = None
    existing_class = None
    if class_id is not None:
        existing_class = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
        if not existing_class:
            flash("Class not found.", "error")
            return redirect(url_for("admin_classes"))
        previous_status = existing_class["enrollment_status"]

    is_event = 1 if request.form.get("is_event") in ("1", "on", "true") else 0

    if class_id is None:
        db.execute(
            """
            INSERT INTO classes (title, description, instructor, start_time, capacity, enrollment_status, enrollment_opens_at, class_type, class_level, is_event, duration_minutes, event_fee)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, description or "", instructor, start_time, capacity, enrollment_status, enrollment_opens_at, class_type, class_level, is_event, duration_minutes, event_fee),
        )
        flash("Class created.", "success")
    else:
        # If admin sets status to open manually, clear the scheduled open time
        if enrollment_status == "open":
            enrollment_opens_at = None
        db.execute(
            """
            UPDATE classes
            SET title = ?, description = ?, instructor = ?, start_time = ?, capacity = ?, enrollment_status = ?, enrollment_opens_at = ?, class_type = ?, class_level = ?, duration_minutes = ?, event_fee = ?
            WHERE id = ?
            """,
            (title, description or "", instructor, start_time, capacity, enrollment_status, enrollment_opens_at, class_type, class_level, duration_minutes, event_fee, class_id),
        )
        flash("Class updated.", "success")

    db.commit()

    if (
        class_id is not None
        and previous_status == "closed"
        and enrollment_status == "open"
        and student_notifications_enabled()
    ):
        class_item = db.execute("SELECT * FROM classes WHERE id = ?", (class_id,)).fetchone()
        pending_notifications = db.execute(
            "SELECT id, participant_name, participant_email FROM class_open_notifications WHERE class_id = ? AND notified_at IS NULL",
            (class_id,),
        ).fetchall()
        sent_count = 0
        push_count = 0
        skipped_count = 0
        class_when = parse_class_time(class_item["start_time"]).strftime("%a %d %b, %H:%M")
        for row in pending_notifications:
            if not member_accepts_notifications(db, email=row["participant_email"]):
                skipped_count += 1
                continue
            pushed_to_person = False
            for waiting_user_id in push_user_ids_for_emails(db, [row["participant_email"]]):
                if send_push(
                    db, waiting_user_id, "spots",
                    "Class is open", f"{class_item['title']} on {class_when} is now open to join.",
                    url="/schedule", tag=f"class-open-{class_id}",
                ):
                    pushed_to_person = True
            if pushed_to_person:
                # Push replaces the email, so nobody gets both.
                db.execute(
                    "UPDATE class_open_notifications SET notified_at = ? WHERE id = ?",
                    (datetime.utcnow().isoformat(), row["id"]),
                )
                push_count += 1
                continue
            if not member_wants_email(db, email=row["participant_email"]):
                skipped_count += 1
                continue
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
            if push_count > 0:
                flash(f"Sent {push_count} class-open notification(s) by push.", "success")
            if sent_count > 0:
                flash(f"Sent {sent_count} class-open notification email(s).", "success")
            if sent_count + push_count + skipped_count < len(pending_notifications):
                flash(
                    "Some notification emails were not sent. Configure SMTP settings in app environment.",
                    "error",
                )
            db.commit()

    next_page = (request.form.get("next") or request.args.get("next") or "").strip()
    if next_page == "overview":
        return redirect(url_for("admin_class_overview"))
    return redirect(url_for("admin_classes"))


def send_new_booking_request_email(requester_name, requester_email, start_dt, notes, participant_names, guest_count=0, guest_names=None):
    admin_email = os.getenv("ADMIN_EMAIL", "").strip()
    if not admin_email:
        return

    participant_lines = ""
    if participant_names:
        participant_lines = "\nParticipants: " + ", ".join(participant_names)
    if guest_count:
        participant_lines += f"\nGuests (not studio members, {guest_count}): {guest_names or '-'}"

    notes_line = f"\nNotes: {notes}" if notes else ""
    booking_time = start_dt.strftime("%A, %d %B %Y at %H:%M")

    message = EmailMessage()
    message["Subject"] = f"New booking request from {requester_name}"
    message["To"] = admin_email
    message.set_content(
        "New booking request!\n\n"
        f"Requester: {requester_name} ({requester_email})\n"
        f"Requested time: {booking_time}\n"
        f"Total participants: {1 + len(participant_names) + guest_count}"
        f"{participant_lines}{notes_line}\n\n"
        "Open the admin Requests page to review and approve or reject it:\n"
        "https://verticalarts.ro/admin/requests"
    )
    _smtp_send(message)


if __name__ == "__main__":
    app.run(debug=True)
