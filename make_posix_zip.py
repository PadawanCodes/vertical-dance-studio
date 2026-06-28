import os
import zipfile
root = r"C:\repos\vertical"
zip_path = os.path.join(root, "app-posix.zip")
items = [
    "app.py","requirements.txt","Procfile","README.md",
    "static/styles.css",
    "static/cosmic-kit.css",
    "templates/admin_dashboard.html","templates/admin_login.html","templates/base.html",
    "templates/_admin_tabs.html","templates/admin_studio.html","templates/admin_price_options.html","templates/admin_classes.html","templates/admin_class_planning.html","templates/admin_class_calculator.html","templates/admin_pole_dictionary.html","templates/admin_users.html","templates/admin_user_experience.html",
    "templates/class_attendance.html","templates/class_planning.html","templates/class_calculator.html","templates/class_form.html","templates/index.html","templates/schedule.html",
    "templates/user_login.html","templates/user_register.html","templates/user_account.html","templates/community.html","templates/login.html",
    "templates/forgot_password.html","templates/reset_password.html",
    "templates/admin_stats.html",
    "templates/admin_polibrary_review.html",
    "templates/admin_vibe_check.html",
    "templates/polibrary.html",
    "templates/account.html",
    "templates/beta_home.html",
    "templates/index_public.html",
    "templates/schedule_public.html",
]
if os.path.exists(zip_path):
    os.remove(zip_path)
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for rel in items:
        zf.write(os.path.join(root, rel.replace('/','\\')), arcname=rel)
