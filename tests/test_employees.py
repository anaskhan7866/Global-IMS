"""Employee list and per-employee daily production logs."""

import datetime

import pytest
from sqlalchemy import func, select

from app.core.database import localdate
from app.models import Employee, Item, ProductionLog
from tests import factories as f


@pytest.fixture
def plant(db):
    item = f.item(db, 'Test GI Core Box', stock='20', cost='50')
    emp1 = f.employee(db, 'John', 'Doe')
    emp2 = f.employee(db, 'Jane', 'Smith')
    inactive = f.employee(db, 'Bob', 'Inactive', active=False)
    f.log(db, emp1, item, 15)
    f.log(db, emp1, item, 10)
    f.log(db, emp2, item, 8)
    return {'item': item, 'emp1': emp1, 'emp2': emp2, 'inactive': inactive, 'today': localdate()}


def detail_url(emp, month):
    return f'/employees/{emp.id}/{month}/'


def logs_for(db, emp, **filters):
    db.rollback()
    stmt = select(ProductionLog).where(ProductionLog.employee_id == emp.id)
    for key, value in filters.items():
        stmt = stmt.where(getattr(ProductionLog, key) == value)
    return list(db.scalars(stmt.order_by(ProductionLog.id)))


def test_employee_list_annotations(web, plant):
    employees = {e.id: e for e in web.get('/employees/').context['employees']}
    assert plant['inactive'].id not in employees
    assert len(employees) == 2
    assert employees[plant['emp1'].id].total_boxes == 25
    assert employees[plant['emp1'].id].production_count == 2
    assert employees[plant['emp2'].id].total_boxes == 8
    assert employees[plant['emp2'].id].production_count == 1


def test_employee_detail_daily_breakdown(web, db, plant):
    emp1, today = plant['emp1'], plant['today']
    ctx = web.get(detail_url(emp1, today.month)).context
    assert ctx['daily_breakdown'] == [{'production_date': today, 'quantity__sum': 25}]
    assert (ctx['total_month_units'], ctx['active_days'], ctx['daily_average']) == (25, 1, 25.0)

    yesterday = today - datetime.timedelta(days=1)
    f.log(db, emp1, plant['item'], 15, day=yesterday)
    ctx = web.get(detail_url(emp1, yesterday.month) + (f'?year={yesterday.year}')).context
    if yesterday.month == today.month:
        assert (ctx['total_month_units'], ctx['active_days'], ctx['daily_average']) == (40, 2, 20.0)


def test_url_names_resolve(plant):
    from app.web import url_path
    emp1 = plant['emp1']
    assert url_path('employee-list') == '/employees/'
    assert url_path('employee-detail', pk=emp1.id, month=5) == f'/employees/{emp1.id}/5/'
    assert url_path('vendor-order-list') == '/vendor-orders/'
    assert url_path('add-inventory') == '/add-inventory/'


def test_employee_list_page_and_actions(web, db, plant):
    page = web.get('/employees/')
    assert page.status_code == 200
    assert page.template.name == 'employees/list.html'
    assert 'John Doe' in page.text
    assert 'Current Month Production' in page.text

    assert web.post('/employees/', {'action': 'add_employee', 'first_name': 'Alex', 'last_name': 'Turner',
                                    'is_active': 'on'}).status_code == 303
    alex = db.scalars(select(Employee).where(Employee.first_name == 'Alex')).one()
    assert alex.is_active

    # Jane has production logs, so "delete" deactivates her instead.
    assert web.post('/employees/', {'action': 'deactivate', 'employee_id': plant['emp2'].id}).status_code == 303
    db.rollback()
    assert db.get(Employee, plant['emp2'].id).is_active is False


