"""Finance dashboard: revenue, COGS, profit, stock valuation and the monthly chart."""

import datetime
from decimal import Decimal

import pytest

from app.core.database import localdate, utcnow
from app.models import ContactType, ItemType
from app.services.dashboard import get_financial_metrics, get_monthly_trend
from app.services.ledger import process_sales_order
from tests import factories as f


@pytest.fixture
def client_contact(db):
    return f.contact(db, 'Metro Infra Corp', type=ContactType.CLIENT)


def test_empty_database_is_all_zero(db):
    metrics = get_financial_metrics(db)
    for key in ('total_revenue', 'total_cogs', 'gross_profit', 'total_inventory_value'):
        assert metrics[key] == Decimal('0.00')


def test_inventory_valuation(db):
    f.item(db, 'Aluminum Ingot', type=ItemType.RAW_MATERIAL, stock='100', cost='4.5')
    f.item(db, 'Solar Mounting Panel', stock='20', cost='35')
    f.item(db, 'Retired Box', stock='5', cost='100', active=False)
    assert get_financial_metrics(db)['total_inventory_value'] == Decimal('1150.00')


def test_sales_metrics_and_trend(db, client_contact):
    panel = f.item(db, 'Heavy-Duty Panel', stock='50', cost='60')
    process_sales_order(db, client_contact, panel, Decimal('10'), Decimal('150'), reference_id='SO-FIN-01')
    db.commit()
    metrics = get_financial_metrics(db)
    assert metrics['total_revenue'] == Decimal('1500.00')
    assert metrics['total_cogs'] == Decimal('600.00')
    assert metrics['gross_profit'] == Decimal('900.00')
    assert metrics['total_inventory_value'] == Decimal('2400.00')

    trend = get_monthly_trend(db, months=6)
    assert len(trend['labels']) == 6
    assert trend['labels'][-1] == localdate().strftime('%b %Y')
    assert trend['revenue'] == [0.0] * 5 + [1500.0]
    assert trend['cogs'] == [0.0] * 5 + [600.0]


def test_trend_spans_year_boundary(db):
    trend = get_monthly_trend(db, months=6, today=datetime.date(2026, 2, 15))
    assert trend['labels'] == ['Sep 2025', 'Oct 2025', 'Nov 2025', 'Dec 2025', 'Jan 2026', 'Feb 2026']
    assert trend['revenue'] == [0.0] * 6 and trend['cogs'] == [0.0] * 6


def test_date_range_filtering(db, client_contact):
    gear = f.item(db, 'Helical Gear', stock='100', cost='20')
    process_sales_order(db, client_contact, gear, Decimal('5'), Decimal('50'), reference_id='SO-PAST',
                        timestamp=utcnow() - datetime.timedelta(days=30))
    process_sales_order(db, client_contact, gear, Decimal('10'), Decimal('50'), reference_id='SO-RECENT')
    db.commit()
    metrics = get_financial_metrics(db, start_date=localdate() - datetime.timedelta(days=7), end_date=localdate())
    assert metrics['total_revenue'] == Decimal('500.00')
    assert metrics['total_cogs'] == Decimal('200.00')
    assert metrics['gross_profit'] == Decimal('300.00')


@pytest.fixture
def stocked(db):
    f.item(db, 'Precision Bolt M4', type=ItemType.RAW_MATERIAL, stock='4', cost='0.85')
    f.item(db, 'Standard Junction Box', stock='50', cost='22')
    f.item(db, 'Deleted Legacy Box', stock='5', cost='100', active=False)


def test_dashboard_requires_sign_in(anon):
    res = anon.get('/dashboard/', follow_redirects=False)
    assert res.status_code == 303 and res.headers['location'].startswith('/login/')


def test_dashboard_page(web, stocked):
    res = web.get('/dashboard/')
    assert res.status_code == 200
    assert res.template.name == 'dashboard/home.html'
    ctx = res.context
    for key in ('financial_metrics', 'total_revenue', 'total_cogs', 'gross_profit', 'total_inventory_value'):
        assert key in ctx
    assert 'low_stock_alerts' not in ctx
    assert len(ctx['sales_trend']['labels']) == 6
    assert ctx['total_inventory_value'] == Decimal('1103.40')  # inactive items are left out

    html = res.text
    for text in ('Global-IMS', 'salesChart', 'sales-trend-data', 'chart.js@4.4.9/dist/chart.umd.js',
                 'integrity="sha384-', '₹', 'INR'):
        assert text in html
    for text in ('[12500, 15800', 'USD', 'Low Stock Replenishment Alerts', 'Deleted Legacy Box'):
        assert text not in html


def test_finance_nav_link(web):
    html = web.get('/').text
    assert 'href="/dashboard/"' in html and '>Finance<' in html
