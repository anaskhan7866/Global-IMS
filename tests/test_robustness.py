"""
Malformed input must give a message, redirect or 404, never a server error; pages stay
fast (few queries) and load the local stylesheet.
"""

from decimal import Decimal

import pytest
from sqlalchemy import event, func, select

from app.core.config import APP_DIR
from app.core.database import engine
from app.models import Company, Contact, ContactType, DailyCoreBoxDispatch, Employee, Item, ProductionLog, PurchaseOrder
from tests import factories as f

BAD_NUMBERS = ['abc', 'NaN', 'Infinity', '-Infinity', '1e400', '99999999999999999999', '', ' ', '१२']


@pytest.fixture
def base(db):
    return {'item': f.item(db, 'Robust Box', stock='5'), 'employee': f.employee(db, 'Ravi', 'Kumar'),
            'company': f.company(db, 'Robust Co')}


def test_add_inventory_rejects_bad_numbers(web, db, base):
    item_id = base['item'].id
    for bad in BAD_NUMBERS:
        for payload in (
            {'name': 'Robust Box', 'quantity': bad},
            {'name': 'Robust Box', 'quantity': '1', 'weight': bad},
            {'name': 'Robust Box', 'quantity': '1', 'unit_cost': bad},
            {'action': 'remove_stock', 'item_id': item_id, 'quantity': bad},
            {'action': 'remove_stock', 'name': 'Robust Box', 'weight': bad, 'quantity': '1'},
            {'action': 'edit_product', 'item_id': item_id, 'name': 'Robust Box', 'quantity': bad},
            {'action': 'edit_product', 'item_id': item_id, 'name': 'Robust Box', 'quantity': '5', 'weight': bad},
        ):
            assert web.post('/add-inventory/', payload).status_code == 303, payload
    db.rollback()
    for item in db.scalars(select(Item)):
        assert Decimal(item.current_stock).is_finite() and Decimal(item.weight).is_finite()


def test_quantity_bounds_on_other_forms(web, db, base):
    emp_id = base['employee'].id
    invalid = [b for b in BAD_NUMBERS if b != '१२'] + ['9' * 30, '0', '-5', '1.5']
    for bad in invalid:
        assert web.post('/employees/', {'action': 'log_production', 'employee_id': emp_id, 'quantity': bad}).status_code == 303
        assert web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'V Co', 'box_name': 'Robust Box',
                                            'quantity': bad}).status_code == 303
        assert web.post('/daily-core-box/', {'action': 'add_entry', 'company_name': 'Robust Co', 'box_type': 'X',
                                             'quantity': bad}).status_code == 303
    db.rollback()
    for model in (ProductionLog, PurchaseOrder, DailyCoreBoxDispatch):
        assert db.scalar(select(func.count(model.id))) == 0
    assert db.scalar(select(func.count(Contact.id)).where(Contact.company_name == 'V Co')) == 0

    for bad_weight in ['abc', 'NaN', 'Infinity', '-3']:
        assert web.post('/employees/', {'action': 'log_production', 'employee_id': emp_id, 'box_name': 'Brand New Box',
                                        'quantity': '2', 'weight': bad_weight}).status_code == 303
    db.rollback()
    assert db.scalar(select(func.count(ProductionLog.id))) == 4


def test_non_numeric_ids_do_not_crash(web, base):
    company_url = f"/daily-core-box/company/{base['company'].id}/"
    for bad in ['abc', '1; DROP TABLE x', '-1', '0', '9' * 40, '1.5', '']:
        cases = [
            ('/employees/', {'action': 'log_production', 'employee_id': bad, 'quantity': '1'}, (303, 404)),
            ('/employees/', {'action': 'delete', 'employee_id': bad}, (404,)),
            ('/employees/', {'action': 'bulk_log_production', 'item_id': bad, f'boxes_{bad}': '3'}, (303,)),
            ('/vendor-orders/', {'action': 'edit_order', 'order_id': bad, 'quantity': '1'}, (303,)),
            ('/vendor-orders/', {'action': 'remove_order', 'order_id': bad}, (404,)),
            ('/vendor-orders/', {'action': 'add_order', 'vendor_id': bad, 'item_id': bad, 'company_name': 'Z',
                                 'box_name': 'Robust Box', 'quantity': '1'}, (303,)),
            ('/add-inventory/', {'action': 'edit_product', 'item_id': bad, 'name': 'n', 'quantity': '1'}, (303,)),
            ('/add-inventory/', {'action': 'delete_product', 'item_id': bad}, (303,)),
            ('/add-inventory/', {'name': 'Robust Box', 'quantity': '1', 'item_id': bad, 'vendor_id': bad}, (303,)),
            ('/daily-core-box/', {'action': 'delete_company', 'company_id': bad}, (303,)),
            ('/daily-core-box/', {'action': 'add_entry', 'company_id': bad, 'company_name': 'Robust Co', 'box_type': 'X',
                                  'quantity': '1'}, (303,)),
            (company_url, {'action': 'edit_entry', 'entry_id': bad, 'box_type': 'X', 'quantity': '1'}, (404,)),
            (company_url, {'action': 'delete_entry', 'entry_id': bad}, (404,)),
        ]
        for url, payload, allowed in cases:
            assert web.post(url, payload).status_code in allowed, (url, payload)


