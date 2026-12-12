# Global-IMS

Inventory and production management for a discrete manufacturing plant. Global-IMS tracks stock, bill-of-materials
recipes, purchase and sales orders, worker output and daily dispatches, and turns them into a cost and profit dashboard.

It's built with Django and PostgreSQL. It's also packaged as an Android app with Capacitor, so shop-floor staff can use it
on their phones.

## What it does

- **Inventory:** add products, record stock coming in and going out, and correct mistakes. Raw material is tracked in
  tonnes. Core boxes are tracked by count, with the weight of a single box.
- **Bill of materials:** recipes that define which raw materials, and how much of each, go into a finished product,
  including a scrap factor.
- **Production and workforce:** log boxes produced per employee per day, with monthly totals and a day-by-day breakdown.
- **Vendor orders:** take orders per company, keep vendor profiles, and deliver stock against an order.
- **Daily core box dispatch:** record dispatches per company with optional image attachments, and export them to Excel.
- **Financial dashboard:** revenue, cost of goods sold, gross profit, inventory valuation and a six-month trend.
- **Light and dark mode**, and a layout that works on phones.

## Engineering highlights

**An append-only stock ledger.** Stock levels are never edited directly. Every receipt, issue, correction and production
run is written to an `InventoryLedger` entry inside a database transaction. Updating or deleting ledger entries is
blocked at both the model and the queryset level, so the history is always complete.

**Stock can't go negative, even under concurrent use.** Every write runs inside `transaction.atomic()` and locks the
affected rows with `select_for_update()`. A database `CheckConstraint` (`current_stock >= 0`) is the final safety net.
Manufacturing orders lock their raw materials in sorted ID order to avoid deadlocks.

**Costing.** Purchases update a moving weighted-average cost. Manufacturing orders expand the bill of materials and
consume raw materials. Sales record cost of goods sold, which feeds the dashboard.

**Efficient queries.** Read paths use `select_related` and `prefetch_related`, and totals are computed in the database
with `Sum`, `Count` and `Coalesce`, avoiding N+1 queries.

**Security.**
- Every page requires a login.
- Session and CSRF cookies are `Secure` in production, and session cookies are `HttpOnly`.
- There's no hard-coded admin password: the admin account is created from an environment variable.
- Excel exports escape cell values that start with `=`, `+`, `-` or `@`, to prevent spreadsheet formula injection.

**Tests.** More than 90 automated tests cover inventory mutations, the ledger rules, transactions and the dashboard
calculations.

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12+, Django 6 |
| Database | SQLite for local use, PostgreSQL in production (`dj-database-url`, `psycopg2`) |
| Configuration | `django-environ` with a `.env` file |
| Frontend | Django templates, Tailwind CSS (pre-built), Chart.js |
| Excel export | `openpyxl` |
| Serving | Gunicorn, Uvicorn, WhiteNoise for static files |
| Mobile | Capacitor (Android and iOS shells) |
| CI | GitHub Actions builds the Android debug APK on every push to `main` |

## Project structure

```
core_erp/        Django project settings and URL configuration
inventory/       Items, bills of materials, employees, production logs, companies, dispatches; most views
transactions/    Contacts, purchase orders, the inventory ledger, and the order-processing services
dashboard/       Financial metrics service and dashboard view
templates/       Shared and app templates
static/          Tailwind source (static/src) and the built stylesheet (static/css)
mobile_shell/    Fallback page for the Capacitor app
android/, ios/   Native Capacitor projects
build.sh         Production build script
ensure_db_ready.py  Prepares the database and admin user on deploy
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
cp .env.example .env          # then set SECRET_KEY
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000 and sign in with the account you just created.

By default the SQLite database is stored outside the project folder, so it survives a fresh clone:

- Windows: `%LOCALAPPDATA%\GlobalIMS\global_ims.sqlite3`
- macOS: `~/Library/Application Support/GlobalIMS/global_ims.sqlite3`

Set `SQLITE_PATH` in `.env` to store it somewhere else. Set `DATABASE_URL` to use PostgreSQL instead.

### Environment variables

| Variable | Purpose |
| --- | --- |
| `SECRET_KEY` | Django secret key (required) |
| `DEBUG` | `True` for local development, `False` in production |
| `ALLOWED_HOSTS` | Comma-separated host names |
| `TIME_ZONE` | Defaults to `Asia/Kolkata`; daily counts reset at local midnight |
| `SQLITE_PATH` | Optional custom location for the SQLite file |
| `DATABASE_URL` | Optional PostgreSQL connection string (SSL is required) |
| `DJANGO_SUPERUSER_PASSWORD` | Used by `ensure_db_ready.py` to create or update the `admin` user on deploy |

### Running the tests

```bash
python manage.py test
```

### Rebuilding the CSS

The built stylesheet is committed, so you only need this if you change templates or `static/src/app.css`:

```bash
npm install
npm run build:css      # or: npm run watch:css
```

## Deployment

The app is deployed on Render. `build.sh` installs dependencies, collects static files and runs `ensure_db_ready.py`,
which applies migrations to a fresh database and sets up the admin user. Serve it with Gunicorn:

```bash
gunicorn core_erp.wsgi
```

Set `DEBUG=False`, a strong `SECRET_KEY`, `ALLOWED_HOSTS`, `DATABASE_URL` and `DJANGO_SUPERUSER_PASSWORD` in the hosting
environment.

## Mobile app

The Android and iOS apps are Capacitor shells that load the hosted web app, so they always run the latest version
without a store update.

- **Every push to `main`:** GitHub Actions builds a debug APK and uploads it as a workflow artifact.
- **Building locally:**

```bash
npm install
npm run mobile:sync
npm run mobile:build:android
```

## More detail

[ARCHITECTURE.md](ARCHITECTURE.md) covers the design in depth: the data model, the service layer and the concurrency
rules.
