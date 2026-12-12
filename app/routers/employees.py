"""Employees: workforce list with today's / this month's output, and per-employee daily logs."""

import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import and_, case, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app import web
from app.core.database import get_db, localdate
from app.models import Employee, Item, ProductionLog
from app.services.catalog import backfill_zero_weight, get_loggable_items, get_or_resolve_production_item
from app.forms import clean_text, form_str, form_text, parse_iso_date, to_pk, to_quantity
from app.web import current_user, render

router = APIRouter(dependencies=[Depends(current_user)])


def month_bounds(year: int, month: int) -> tuple[datetime.date, datetime.date]:
    start = datetime.date(year, month, 1)
    end = datetime.date(year + 1, 1, 1) if month == 12 else datetime.date(year, month + 1, 1)
    return start, end


def get_employee_or_404(db: Session, pk) -> Employee:
    pk = to_pk(pk)
    emp = db.get(Employee, pk) if pk else None
    if emp is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return emp


def delete_or_deactivate_employee(db: Session, emp: Employee) -> None:
    """Delete an employee; if production logs reference them, deactivate instead."""
    try:
        with db.begin_nested():
            db.delete(emp)
            db.flush()
    except IntegrityError:
        emp.is_active = False


# ---------------------------------------------------------------------------
# Employee list
# ---------------------------------------------------------------------------
@router.get('/employees/', name='employee-list')
def employee_list(request: Request, db: Session = Depends(get_db)):
    today = localdate()
    lo, hi = month_bounds(today.year, today.month)
    in_month = and_(ProductionLog.production_date >= lo, ProductionLog.production_date < hi)
    total_boxes = func.coalesce(func.sum(case((in_month, ProductionLog.quantity), else_=0)), 0)
    today_boxes = func.coalesce(func.sum(case((ProductionLog.production_date == today, ProductionLog.quantity), else_=0)), 0)
    production_count = func.count(case((in_month, ProductionLog.id)))

    rows = db.execute(
        select(Employee, total_boxes, today_boxes, production_count)
        .outerjoin(ProductionLog, ProductionLog.employee_id == Employee.id)
        .where(Employee.is_active.is_(True))
        .group_by(Employee.id)
        .order_by(today_boxes.desc(), total_boxes.desc(), Employee.last_name, Employee.first_name)
    ).all()
    employees = []
    for emp, total, today_total, count in rows:
        emp.total_boxes = int(total or 0)
        emp.today_boxes = int(today_total or 0)
        emp.production_count = int(count or 0)
        employees.append(emp)

    finished_goods = get_loggable_items(db)
    return render(request, 'employees/list.html', {
        'employees': employees,
        'current_month': today.month,
        'current_year': today.year,
        'today': today,
        'today_str': today.strftime('%A, %b %d, %Y'),
        'current_month_name': today.strftime('%B %Y'),
        'finished_goods': finished_goods,
        'default_item': finished_goods[0] if finished_goods else None,
        'total_today_boxes': sum(e.today_boxes for e in employees),
    })


