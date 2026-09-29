import os
import zipfile
root = r"C:\repos\vertical"
zip_path = os.path.join(root, "app-posix.zip")
items = [
    "app.py","requirements.txt","Procfile","README.md",
    "static/styles.css","static/cosmic-kit.css","static/logo.svg","static/vertical-only.svg","static/studio.jpeg","static/studio_layout.jpeg",
    "templates/_admin_tabs.html","templates/_user_tabs.html","templates/_polibrary_section.html",
    "templates/base.html",
    "templates/about_us.html","templates/account.html","templates/coming_soon.html",
    "templates/bingo.html",
    "templates/admin_bio.html","templates/admin_bingo.html","templates/admin_bookings.html",
    "templates/admin_class_calculator.html",
    "templates/admin_class_catalog.html","templates/admin_class_overview.html",
    "templates/admin_class_planning.html","templates/admin_classes.html",
    "templates/admin_dashboard.html","templates/admin_instructors.html","templates/admin_login.html",
    "templates/admin_overview.html",
    "templates/admin_pole_dictionary.html","templates/admin_price_options.html",
    "templates/admin_requests.html","templates/admin_stats.html","templates/admin_studio.html",
    "templates/admin_team.html","templates/admin_user_experience.html","templates/admin_users.html",
    "templates/admin_terms.html","templates/admin_settings.html",
    "templates/admin_piggy_bank.html",
    "templates/admin_promo_cards.html",
    "templates/class_attendance.html","templates/class_calculator.html",
    "templates/class_form.html","templates/class_planning.html",
    "templates/community.html","templates/forgot_password.html",
    "templates/index.html","templates/index_public.html",
    "templates/login.html","templates/memberships_public.html",
    "templates/polibrary_user.html","templates/reset_password.html",
    "templates/schedule.html","templates/schedule_public.html",
    "templates/stats.html","templates/user_account.html","templates/user_dashboard.html",
    "templates/user_login.html","templates/user_register.html",
]
# Filter to only files that actually exist
items = [i for i in items if os.path.exists(os.path.join(root, i.replace('/', '\\')))]
if os.path.exists(zip_path):
    os.remove(zip_path)
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for rel in items:
        zf.write(os.path.join(root, rel.replace('/','\\')), arcname=rel)
