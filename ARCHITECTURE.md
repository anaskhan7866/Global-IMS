# Global-IMS Architecture

Global-IMS is an inventory and production management system for a discrete manufacturing plant that makes core boxes.
It covers raw material procurement, bill-of-materials (BOM) recipes, shop-floor output per worker, daily dispatches to
client companies, vendor orders and a financial dashboard. Every stock movement is recorded in an append-only ledger.

This document describes how the code is organised and the rules it enforces.

## 1. Guiding principles

1. **Stock is only changed through the ledger.** Every receipt, issue, correction and production run writes an
   `InventoryLedger` row in the same transaction that changes `Item.current_stock`. Ledger rows can't be updated or
   deleted.
2. **Concurrent use can't corrupt stock.** Stock changes lock the affected `Item` rows (`SELECT ... FOR UPDATE`) inside a
   transaction savepoint, and check constraints in the database reject negative stock.
3. **A product is identified by name and unit weight.** Two core boxes with the same name but different weights (for
   example `GI Core Box` at 3.5 kg and at 5.2 kg) are separate items. `weight` is always the weight of one box, never a
   batch total. Raw material is measured in tonnes; core boxes are counted in whole pieces.
4. **Shop-floor forms stay short.** The inventory form asks for name, quantity and weight. Box names can be typed freely;
   an unknown name creates the catalog item on the fly (`get_or_resolve_production_item`).
5. **Pages run a fixed number of queries.** Totals are aggregated in SQL and related rows are loaded eagerly; tests
   enforce a query budget per page.

## 2. Technology stack

| Layer | Technology | Notes |
| --- | --- | --- |
| Runtime | Python 3.12+ | |
| Web framework | FastAPI on Starlette, served by Uvicorn | Sync route handlers run in a thread pool |
| Database access | SQLAlchemy 2 (sync ORM), Alembic migrations | |
| Database | SQLite locally, PostgreSQL in production | SQLite uses WAL, `synchronous=FULL`, foreign keys on, `BEGIN IMMEDIATE` |
| Templates | Jinja2, with Django-compatible filters (`date`, `floatformat`, ...) | |
| Styling | One plain stylesheet, `app/static/css/app.css`, edited directly | No build step, no Node.js, no web fonts |
| Charts | Chart.js 4.4.9, pinned with a subresource-integrity hash | |
| Admin | SQLAdmin at `/admin/` | Uses the app's own sign-in; superusers only |
| Excel export | openpyxl | |
| Time zone | `Asia/Kolkata` by default | "Today" and monthly totals use the local calendar day |

## 3. Request flow

```mermaid
graph TD
    Browser --> MW["Middleware<br/>TrustedHost → Security headers / HTTPS / cross-site check → Session cookie → GZip"]
    MW --> Router["Routers (app/routers)<br/>sign-in required, CSRF-checked forms"]
    MW --> Admin["SQLAdmin (/admin/)<br/>active superusers only"]
    Router --> Services["Services (app/services)<br/>ledger, catalog, dashboard"]
    Router --> Templates["Jinja2 templates"]
    Services --> ORM["SQLAlchemy models (app/models/)<br/>ledger immutability events"]
    Admin --> ORM
    ORM --> DB[("SQLite / PostgreSQL")]
```

Each request gets one SQLAlchemy session (`get_db`). Route handlers change data and commit once at the end. Service
functions don't commit: they wrap their work in `atomic(db)` (a savepoint), so a failure undoes all of it and the caller
decides whether to commit.

## 4. Repository layout