@router.post('/employees/')
def employee_list_action(request: Request, form: FormData = Depends(web.checked_form), db: Session = Depends(get_db)):
    action = form_str(form, 'action')
    back = web.redirect_to('employee-list')

    if action == 'add_employee':
        first_name = clean_text(form.get('first_name'), 100)
        last_name = clean_text(form.get('last_name'), 100)
        if not first_name or not last_name:
            web.error(request, "First Name and Last Name are required.")
            return back
        emp = Employee(first_name=first_name, last_name=last_name,
                       is_active=form_str(form, 'is_active') in ('true', 'on', '1'))
        db.add(emp)
        db.commit()
        web.success(request, f"Employee '{emp.full_name}' was registered successfully.")
        return back

    if action == 'log_production':
        emp = get_employee_or_404(db, to_pk(form.get('employee_id')))
        try:
            quantity = to_quantity(form.get('quantity'))
        except ValueError:
            web.error(request, f"Please enter a valid positive number of boxes for {emp.full_name}.")
            return back
        raw_weight = form_str(form, 'weight')
        item = get_or_resolve_production_item(
            db, item_id=form.get('item_id'), item_name=form_text(form, 'box_name', 'name', 'item_name'), weight=raw_weight,
        )
        backfill_zero_weight(item, raw_weight)
        target_date = parse_iso_date(form_text(form, 'production_date', 'date'), default=localdate())
        db.add(ProductionLog(employee=emp, item=item, quantity=quantity, production_date=target_date))
        db.commit()
        web.success(request, f"Saved {quantity} boxes of '{item.name}' for {emp.full_name} today!")
        return back

    if action == 'bulk_log_production':
        item = get_or_resolve_production_item(db, form.get('item_id'))
        logged, total = 0, 0
        for key, value in form.multi_items():
            if not key.startswith('boxes_') or not isinstance(value, str) or not value.strip():
                continue
            emp_id = to_pk(key.removeprefix('boxes_'))
            try:
                qty = to_quantity(value)
            except ValueError:
                continue
            emp = db.get(Employee, emp_id) if emp_id else None
            if emp and emp.is_active:
                db.add(ProductionLog(employee=emp, item=item, quantity=qty, production_date=localdate()))
                logged += 1
                total += qty
        db.commit()
        if logged:
            web.success(request, f"Saved end-of-day production: {total} total boxes recorded across {logged} operators.")
        else:
            web.info(request, "No production quantities were entered.")
        return back

    if action in ('deactivate', 'delete'):
        emp = get_employee_or_404(db, to_pk(form.get('employee_id')))
        name = emp.full_name
        delete_or_deactivate_employee(db, emp)
        db.commit()
        web.success(request, f"Employee '{name}' has been deleted.")
        return back

    if action == 'delete_date':
        emp = get_employee_or_404(db, to_pk(form.get('employee_id')))
        raw_date = form_text(form, 'production_date', 'date')
        if not raw_date:
            web.error(request, "Date is required to delete production logs.")
            return back
        target_date = parse_iso_date(raw_date)
        if target_date is None:
            web.error(request, "Invalid date format specified.")
            return back
        deleted = db.execute(
            delete(ProductionLog).where(ProductionLog.employee_id == emp.id, ProductionLog.production_date == target_date)
        ).rowcount
        db.commit()
        web.success(request, f"Deleted daily log for {emp.full_name} on {target_date.strftime('%b %d, %Y')} "
                             f"({deleted} record{'s' if deleted > 1 else ''} removed).")
        return back

    web.warning(request, "Unrecognized action.")
    return back


# ---------------------------------------------------------------------------
# Employee detail (daily breakdown)
# ---------------------------------------------------------------------------
def _resolve_month_year(request: Request, path_month: int | None) -> tuple[int, int]:
    today = localdate()
    raw_month = request.query_params.get('month') or path_month or today.month
    try:
        month = int(raw_month)
        if not 1 <= month <= 12:
            month = today.month
    except (ValueError, TypeError):
        month = today.month
    try:
        year = int(request.query_params.get('year', today.year))
        if not 2000 <= year <= 2100:
            year = today.year
    except (ValueError, TypeError):
        year = today.year
    return month, year


def _employee_detail(request: Request, db: Session, pk: int, month_kwarg: int | None):
    employee = get_employee_or_404(db, pk)
    month, year = _resolve_month_year(request, month_kwarg)
    lo, hi = month_bounds(year, month)
    in_month = (ProductionLog.employee_id == employee.id, ProductionLog.production_date >= lo, ProductionLog.production_date < hi)

    rows = db.execute(
        select(ProductionLog.production_date, Item.id, Item.name, Item.unit_of_measure, Item.weight,
               func.sum(ProductionLog.quantity))
        .join(Item, Item.id == ProductionLog.item_id)
        .where(*in_month)
        .group_by(ProductionLog.production_date, Item.id, Item.name, Item.unit_of_measure, Item.weight)
        .order_by(ProductionLog.production_date.desc(), Item.name)
    ).all()

    daily_records: dict[datetime.date, dict] = {}
    for p_date, item_id, name, unit, weight, qty in rows:
        rec = daily_records.setdefault(p_date, {'production_date': p_date, 'total_quantity': 0, 'items': []})
        qty = int(qty or 0)
        rec['total_quantity'] += qty
        rec['items'].append({'item_id': item_id, 'name': name, 'weight': weight, 'quantity': qty,
                             'unit_of_measure': unit or 'Units'})

    daily_groups = []
    for p_date in sorted(daily_records, reverse=True):
        rec = daily_records[p_date]
        rec['is_single_type'] = len(rec['items']) == 1
        rec['single_item'] = rec['items'][0] if rec['is_single_type'] else None
        daily_groups.append(rec)

    active_days = len(daily_groups)
    total_units = sum(group['total_quantity'] for group in daily_groups)
    finished_goods = get_loggable_items(db)
    return render(request, 'employees/detail.html', {
        'employee': employee,
        'selected_month': month,
        'selected_year': year,
        'selected_month_name': datetime.date(year, month, 1).strftime('%B %Y'),
        'daily_breakdown': [{'production_date': g['production_date'], 'quantity__sum': g['total_quantity']}
                            for g in reversed(daily_groups)],
        'daily_groups': daily_groups,
        'total_month_units': total_units,
        'active_days': active_days,
        'daily_average': round(total_units / active_days, 1) if active_days else 0.0,
        'finished_goods': finished_goods,
        'default_item': finished_goods[0] if finished_goods else None,
        'today': localdate(),
    })