def test_streamlined_employee_table(web, db, plant):
    page = web.get('/employees/').text
    for text in ('Name of Employee', 'Boxes', 'Current Month Boxes', 'Daily Log', 'Delete', 'openDeleteEmployeeModal'):
        assert text in page
    for text in ("Today's Manufactured Boxes", 'Active Operators', 'End-of-Day Batch Sheet'):
        assert text not in page

    before = len(logs_for(db, plant['emp1']))
    web.post('/employees/', {'action': 'log_production', 'employee_id': plant['emp1'].id, 'quantity': '12',
                             'item_id': plant['item'].id})
    assert len(logs_for(db, plant['emp1'])) == before + 1

    worker_id = f.employee(db, 'ToDelete', 'Worker').id
    assert web.post('/employees/', {'action': 'delete', 'employee_id': worker_id}).status_code == 303
    db.rollback()
    assert db.get(Employee, worker_id) is None  # no logs, so really deleted


def test_employee_detail_template(web, plant):
    page = web.get(detail_url(plant['emp1'], plant['today'].month))
    assert page.template.name == 'employees/detail.html'
    for text in ('John Doe', 'Daily Production Breakdown', 'Test GI Core Box'):
        assert text in page.text


def test_single_and_multiple_box_type_days(web, db, plant):
    emp1, core, today = plant['emp1'], plant['item'], plant['today']
    polish = f.item(db, 'Polish Box', weight='2.1')
    plastic = f.item(db, 'Plastic Box', weight='1.5')
    db.query(ProductionLog).filter(ProductionLog.employee_id == emp1.id).delete()
    db.commit()
    f.log(db, emp1, core, 50)
    f.log(db, emp1, polish, 10)
    f.log(db, emp1, plastic, 10)
    two_days_ago = today - datetime.timedelta(days=2)
    f.log(db, emp1, core, 40, day=two_days_ago)

    page = web.get(detail_url(emp1, today.month)).text
    assert '70' in page and '3 different box types' in page and 'Polish Box' in page and 'Plastic Box' in page
    if two_days_ago.month == today.month:
        assert '40' in page and 'Single box type' in page

    res = web.post(detail_url(emp1, today.month), {'action': 'log_production', 'quantity': '15', 'item_id': polish.id,
                                                   'production_date': today.isoformat()})
    assert res.status_code == 303
    assert len(logs_for(db, emp1, item_id=polish.id)) == 2


def test_manual_box_type_entry(web, db, plant):
    for url in ('/employees/', detail_url(plant['emp1'], plant['today'].month)):
        page = web.get(url).text
        assert 'name="box_name"' in page
        assert '<select name="item_id"' not in page

    web.post('/employees/', {'action': 'log_production', 'employee_id': plant['emp1'].id,
                             'box_name': 'Manual Diamond Box', 'quantity': '28'})
    diamond = db.scalars(select(Item).where(Item.name == 'Manual Diamond Box')).one()
    assert [log.quantity for log in logs_for(db, plant['emp1'], item_id=diamond.id)] == [28]


def test_delete_specific_date(web, db, plant):
    emp1, today = plant['emp1'], plant['today']
    alpha, beta = f.item(db, 'Alpha Box'), f.item(db, 'Beta Box')
    target, other = today - datetime.timedelta(days=2), today - datetime.timedelta(days=5)
    t1, t2 = f.log(db, emp1, alpha, 30, day=target).id, f.log(db, emp1, beta, 15, day=target).id
    kept = f.log(db, emp1, alpha, 50, day=other).id

    url = detail_url(emp1, target.month) + f'?year={target.year}'
    page = web.get(url).text
    assert 'Delete Date' in page
    assert 'name="action" value="delete_date"' in page
    assert f'value="{target.isoformat()}"' in page

    res = web.post(detail_url(emp1, target.month), {'action': 'delete_date', 'production_date': target.isoformat(),
                                                    'year': str(target.year)})
    assert res.status_code == 303
    remaining = {log.id for log in logs_for(db, emp1)}
    assert t1 not in remaining and t2 not in remaining and kept in remaining

    today_log = f.log(db, emp1, alpha, 10).id
    web.post('/employees/', {'action': 'delete_date', 'employee_id': emp1.id, 'production_date': today.isoformat()})
    assert today_log not in {log.id for log in logs_for(db, emp1)}


