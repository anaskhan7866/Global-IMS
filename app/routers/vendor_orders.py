"""Vendor orders: order intake, editing, filters, and removal once delivered."""

import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload
from starlette.datastructures import FormData

from app import web
from app.core.database import get_db, localdate
from app.models import Contact, ContactType, Item, PurchaseOrder, PurchaseOrderStatus
from app.services.catalog import (
    active_items, backfill_zero_weight, get_or_create_contact, get_or_resolve_production_item,
)
from app.forms import clean_text, form_str, form_text, parse_iso_date, to_decimal, to_pk, to_quantity
from app.web import current_user, render

router = APIRouter(dependencies=[Depends(current_user)])


def read_filters(request: Request) -> dict:
    params = request.query_params
    status = (params.get('status') or '').strip().lower()
    return {
        'vendor': (params.get('vendor') or '').strip(),
        'location': (params.get('location') or '').strip(),
        'box': (params.get('box') or '').strip(),
        'order_from': parse_iso_date(params.get('order_from')),
        'order_to': parse_iso_date(params.get('order_to')),
        'status': status if status in ('due', 'upcoming') else '',
    }


def _contains(column, text: str):
    """Case-insensitive substring match (Django's __icontains)."""
    escaped = text.lower().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return func.lower(column).like(f"%{escaped}%", escape='\\')


@router.get('/vendor-orders/', name='vendor-order-list')
def vendor_orders(request: Request, db: Session = Depends(get_db)):
    today = localdate()
    f = read_filters(request)

    stmt = (select(PurchaseOrder).join(PurchaseOrder.vendor).join(PurchaseOrder.item)
            .options(joinedload(PurchaseOrder.vendor), joinedload(PurchaseOrder.item)))
    if f['vendor']:
        stmt = stmt.where(_contains(Contact.company_name, f['vendor']))
    if f['location']:
        stmt = stmt.where(_contains(PurchaseOrder.location, f['location']))
    if f['box']:
        stmt = stmt.where(Item.name == f['box'])
    if f['order_from']:
        stmt = stmt.where(PurchaseOrder.order_date >= f['order_from'])
    if f['order_to']:
        stmt = stmt.where(PurchaseOrder.order_date <= f['order_to'])
    if f['status'] == 'due':
        stmt = stmt.where(PurchaseOrder.expected_delivery_date < today)
    elif f['status'] == 'upcoming':
        stmt = stmt.where(PurchaseOrder.expected_delivery_date >= today)
    orders = list(db.scalars(stmt.order_by(PurchaseOrder.expected_delivery_date, PurchaseOrder.id.desc())))

    return render(request, 'vendor_orders/list.html', {
        'purchase_orders': orders,
        'today': today,
        'total_orders_count': len(orders),
        'overdue_orders_count': sum(1 for o in orders if o.expected_delivery_date < today),
        'total_boxes_count': sum(o.quantity for o in orders),
        'filters': {
            **f,
            'order_from': f['order_from'].isoformat() if f['order_from'] else '',
            'order_to': f['order_to'].isoformat() if f['order_to'] else '',
        },
        'filters_active': any(f.values()),
        'all_orders_count': db.scalar(select(func.count(PurchaseOrder.id))),
        'order_locations': list(db.scalars(
            select(PurchaseOrder.location).where(PurchaseOrder.location != '').distinct().order_by(PurchaseOrder.location)
        )),
        'order_box_types': list(db.scalars(
            select(Item.name).join(PurchaseOrder, PurchaseOrder.item_id == Item.id).distinct().order_by(Item.name)
        )),
        'default_order_date': today.isoformat(),
        'vendors': list(db.scalars(
            select(Contact).where(Contact.type == ContactType.VENDOR, Contact.is_active.is_(True)).order_by(Contact.company_name)
        )),
        'items': active_items(db),
        'default_delivery_date': (today + datetime.timedelta(days=7)).isoformat(),
    })


