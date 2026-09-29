import os
os.environ.setdefault("SECRET_KEY", "local-dev-secret")
from app import app, get_db
with app.app_context():
    db = get_db()
    cols = {c["name"] for c in db.execute("PRAGMA table_info(pole_moves)").fetchall()}
    if "image_fit" not in cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN image_fit TEXT NOT NULL DEFAULT 'cover'")
    if "image_position" not in cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN image_position TEXT NOT NULL DEFAULT 'center'")
    if "image_scale" not in cols:
        db.execute("ALTER TABLE pole_moves ADD COLUMN image_scale INTEGER NOT NULL DEFAULT 100")
    # Create instructor_class_types if missing
    db.execute("""
        CREATE TABLE IF NOT EXISTS instructor_class_types (
            instructor_user_id INTEGER NOT NULL,
            class_type_name TEXT NOT NULL,
            PRIMARY KEY (instructor_user_id, class_type_name),
            FOREIGN KEY (instructor_user_id) REFERENCES users(id)
        )
    """)
    db.commit()
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    print("Tables:", sorted(tables))