def test_logging_without_weight_input(web, db, plant):
    emp1, today = plant['emp1'], plant['today']
    page = web.get('/employees/').text
    assert 'placeholder="Weight (kg)"' not in page and 'row-weight-input' not in page and 'name="weight"' not in page

    web.post('/employees/', {'action': 'log_production', 'employee_id': emp1.id,
                             'box_name': 'Reinforced Heavy Box', 'quantity': '24'})
    heavy = db.scalars(select(Item).where(Item.name == 'Reinforced Heavy Box')).one()
    assert [log.quantity for log in logs_for(db, emp1, item_id=heavy.id)] == [24]

    detail = web.get(detail_url(emp1, today.month)).text
    assert 'id="modal_weight"' not in detail and 'name="weight"' not in detail

    web.post(detail_url(emp1, today.month), {'action': 'log_production', 'box_name': 'Precision Die Box',
                                             'quantity': '15', 'production_date': today.isoformat()})
    die = db.scalars(select(Item).where(Item.name == 'Precision Die Box')).one()
    assert [log.quantity for log in logs_for(db, emp1, item_id=die.id)] == [15]


def test_log_today_boxes_updates_totals(web, db, plant):
    emp1, item, today = plant['emp1'], plant['item'], plant['today']
    before = len(logs_for(db, emp1, production_date=today))
    web.post('/employees/', {'action': 'log_production', 'employee_id': emp1.id, 'quantity': '42', 'item_id': item.id})
    logs = logs_for(db, emp1, production_date=today)
    assert len(logs) == before + 1
    assert (logs[-1].quantity, logs[-1].item_id) == (42, item.id)
    assert '67' in web.get('/employees/').text  # 25 + 42


def test_bulk_log_today_boxes(web, db, plant):
    emp1, emp2, today = plant['emp1'], plant['emp2'], plant['today']
    res = web.post('/employees/', {'action': 'bulk_log_production', 'item_id': plant['item'].id,
                                   f'boxes_{emp1.id}': '18', f'boxes_{emp2.id}': '35'})
    assert res.status_code == 303
    assert logs_for(db, emp1, quantity=18, production_date=today)
    assert logs_for(db, emp2, quantity=35, production_date=today)


def test_today_boxes_reset_on_new_day(web, db, plant):
    worker = f.employee(db, 'DayWorker', 'Test')
    today = plant['today']
    yesterday = today - datetime.timedelta(days=1)
    f.log(db, worker, plant['item'], 20, day=yesterday)

    def state():
        return {e.id: e for e in web.get('/employees/').context['employees']}[worker.id]

    assert state().today_boxes == 0
    if yesterday.month == today.month:
        assert state().total_boxes == 20
    assert '(20 today)' not in web.get('/employees/').text

    web.post('/employees/', {'action': 'log_production', 'employee_id': worker.id, 'quantity': '15',
                             'box_name': 'Test GI Core Box'})
    assert state().today_boxes == 15
    if yesterday.month == today.month:
        assert state().total_boxes == 35
    assert '(15 today)' in web.get('/employees/').text


def test_month_query_param_overrides_path_month(web, db, plant):
    emp1, today = plant['emp1'], plant['today']
    other_month = 1 if today.month != 1 else 2
    ctx = web.get(f'/employees/{emp1.id}/{today.month}/?month={other_month}').context
    assert ctx['selected_month'] == other_month


def test_out_of_range_month_and_year_fall_back(web, plant):
    today = plant['today']
    res = web.get(f"/employees/{plant['emp1'].id}/{today.month}/?year=99999&month=77")
    assert res.status_code == 200
    assert (res.context['selected_month'], res.context['selected_year']) == (today.month, today.year)
    assert web.get(f"/employees/{plant['emp1'].id}/").status_code == 200


def test_unknown_employee_is_404(web, plant):
    assert web.get('/employees/999999/1/').status_code == 404
    assert web.post('/employees/', {'action': 'log_production', 'employee_id': 'abc', 'quantity': '5'}).status_code == 404


def test_total_count_query(db, plant):
    assert db.scalar(select(func.count(Employee.id))) == 3
