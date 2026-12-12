# Global-IMS

Inventory and production management for a discrete manufacturing plant. Global-IMS tracks stock, bill-of-materials
recipes, purchase and sales orders, worker output and daily dispatches, and turns them into a cost and profit dashboard.

It's a full-stack web application built with FastAPI, SQLAlchemy and PostgreSQL, with server-rendered pages and a
responsive layout that also works in a phone's browser.

## What it does

- **Inventory:** add products, record stock coming in and going out, and correct mistakes. Raw material is tracked in
  tonnes. Core boxes are tracked by count, with the weight of a single box.
- **Bill of materials:** recipes that define which raw materials, and how much of each, go into a finished product,
  including a scrap factor.
- **Production and workforce:** log boxes produced per employee per day, with monthly totals and a day-by-day breakdown.
- **Vendor orders:** take orders per company, keep vendor profiles, and deliver stock against an order.
- **Daily core box dispatch:** record dispatches per company with optional image attachments, and export them to Excel.
- **Financial dashboard:** revenue, cost of goods sold, gross profit, inventory valuation and a six-month trend.
- **Admin panel** at `/admin/` for superusers, to browse and correct any record.
- **Light and dark mode**, and a layout that works on phones.

## Engineering highlights

**An append-only stock ledger.** Stock levels are never edited directly. Every receipt, issue, correction and production
run is written to an `InventoryLedger` entry inside a database transaction. SQLAlchemy events block updating or deleting
ledger rows, including bulk `UPDATE`/`DELETE` statements, so the history is always complete.

**Stock can't go negative, even under concurrent use.** Every stock change runs inside a transaction savepoint and locks
the affected rows with `SELECT ... FOR UPDATE`. A database check constraint (`current_stock >= 0`) is the final safety
net. Manufacturing orders lock their raw materials in sorted ID order to avoid deadlocks.

**Costing.** Purchases update a moving weighted-average cost. Manufacturing orders expand the bill of materials and
consume raw materials. Sales record cost of goods sold, which feeds the dashboard.

**Efficient queries.** Totals are computed in the database with `SUM`/`COUNT` and related rows are loaded eagerly, so
pages run a small, fixed number of queries. Tests enforce a query budget for each page.

**Security.**
- Every page requires sign-in. Passwords are stored as salted PBKDF2-SHA256 hashes.
- Sessions live in a signed, `HttpOnly`, `SameSite=Lax` cookie that is `Secure` in production. Changing a password
  signs out that account's other sessions.
- Every form carries a CSRF token, and cross-site form posts are rejected.
- There's no hard-coded admin password: the admin account is created from an environment variable.
- Uploaded images are checked by content and size, and served with a locked-down content security policy.
- Excel exports escape cell values that start with `=`, `+`, `-` or `@`, to prevent spreadsheet formula injection.

**Tests.** About 150 automated tests cover every page and form action, the ledger rules, transactions, the dashboard
calculations, sign-in, CSRF and malformed input.

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12+, FastAPI, Starlette |
| Database | SQLAlchemy 2 and Alembic migrations; SQLite locally, PostgreSQL in production (`psycopg2`) |
| Admin | SQLAdmin, behind the app's own sign-in |
| Frontend | Jinja2 templates, plain CSS and JavaScript (no build step), Chart.js |
| Excel export | `openpyxl` |
| Serving | Uvicorn |

## Project structure

```
app/
  main.py          App factory, middleware (sessions, security headers, HTTPS), static files, error pages
  cli.py           Database and user management commands
  admin.py         SQLAdmin views
  web.py           Templates, flash messages, URL helpers, sign-in dependency
  forms.py         Parsing and validating form input
  core/            config.py (settings), database.py (engine, sessions), security.py (passwords, CSRF)
  models/          One module per area: inventory, production, dispatch, contacts, ledger, orders, user
  routers/         Pages: inventory, employees, vendor orders, daily core box, dashboard, sign-in
  services/        Ledger (purchase, manufacturing, sales), catalog lookups, dashboard metrics
  templates/       Jinja2 templates, one folder per page
  static/          css/app.css: the stylesheet, edited directly
migrations/        Alembic database migrations
tests/             pytest suite
build.sh           Production build script
```

## Running it locally

You need Python 3.12 or newer.

```bash
git clone https://github.com/anaskhan7866/Global-IMS.git
cd Global-IMS

python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env                       # then set SECRET_KEY
python -m app.cli migrate                  # create or upgrade the database tables
python -m app.cli createuser admin --superuser
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 and sign in with the account you just created.

By default the SQLite database is stored outside the project folder, so it survives a fresh clone and isn't touched by
OneDrive or iCloud sync:

- Windows: `%LOCALAPPDATA%\GlobalIMS\global_ims_fastapi.sqlite3`
- macOS: `~/Library/Application Support/GlobalIMS/global_ims_fastapi.sqlite3`
- Linux: `~/.local/share/GlobalIMS/global_ims_fastapi.sqlite3`

Set `SQLITE_PATH` in `.env` to store it somewhere else. Set `DATABASE_URL` to use PostgreSQL instead.

### Managing users

```bash
python -m app.cli createuser NAME [--superuser]   # prompts for a password
python -m app.cli setpassword NAME
```

Superusers can also add users and reset passwords in the admin panel at `/admin/`.

### Environment variables

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Signs the session cookie. Required in production, at least 32 characters |
| `DEBUG` | `True` for local development, `False` in production |
| `ALLOWED_HOSTS` | Comma-separated host names; `.example.com` also allows its subdomains |
| `CSRF_TRUSTED_ORIGINS` | Optional extra origins allowed to post forms |
| `TIME_ZONE` | Defaults to `Asia/Kolkata`; daily counts reset at local midnight |
| `SQLITE_PATH` | Optional custom location for the SQLite file |
| `DATABASE_URL` | Optional PostgreSQL connection string (SSL is required) |
| `ADMIN_USERNAME` | Admin account name for `python -m app.cli init` (default `admin`) |
| `ADMIN_PASSWORD` | Used by `python -m app.cli init` to create or update the admin account on deploy |

### Running the tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests use their own temporary database and never touch your data.

### Styling

There is no frontend build step and no Node.js. Pages are plain HTML (Jinja2 templates), CSS and JavaScript.
Edit `app/static/css/app.css` directly; the browser picks up changes on the next page load.

## Deployment

The app is deployed on Render. `build.sh` installs dependencies and runs `python -m app.cli init`, which applies the
database migrations and creates or updates the admin account from `ADMIN_PASSWORD`. Start it with:

```bash
uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"
```

Set `DEBUG=False`, a strong `SECRET_KEY`, `ALLOWED_HOSTS`, `DATABASE_URL` and `ADMIN_PASSWORD` in the hosting
environment.

## More detail

[ARCHITECTURE.md](ARCHITECTURE.md) covers the design in depth: the data model, the service layer and the concurrency
rules.