@router.get('/employees/{pk:int}/', name='employee-detail-default')
def employee_detail_default(request: Request, pk: int, db: Session = Depends(get_db)):
    return _employee_detail(request, db, pk, None)


@router.get('/employees/{pk:int}/{month:int}/', name='employee-detail')
def employee_detail(request: Request, pk: int, month: int, db: Session = Depends(get_db)):
    return _employee_detail(request, db, pk, month)


def _detail_redirect(pk: int, month: int, year: int | None = None):
    query = f"year={year}" if year else ''
    return web.redirect_to('employee-detail', query=query, pk=pk, month=month)


def _employee_detail_action(request: Request, db: Session, form: FormData, pk: int, month_kwarg: int | None):
    employee = get_employee_or_404(db, pk)
    action = form_str(form, 'action') or 'log_production'
    today = localdate()
    fallback_month = month_kwarg or today.month

    if action == 'log_production':
        try:
            quantity = to_quantity(form.get('quantity'))
        except ValueError:
            web.error(request, f"Please enter a valid positive number of boxes for {employee.full_name}.")
            return _detail_redirect(pk, fallback_month)
        raw_weight = form_str(form, 'weight')
        item = get_or_resolve_production_item(
            db, item_id=form.get('item_id'), item_name=form_text(form, 'box_name', 'name', 'item_name'), weight=raw_weight,
        )
        backfill_zero_weight(item, raw_weight)
        target_date = parse_iso_date(form_str(form, 'production_date'), default=today)
        db.add(ProductionLog(employee=employee, item=item, quantity=quantity, production_date=target_date))
        db.commit()
        web.success(request, f"Logged {quantity} boxes of '{item.name}' for {employee.full_name} ({target_date}).")
        return _detail_redirect(pk, target_date.month, target_date.year if target_date.year != today.year else None)

    if action == 'delete_date':
        raw_date = form_text(form, 'production_date', 'date')
        if not raw_date:
            web.error(request, "Date is required to delete daily production logs.")
            return _detail_redirect(pk, fallback_month)
        target_date = parse_iso_date(raw_date)
        if target_date is None:
            web.error(request, "Invalid date format specified.")
            return _detail_redirect(pk, fallback_month)
        deleted = db.execute(
            delete(ProductionLog).where(ProductionLog.employee_id == employee.id, ProductionLog.production_date == target_date)
        ).rowcount
        db.commit()
        if deleted:
            web.success(request, f"Successfully deleted daily log for {target_date.strftime('%A, %b %d, %Y')} "
                                 f"({deleted} log entr{'ies' if deleted > 1 else 'y'} removed).")
        else:
            web.info(request, f"No daily production logs found for {target_date.strftime('%b %d, %Y')}.")
        year = to_pk(form.get('year') or request.query_params.get('year'))
        return _detail_redirect(pk, month_kwarg or target_date.month, year if year and 2000 <= year <= 2100 else None)

    web.warning(request, "Unrecognized action.")
    return _detail_redirect(pk, fallback_month)


@router.post('/employees/{pk:int}/')
def employee_detail_default_action(request: Request, pk: int, form: FormData = Depends(web.checked_form),
                                   db: Session = Depends(get_db)):
    return _employee_detail_action(request, db, form, pk, None)


@router.post('/employees/{pk:int}/{month:int}/')
def employee_detail_action(request: Request, pk: int, month: int, form: FormData = Depends(web.checked_form),
                           db: Session = Depends(get_db)):
    return _employee_detail_action(request, db, form, pk, month)
