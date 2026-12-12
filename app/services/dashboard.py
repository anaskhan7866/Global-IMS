"""Revenue, cost of goods sold, gross profit and stock valuation for the Finance page."""

import datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import local_day_bounds, localdate, localtime
from app.models import InventoryLedger, Item, TransactionType

CENTS = Decimal('0.01')


def _sales_filter():
    """Commercial sales: outward entries with a selling price or a client attached."""
    return (
        InventoryLedger.transaction_type == TransactionType.OUT,
        or_(InventoryLedger.selling_price > 0, InventoryLedger.contact_id.is_not(None)),
    )


def _to_money(value) -> Decimal:
    return Decimal('0.00') if value is None else Decimal(str(value)).quantize(CENTS)


def _bound(value, *, end: bool):
    """Dates mean whole local days; datetimes are exact instants."""
    if isinstance(value, datetime.datetime):
        return value
    lo, hi = local_day_bounds(value, value)
    return hi if end else lo


def get_financial_metrics(db: Session, start_date=None, end_date=None) -> dict[str, Decimal]:
    """Revenue, COGS, gross profit for a date window, plus the current stock valuation."""
    revenue_expr = func.sum(func.abs(InventoryLedger.quantity_changed) * InventoryLedger.selling_price)
    cogs_expr = func.sum(func.abs(InventoryLedger.quantity_changed) * InventoryLedger.unit_cost)
    stmt = select(revenue_expr, cogs_expr).where(*_sales_filter())

    if start_date is not None:
        stmt = stmt.where(InventoryLedger.timestamp >= _bound(start_date, end=False))
    if end_date is not None:
        if isinstance(end_date, datetime.datetime):
            stmt = stmt.where(InventoryLedger.timestamp <= end_date)
        else:
            stmt = stmt.where(InventoryLedger.timestamp < _bound(end_date, end=True))

    revenue, cogs = db.execute(stmt).one()
    total_revenue = _to_money(revenue)
    total_cogs = _to_money(cogs)

    inventory_value = db.scalar(
        select(func.sum(Item.current_stock * Item.moving_average_cost)).where(Item.is_active.is_(True))
    )

    return {
        'total_revenue': total_revenue,
        'total_cogs': total_cogs,
        'gross_profit': (total_revenue - total_cogs).quantize(CENTS),
        'total_inventory_value': _to_money(inventory_value),
    }


def get_monthly_trend(db: Session, months: int = 6, today: datetime.date | None = None) -> dict[str, list]:
    """
    Revenue and COGS for each of the trailing `months` calendar months (oldest first).
    Months without sales are zero. Grouped by local calendar month.
    """
    today = today or localdate()
    month_starts = []
    year, month = today.year, today.month
    for _ in range(months):
        month_starts.append(datetime.date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    month_starts.reverse()

    lo, hi = local_day_bounds(month_starts[0], today)
    rows = db.execute(
        select(InventoryLedger.timestamp, InventoryLedger.quantity_changed,
               InventoryLedger.selling_price, InventoryLedger.unit_cost)
        .where(*_sales_filter(), InventoryLedger.timestamp >= lo, InventoryLedger.timestamp < hi)
    ).all()

    totals: dict[tuple[int, int], list[Decimal]] = {}
    for ts, qty, price, cost in rows:
        local = localtime(ts)
        bucket = totals.setdefault((local.year, local.month), [Decimal('0'), Decimal('0')])
        qty = abs(Decimal(str(qty)))
        bucket[0] += qty * Decimal(str(price))
        bucket[1] += qty * Decimal(str(cost))

    labels, revenue, cogs = [], [], []
    for start in month_starts:
        rev, cost = totals.get((start.year, start.month), [Decimal('0'), Decimal('0')])
        labels.append(start.strftime('%b %Y'))
        revenue.append(float(rev.quantize(CENTS)))
        cogs.append(float(cost.quantize(CENTS)))
    return {'labels': labels, 'revenue': revenue, 'cogs': cogs}