```
app/
  main.py            create_app(): routers, middleware, static files (cache-busted with ?v=<hash>), error pages, /healthz
  cli.py             init | migrate | createuser | setpassword
  admin.py           SQLAdmin views and the shared-session authentication backend
  web.py             Jinja2 environment, url()/static() helpers, flash messages, sign-in and CSRF dependencies
  forms.py           Parsing of form input: quantities, decimals, ids, dates, text clipping
  core/
    config.py        Settings from environment variables and .env; APP_DIR and BASE_DIR paths
    database.py      Engine and SQLite pragmas, SessionLocal, get_db, atomic(), local date/time helpers
    security.py      PBKDF2 password hashing, session sign-in, CSRF tokens
  models/            Import everything from app.models
    choices.py       ItemType, UnitOfMeasure, ContactType, TransactionType, PurchaseOrderStatus, format_quantity
    columns.py       created_column(), updated_column()
    inventory.py     Item, BillOfMaterials, BOMComponent; unit follows type
    production.py    Employee, ProductionLog
    dispatch.py      Company, DailyCoreBoxDispatch
    contacts.py      Contact; GST number normalised
    ledger.py        InventoryLedger and its immutability events
    orders.py        PurchaseOrder
    user.py          User
  routers/
    auth.py          /login/, /logout/
    inventory.py     /, /inventory/, /add-inventory/
    employees.py     /employees/, /employees/{id}/{month}/
    vendor_orders.py /vendor-orders/
    daily_core_box.py /daily-core-box/..., image attachments, Excel export
    dashboard.py     /dashboard/
  services/
    ledger.py        process_purchase_order, process_manufacturing_order, process_sales_order
    catalog.py       Item and contact lookups, get_or_resolve_production_item
    dashboard.py     get_financial_metrics, get_monthly_trend
  templates/         base.html, error.html, partials/, and one folder per page:
                     auth/, dashboard/, inventory/, employees/, vendor_orders/, daily_core_box/
  static/            css/app.css (the stylesheet)
migrations/          Alembic environment and versions
tests/               pytest suite and factories
```

## 5. Data model

| Table | Model | Purpose |
| --- | --- | --- |
| `item` | `Item` | Raw materials and finished goods: stock, unit weight, unit of measure, moving average cost |
| `bill_of_materials` | `BillOfMaterials` | A versioned recipe for a finished good |
| `bom_component` | `BOMComponent` | Raw material, quantity per unit and scrap percentage in a recipe |
| `employee` | `Employee` | Shop-floor workers |
| `production_log` | `ProductionLog` | Boxes made by an employee on a date |
| `company` | `Company` | Client companies that take daily core box dispatches |
| `daily_core_box_dispatch` | `DailyCoreBoxDispatch` | A dispatch: box type, quantity, date, gate pass, vehicle, destination, optional image |
| `contact` | `Contact` | Vendors and clients (GST number stored upper-case) |
| `inventory_ledger` | `InventoryLedger` | Append-only record of every stock movement |
| `purchase_order` | `PurchaseOrder` | Vendor orders, pending or delivered |
| `app_user` | `User` | Sign-in accounts |

Database constraints:

- `item`: `current_stock >= 0`, `weight >= 0`, `moving_average_cost >= 0`
- `bom_component`: `quantity > 0`, `scrap_percentage >= 0`, one row per raw material per BOM
- `bill_of_materials`: one row per finished good and version
- `production_log`, `daily_core_box_dispatch`, `purchase_order`: `quantity > 0`

Foreign keys follow the same rules as before the rewrite. Deleting an item, employee or contact that history still points
to fails with a restrict error, and the app marks the record inactive instead. Deleting a company deletes its dispatches.

## 6. The ledger

`InventoryLedger` rows record `transaction_type` (`In`, `Out`, `Manufactured`), the signed `quantity_changed`, unit cost,
selling price, total cost, contact, a reference id and a narration.

Immutability is enforced in `app/models/ledger.py`:

- `before_update` and `before_delete` mapper events raise `ImmutableLedgerError` for ORM updates and deletes.
- A session `do_orm_execute` hook raises the same error for bulk `update(InventoryLedger)` and
  `delete(InventoryLedger)` statements.

### Purchase (`process_purchase_order`)

Locks the item, adds the quantity and recalculates the moving weighted-average cost:

$$\text{WAC}_{\text{new}} = \frac{\text{Stock}_{\text{old}} \times \text{Cost}_{\text{old}} + \text{Qty} \times \text{Price}}{\text{Stock}_{\text{old}} + \text{Qty}}$$

### Manufacturing (`process_manufacturing_order`)

1. Finds the active BOM for the finished good.
2. Works out the gross requirement for each component:
   $\text{Component Qty} \times \text{Build Qty} \times (1 + \text{Scrap \%} / 100)$.
