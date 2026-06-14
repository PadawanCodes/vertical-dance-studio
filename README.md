# Vertical Dance Studio Website

Flask web app for a dance studio with public scheduling + booking and admin management.

## Features

- Public pages for studio description, owners, and class schedule
- User registration to classes
- Automatic waiting-list enrollment when class capacity is full
- Admin login and dashboard
- Admin can add/edit/delete classes
- Admin can edit studio/owner descriptions
- Admin attendance view, including promoting users from waiting list

## Run locally

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Start app:
   ```bash
   python app.py
   ```
3. Open `http://127.0.0.1:5000`

Default admin credentials (change in Azure App Settings):

- `ADMIN_USER=admin`
- `ADMIN_PASSWORD=admin123`

## Deploy to Azure App Service

1. Create an App Service (Python 3.10+ runtime).
2. Set startup command to:
   ```bash
   gunicorn app:app
   ```
3. Configure App Settings:
   - `FLASK_SECRET_KEY` (strong random value)
   - `ADMIN_USER`
   - `ADMIN_PASSWORD`
   - `WEB_CONCURRENCY` (optional, default `3`)
   - `GUNICORN_THREADS` (optional, default `4`)
   - `SCHEDULE_PAGE_CACHE_SECONDS` (optional, default `5`)
   - `WRITE_RATE_WINDOW_SECONDS` (optional, default `10`)
   - `WRITE_RATE_MAX_ATTEMPTS` (optional, default `5`)
4. Deploy code via GitHub Actions, Azure DevOps, or ZIP deploy.

Notes:

- Current data store is SQLite (`studio.db`) for quick setup. For production on Azure, migrate to Azure Database for PostgreSQL.