@router.post('/vendor-orders/')
def vendor_orders_action(request: Request, form: FormData = Depends(web.checked_form), db: Session = Depends(get_db)):
    action = form_str(form, 'action')
    back = web.redirect_to('vendor-order-list')

    if action == 'add_order':
        company_name = clean_text(form_text(form, 'company_name', 'vendor_name'), 255)
        raw_quantity = form_str(form, 'quantity')
        raw_weight = form_str(form, 'weight')
        today = localdate()

        vendor = None
        vendor_id = to_pk(form.get('vendor_id'))
        if vendor_id:
            vendor = db.scalars(select(Contact).where(Contact.id == vendor_id, Contact.type == ContactType.VENDOR)).first()
        if not vendor and company_name:
            vendor = get_or_create_contact(db, company_name, ContactType.VENDOR)
        if not vendor:
            web.error(request, "Please enter or select a Company / Vendor name.")
            return back

        if not raw_quantity:
            db.rollback()
            web.error(request, "Please enter the quantity of core boxes needed.")
            return back
        try:
            quantity = to_quantity(raw_quantity)
        except ValueError:
            db.rollback()
            web.error(request, "Quantity must be a valid positive number.")
            return back

        item = get_or_resolve_production_item(
            db, item_id=form.get('item_id'), item_name=form_text(form, 'box_name', 'item_name', 'name'), weight=raw_weight,
        )
        backfill_zero_weight(item, raw_weight)

        order = PurchaseOrder(
            vendor=vendor, item=item, quantity=quantity,
            order_date=parse_iso_date(form_str(form, 'order_date'), default=today),
            location=(form_str(form, 'location') or '').strip()[:255],
            expected_delivery_date=parse_iso_date(
                form_text(form, 'expected_delivery_date', 'delivery_date'), default=today + datetime.timedelta(days=7)
            ),
            status=PurchaseOrderStatus.PENDING,
        )
        db.add(order)
        db.commit()
        web.success(request, (
            f"Order registered: '{vendor.company_name}' requested {quantity} boxes of '{item.name}' "
            f"(Order Date: {order.order_date.strftime('%b %d, %Y')}, "
            f"Delivery Date: {order.expected_delivery_date.strftime('%b %d, %Y')})."
        ))
        return back

    if action == 'edit_order':
        order = db.get(PurchaseOrder, to_pk(form.get('order_id'))) if to_pk(form.get('order_id')) else None
        if not order:
            web.error(request, "Order not found or already removed.")
            return back

        company_name = clean_text(form_text(form, 'company_name', 'vendor_name'), 255)
        if company_name:
            order.vendor = get_or_create_contact(db, company_name, ContactType.VENDOR)

        raw_quantity = form_str(form, 'quantity')
        if raw_quantity:
            try:
                order.quantity = to_quantity(raw_quantity)
            except ValueError:
                db.rollback()
                web.error(request, "Quantity must be a valid positive number.")
                return back

        box_name = form_text(form, 'box_name', 'item_name', 'name')
        raw_weight = form_str(form, 'weight')
        if box_name:
            item = get_or_resolve_production_item(db, item_name=box_name, weight=raw_weight)
            backfill_zero_weight(item, raw_weight)
            order.item = item
        elif raw_weight:
            try:
                weight = to_decimal(raw_weight)
                if weight > 0 and Decimal(order.item.weight) != weight:
                    order.item.weight = weight
            except ValueError:
                pass

        delivery = parse_iso_date(form_text(form, 'expected_delivery_date', 'delivery_date'))
        if delivery:
            order.expected_delivery_date = delivery
        order_date = parse_iso_date(form_str(form, 'order_date'))
        if order_date:
            order.order_date = order_date
        if 'location' in form:
            order.location = (form_str(form, 'location') or '').strip()[:255]

        db.commit()
        web.success(request, f"Order updated: '{order.vendor.company_name}' - {order.quantity} boxes of '{order.item.name}'.")
        return back

    if action in ('remove_order', 'clear_order', 'delete_order', 'deliver_order'):
        order_id = to_pk(form.get('order_id'))
        order = db.get(PurchaseOrder, order_id) if order_id else None
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found.")
        summary = (f"Order #{order.id} for '{order.vendor.company_name}' ({order.quantity} boxes of "
                   f"'{order.item.name}') has been removed from vendor orders.")
        db.delete(order)
        db.commit()
        web.success(request, summary)
        return back

    web.warning(request, "Unrecognized action.")
    return back