def test_bad_path_ids_are_404(web):
    for url in ('/employees/abc/', '/employees/1/xyz/', '/daily-core-box/company/abc/', '/daily-core-box/company/999/',
                '/daily-core-box/entry/abc/image/', '/employees/' + '9' * 30 + '/'):
        assert web.get(url).status_code == 404, url


def test_employee_detail_out_of_range_params(web, base):
    url = f"/employees/{base['employee'].id}/"
    for params in ({'year': '0'}, {'year': '99999'}, {'year': '-5'}, {'year': 'abc'}, {'month': '13'}, {'month': '0'},
                   {'month': 'x', 'year': '10000'}):
        assert web.get(url, params=params).status_code == 200, params


def test_overlong_text_is_clipped(web, db, base):
    long_text = 'A' * 600
    assert web.post('/daily-core-box/', {'action': 'add_company', 'company_name': long_text}).status_code == 303
    assert web.post('/employees/', {'action': 'add_employee', 'first_name': long_text, 'last_name': long_text}).status_code == 303
    db.rollback()
    assert db.scalars(select(Company).where(Company.name == 'A' * 255)).first()
    assert db.scalars(select(Employee).where(Employee.first_name == 'A' * 100)).first()


def test_pages_use_local_css_and_no_css_cdns(web, base):
    css = APP_DIR / 'static' / 'css' / 'app.css'
    assert css.exists() and css.stat().st_size > 1000
    for url in ('/add-inventory/', '/employees/', '/vendor-orders/', '/daily-core-box/', '/dashboard/'):
        html = web.get(url).text
        assert '/static/css/app.css?v=' in html, url
        for banned in ('cdn.tailwindcss.com', 'fonts.googleapis.com', 'backdrop-blur'):
            assert banned not in html, (url, banned)


def test_static_files_are_cached_by_version(web):
    versioned = web.get('/static/css/app.css?v=abc')
    assert versioned.status_code == 200
    assert 'immutable' in versioned.headers['cache-control']
    assert web.get('/static/css/app.css').headers['cache-control'] == 'no-cache'


def test_theme_switch_on_every_page(web, base):
    for url in ('/', '/employees/', '/vendor-orders/', '/daily-core-box/', f"/daily-core-box/company/{base['company'].id}/",
                '/dashboard/'):
        html = web.get(url).text
        assert 'data-theme-toggle' in html and 'function toggleTheme()' in html, url
        head = html.split('</head>')[0]
        assert head.index("setAttribute('data-theme'") < head.index('css/app.css'), url


def test_page_query_counts_stay_low(web, db, base):
    emp, company = base['employee'], base['company']
    for i in range(15):
        item = f.item(db, f'Box {i}')
        f.log(db, emp, item, i + 1)
        f.dispatch(db, company, f'Box {i}', i + 1, item_id=item.id)
    vendor = f.contact(db, 'Q Vendor', type=ContactType.VENDOR)
    for i in range(5):
        f.order(db, vendor, item, i + 1, f.days_ahead(i))

    budgets = {  # each includes 1 query for the signed-in user
        '/add-inventory/': 3,
        '/employees/': 3,
        f'/employees/{emp.id}/': 4,
        '/daily-core-box/': 5,
        f'/daily-core-box/company/{company.id}/': 4,
        '/vendor-orders/': 8,
    }
    for url, budget in budgets.items():
        statements = []

        def count(conn, cursor, statement, *args, statements=statements):
            if not statement.lstrip().upper().startswith(('BEGIN', 'COMMIT', 'ROLLBACK', 'SAVEPOINT', 'RELEASE', 'PRAGMA')):
                statements.append(statement)

        event.listen(engine, 'before_cursor_execute', count)
        try:
            assert web.get(url).status_code == 200
        finally:
            event.remove(engine, 'before_cursor_execute', count)
        assert len(statements) <= budget, f"{url}: {len(statements)} queries\n" + '\n'.join(s[:110] for s in statements)
