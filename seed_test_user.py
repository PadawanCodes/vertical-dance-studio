import os
os.environ.setdefault("SECRET_KEY", "local-dev-secret")
from app import app, get_db
from werkzeug.security import generate_password_hash
from datetime import datetime

with app.app_context():
    db = get_db()
    existing = db.execute("SELECT id FROM users WHERE lower(email) = 'testmember@vertical.com'").fetchone()
    if existing:
        print("User already exists, id:", existing["id"])
    else:
        db.execute(
            "INSERT INTO users (full_name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'user', ?)",
            ("Test Member", "testmember@vertical.com", generate_password_hash("Member1234!"), datetime.utcnow().isoformat()),
        )
        db.commit()
        print("Created test member: testmember@vertical.com / Member1234!")