3. Locks the raw materials in ascending id order, so two builds can't deadlock.
4. Raises `InsufficientStockError` if any material is short; the savepoint rolls everything back.
5. Deducts raw materials (`Out` rows), adds the finished goods at the combined material cost (`Manufactured` row).
6. If an employee is given, records a `ProductionLog` (whole units only).

### Sale (`process_sales_order`)

Locks the item, checks stock, deducts it and records an `Out` row with the selling price. Revenue is
`quantity × selling price`; cost of goods sold is `quantity × moving average cost` at the time of sale.

## 7. Dashboard

`get_financial_metrics(start_date, end_date)` sums sales rows in the ledger (whole local days when dates are given):

- Revenue: Σ quantity × selling price
- Cost of goods sold: Σ total cost of sales rows
- Gross profit: revenue − cost of goods sold
- Inventory value: Σ current stock × moving average cost over **active** items

`get_monthly_trend(months=6)` returns revenue and cost of goods sold per local calendar month for the chart.

## 8. Pages

| Route | Template | Purpose |
| --- | --- | --- |
| `/`, `/inventory/`, `/add-inventory/` | `inventory/index.html` | Products and stock: add, edit, remove stock, delete, create products |
| `/employees/` | `employees/list.html` | Workers, today's and this month's output, single and bulk logging |
| `/employees/{id}/{month}/` | `employees/detail.html` | Day-by-day breakdown for one worker and month |
| `/vendor-orders/` | `vendor_orders/list.html` | Vendor orders: add, edit, deliver, remove; filters |
| `/daily-core-box/` | `daily_core_box/list.html` | Companies and today's dispatches |
| `/daily-core-box/company/{id}/` | `daily_core_box/detail.html` | One company's dispatches, 50 per page |
| `/daily-core-box/company/{id}/export/` | (Excel file) | Dispatches and summary sheets |
| `/daily-core-box/entry/{id}/image/` | (image) | A dispatch's attached image |
| `/dashboard/` | `dashboard/home.html` | Finance dashboard |
| `/login/`, `/logout/` | `auth/login.html` | Sign in and sign out |
| `/admin/` | SQLAdmin | Record management for superusers |
| `/healthz` | | Health check for the host |

Forms post back to the page they're on with an `action` field; handlers redirect (303) after every post so a refresh
never re-submits.

## 9. Security

- **Sign-in.** Every page except `/login/` and `/healthz` requires a signed-in user. Passwords are PBKDF2-SHA256 with a
  random salt (600,000 iterations). The session stores the user id and a fingerprint of the password hash, so changing
  a password signs out other sessions.
- **Session cookie.** Signed with `SECRET_KEY`, `HttpOnly`, `SameSite=Lax`, `Secure` in production, 30 days.
- **CSRF.** Each session has a random token that every form must send back (`csrf_token`). Requests whose `Origin` or
  `Sec-Fetch-Site` shows another site are rejected before they reach a handler.
- **Open redirects.** The `next` parameter after sign-in only accepts paths on this site.
- **Headers.** `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cross-Origin-Opener-Policy`; HSTS
  and an HTTPS redirect in production.
- **Uploads.** Images are checked by their file signature and limited to 5 MB, then served with
  `Content-Security-Policy: default-src 'none'; sandbox` and `nosniff`.
- **Excel export.** Cell values starting with `=`, `+`, `-` or `@` are prefixed so spreadsheets don't run them as formulas.
- **Input.** Every number, id, date and text field is parsed defensively: bad input produces a message, never a server
  error, and text is clipped to the column length.

## 10. Tests

`pytest` runs about 150 tests against a temporary SQLite database. They cover every page and form action, the ledger
services and immutability, dashboard maths, the Excel export, uploads, sign-in, CSRF and cross-site checks, admin
access, malformed input and per-page query budgets.

## 11. Change log

| Release | Change |
| --- | --- |
| v1.0–v2.1 | Django foundation: ledger, multi-weight items, workforce logging, vendor orders, daily dispatches, dashboard |
| v3.0 | Rewritten on FastAPI, SQLAlchemy and Jinja2 with the same pages; own sign-in page and SQLAdmin replace Django auth and admin; Alembic replaces Django migrations; plain CSS replaces the Tailwind and Node build |
