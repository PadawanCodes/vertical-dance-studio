import os
os.environ.setdefault("SECRET_KEY", "local-dev-secret")
from app import app, get_db

with app.app_context():
    db = get_db()
    db.execute("UPDATE users SET role='user' WHERE email='testmember@vertical.com'")
    db.commit()
    row = db.execute("SELECT id, role FROM users WHERE email='testmember@vertical.com'").fetchone()
    print(f"testmember@vertical.com is now role='{row['role']}' (id={row['id']})")
