"""
Inventory: products (finished goods in pieces, raw material in tonnes), stock additions,
removals, corrections and product creation. Every stock change is written to the ledger.
"""

from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app import web
from app.core.database import get_db
from app.models import (
    UNIT_LABELS, Contact, ContactType, InventoryLedger, Item, ItemType, TransactionType,
    default_unit_for, format_quantity,
)
from app.services.catalog import first, iexact
from app.services.ledger import lock_item
from app.forms import clean_text, form_str, form_text, is_whole_quantity_valid, to_decimal, to_pk
from app.web import current_user, render

router = APIRouter(dependencies=[Depends(current_user)])

PRESET_NAMES = ('BQ without Lid', 'NQ with Lid', 'HQ with Lid', 'Trunk (Peti)')
WHOLE_PIECES_ERROR = "Quantity of a finished good must be a whole number of pieces."


def _page(request: Request, db: Session):
    all_items = list(db.scalars(select(Item).where(Item.is_active.is_(True)).order_by(Item.name, Item.weight)))
    # A product at zero stock keeps its name in the dropdowns (so stock can be added again
    # straight away) but its card and table row are hidden.
    items = [item for item in all_items if Decimal(item.current_stock) > 0]
    finished = [i for i in all_items if i.type == ItemType.FINISHED_GOOD]
    raw = [i for i in all_items if i.type == ItemType.RAW_MATERIAL]
    preset_ids: dict[str, int] = {}
    for i in finished:
        preset_ids.setdefault(i.name, i.id)
    add_stock_finished = [{'name': n, 'id': preset_ids.get(n, '')} for n in PRESET_NAMES] + [
        {'name': i.name, 'id': i.id} for i in finished if i.name not in PRESET_NAMES
    ]
    return render(request, 'inventory/index.html', {
        'items': items,
        'total_items_count': len(items),
        'total_units': sum(Decimal(i.current_stock) for i in items),
        'low_stock_count': sum(1 for i in items if Decimal(i.current_stock) < 10),
        'vendors': list(db.scalars(select(Contact).where(Contact.type == ContactType.VENDOR, Contact.is_active.is_(True))
                                   .order_by(Contact.company_name))),
        'finished_items': finished,
        'raw_items': raw,
        'add_stock_finished': add_stock_finished,
    })


@router.get('/', name='inventory-home')
def inventory_home(request: Request, db: Session = Depends(get_db)):
    return _page(request, db)


@router.get('/inventory/', name='inventory')
def inventory_alias(request: Request, db: Session = Depends(get_db)):
    return _page(request, db)


@router.get('/add-inventory/', name='add-inventory')
def add_inventory(request: Request, db: Session = Depends(get_db)):
    return _page(request, db)


@router.post('/')
@router.post('/inventory/')
@router.post('/add-inventory/')
def inventory_action(request: Request, form: FormData = Depends(web.checked_form), db: Session = Depends(get_db)):
    action = form_str(form, 'action') or 'add_stock'
    handler = {
        'add_product': _create_product,
        'edit_product': _edit_product,
        'delete_product': _delete_product,
        'remove_zero_stock': _delete_product,
        'remove_stock': _remove_stock,
    }.get(action, _add_stock)
    handler(request, db, form)
    return web.redirect_to('add-inventory')


def _ledger(db: Session, item: Item, quantity: Decimal, tx_type: str, reference: str, unit_cost, narration: str,
            contact: Contact | None = None, total_cost=None) -> None:
    unit_cost = Decimal(unit_cost)
    db.add(InventoryLedger(
        item=item, quantity_changed=quantity, transaction_type=tx_type, contact=contact,
        generic_reference_id=reference, unit_cost=unit_cost,
        total_cost=total_cost if total_cost is not None else (abs(quantity) * unit_cost).quantize(Decimal('0.01')),
        narration=narration,
    ))


# ---------------------------------------------------------------------------
# Edit a product (name, quantity, weight) with a correction entry in the ledger
# ---------------------------------------------------------------------------
def _edit_product(request: Request, db: Session, form: FormData) -> None:
    item_id = to_pk(form.get('item_id'))
    new_name = clean_text(form_text(form, 'name', 'product_name'), 255)
    raw_quantity = form_str(form, 'quantity')
    raw_weight = form_str(form, 'weight')

    target = db.get(Item, item_id) if item_id else None
    if not target:
        return web.error(request, "Product not found.")
    if not new_name:
        return web.error(request, "Product name cannot be empty.")
    if raw_quantity is None or raw_quantity.strip() == '':
        return web.error(request, "Please enter a valid Quantity.")
    try:
        new_quantity = to_decimal(raw_quantity)
        if new_quantity < 0:
            raise ValueError
    except ValueError:
        return web.error(request, "Quantity cannot be negative.")

    new_weight = None
    if raw_weight is not None and raw_weight.strip() != '':
        try:
            new_weight = to_decimal(raw_weight)
            if new_weight < 0:
                raise ValueError
        except ValueError:
            return web.error(request, "Weight of the product (core box) cannot be negative.")

    locked = lock_item(db, target.id)
    if not is_whole_quantity_valid(new_quantity, locked.is_whole_unit):
        db.rollback()
        return web.error(request, WHOLE_PIECES_ERROR)

    target_weight = new_weight if new_weight is not None else Decimal(locked.weight)
    duplicate = first(db, select(Item.id).where(
        iexact(Item.name, new_name), Item.type == locked.type, Item.weight == target_weight, Item.id != locked.id,
    ))
    if duplicate:
        db.rollback()
        return web.error(request, f"A {locked.type} named '{new_name}' already exists.")

    old_stock = Decimal(locked.current_stock)
    diff = new_quantity - old_stock
    locked.name = new_name
    if new_weight is not None:
        locked.weight = new_weight
    locked.current_stock = new_quantity
    locked.is_active = True

    if diff != 0:
        _ledger(db, locked, diff, TransactionType.IN if diff > 0 else TransactionType.OUT, 'EDIT-CORRECTION',
                locked.moving_average_cost,
                f"Inventory record correction: adjusted stock from {old_stock} to {new_quantity} "
                f"({'+' if diff > 0 else ''}{diff} units).")
    db.commit()
    web.success(request, f"Successfully modified product '{locked.name}' "
                         f"(Quantity: {locked.current_stock} {locked.unit_of_measure}).")


# ---------------------------------------------------------------------------
# Remove a product completely (only when its stock is zero)
# ---------------------------------------------------------------------------
def _delete_product(request: Request, db: Session, form: FormData) -> None:
    item_id = to_pk(form.get('item_id'))
    product_name = clean_text(form_text(form, 'name', 'product_name'), 255)
    target = db.get(Item, item_id) if item_id else None
    if not target and product_name:
        target = first(db, select(Item).where(iexact(Item.name, product_name)).order_by(Item.name, Item.id))
    if not target:
        return web.error(request, "Product not found.")

    locked = lock_item(db, target.id)
    if Decimal(locked.current_stock) > 0:
        db.rollback()
        return web.error(request, (
            f"Cannot remove product '{locked.name}'. Current stock is {locked.current_stock} {locked.unit_of_measure}. "
            f"The stock must be zero to completely remove the product."
        ))

    name = locked.name
    try:
        with db.begin_nested():
            db.delete(locked)
            db.flush()
    except IntegrityError:
        # The ledger or other records reference it: hide it instead of deleting.
        locked.is_active = False
        locked.current_stock = Decimal('0')
    db.commit()
    web.success(request, f"Product '{name}' has been completely removed from inventory.")


# ---------------------------------------------------------------------------
# Remove (deduct) stock
# ---------------------------------------------------------------------------
def _remove_stock(request: Request, db: Session, form: FormData) -> None:
    product_name = clean_text(form_text(form, 'name', 'product_name'), 255)
    item_id = to_pk(form.get('item_id'))
    raw_quantity = form_str(form, 'quantity')
    raw_weight = form_str(form, 'weight')
    reason = form_text(form, 'reason', 'narration')

    target = db.get(Item, item_id) if item_id else None
    if not target and product_name:
        weight = None
        if raw_weight:
            try:
                weight = to_decimal(raw_weight)
            except ValueError:
                weight = None
        by_name = select(Item).where(iexact(Item.name, product_name)).order_by(Item.name, Item.id)
        if weight is not None:
            target = first(db, by_name.where(Item.weight == weight))
            if not target:
                return web.error(request, f"No core box found for '{product_name}' with weight {weight} kg/box.")
        else:
            target = first(db, by_name)
    if not target:
        return web.error(request, "Please select or enter a valid product to remove stock from.")
    if not raw_quantity:
        return web.error(request, "Please specify the quantity to remove.")
    try:
        quantity = to_decimal(raw_quantity)
        if quantity <= 0:
            raise ValueError
    except ValueError:
        return web.error(request, "Quantity to remove must be a valid positive number.")

    locked = lock_item(db, target.id)
    if not is_whole_quantity_valid(quantity, locked.is_whole_unit):
        db.rollback()
        return web.error(request, WHOLE_PIECES_ERROR)
    stock = Decimal(locked.current_stock)
    if stock < quantity:
        db.rollback()
        return web.error(request, (
            f"Cannot remove {quantity} units from '{locked.name}'. "
            f"Only {locked.current_stock} {locked.unit_of_measure} available on hand."
        ))

    remaining = stock - quantity
    locked.current_stock = remaining if remaining > 0 else Decimal('0')
    _ledger(db, locked, -quantity, TransactionType.OUT, 'STOCK-REMOVAL', locked.moving_average_cost,
            reason or f"Stock deduction of {quantity} {locked.unit_of_measure}.")
    db.commit()

    removed = f"Removed {format_quantity(quantity, locked.unit_of_measure)} {locked.unit_label} from '{locked.name}'."
    if remaining <= 0:
        web.success(request, f"{removed} Stock is now zero - it is hidden from the list but stays in "
                             f"the product dropdown, so you can add stock to it again anytime.")
    else:
        web.success(request, f"{removed} Remaining stock: {locked.stock_display} {locked.unit_label}.")


# ---------------------------------------------------------------------------
# Add stock (default action): same name + same unit weight adds to that product;
# a different weight is stored as a separate product.
# ---------------------------------------------------------------------------
def _add_stock(request: Request, db: Session, form: FormData) -> None:
    product_name = clean_text(form_text(form, 'name', 'product_name'), 255)
    raw_quantity = form_str(form, 'quantity')
    raw_weight = form_str(form, 'weight')
    item_id = to_pk(form.get('item_id'))
    raw_unit_cost = form_str(form, 'unit_cost', '0.00')
    vendor_id = to_pk(form.get('vendor_id'))
    reference_id = clean_text(form.get('reference_id'), 100)
    narration = (form_str(form, 'narration') or '').strip()

    target = db.get(Item, item_id) if item_id else None
    if target and not product_name:
        product_name = target.name
    if not product_name:
        return web.error(request, "Please enter the Name of the product.")
    if not raw_quantity:
        return web.error(request, "Please enter the Quantity.")
    try:
        quantity = to_decimal(raw_quantity)
        if quantity <= 0:
            raise ValueError
    except ValueError:
        return web.error(request, "Please enter a valid positive Quantity.")

    weight = None
    if raw_weight is not None and raw_weight.strip() != '':
        try:
            weight = to_decimal(raw_weight)
            if weight < 0:
                raise ValueError
        except ValueError:
            return web.error(request, "Weight of the product (core box) cannot be negative.")

    try:
        unit_cost = to_decimal(raw_unit_cost) if raw_unit_cost else Decimal('0')
        if unit_cost < 0:
            unit_cost = Decimal('0')
    except ValueError:
        unit_cost = Decimal('0')

    vendor = None
    if vendor_id:
        vendor = db.scalars(select(Contact).where(Contact.id == vendor_id, Contact.type == ContactType.VENDOR)).first()

    effective_weight = weight if weight is not None else Decimal('0')
    # A changed weight means a different core box product.
    if target and weight is not None and Decimal(target.weight) != effective_weight:
        target = None
    if not target:
        by_name = select(Item).where(iexact(Item.name, product_name)).order_by(Item.name, Item.id)
        if weight is not None:
            target = first(db, by_name.where(Item.weight == effective_weight))
        else:
            target = first(db, by_name.where(Item.is_active.is_(True))) or first(db, by_name)

    if target:
        locked = lock_item(db, target.id)
        if not is_whole_quantity_valid(quantity, locked.is_whole_unit):
            db.rollback()
            return web.error(request, WHOLE_PIECES_ERROR)
        old_stock = Decimal(locked.current_stock)
        new_stock = old_stock + quantity
        locked.is_active = True
        if unit_cost > 0:
            new_wac = (old_stock * Decimal(locked.moving_average_cost) + quantity * unit_cost) / new_stock
            locked.moving_average_cost = new_wac.quantize(Decimal('0.0001'))
        locked.current_stock = new_stock
        effective_cost = unit_cost if unit_cost > 0 else Decimal(locked.moving_average_cost)
        _ledger(db, locked, quantity, TransactionType.IN, reference_id or 'DIRECT-INWARD', effective_cost,
                narration or f"Stock addition of {quantity} units for '{locked.name}'.", contact=vendor)
        db.commit()
        web.success(request, f"Successfully updated '{locked.name}'! Added +{quantity} units. "
                             f"New On-Hand Stock: {locked.current_stock} {locked.unit_of_measure}.")
        return None

    if not is_whole_quantity_valid(quantity, True):
        return web.error(request, WHOLE_PIECES_ERROR)
    new_item = Item(name=product_name, type=ItemType.FINISHED_GOOD, current_stock=quantity, weight=effective_weight,
                    moving_average_cost=unit_cost, is_active=True, description='')
    db.add(new_item)
    db.flush()
    _ledger(db, new_item, quantity, TransactionType.IN, reference_id or 'NEW-PROD-INWARD', unit_cost,
            narration or f"Created product '{new_item.name}' with {quantity} units.", contact=vendor)
    db.commit()
    web.success(request, f"Created product '{new_item.name}' with "
                         f"{format_quantity(quantity, new_item.unit_of_measure)} {new_item.unit_label}.")
    return None


# ---------------------------------------------------------------------------
# New product form: finished good (pieces) or raw material (tonnes)
# ---------------------------------------------------------------------------
def _create_product(request: Request, db: Session, form: FormData) -> None:
    item_type = form_str(form, 'type') or ItemType.FINISHED_GOOD
    if item_type not in ItemType.values:
        return web.error(request, "Please choose Finished Good or Raw Material.")

    is_raw = item_type == ItemType.RAW_MATERIAL
    noun = 'material' if is_raw else 'product'
    unit = default_unit_for(item_type)
    unit_label = UNIT_LABELS[unit]

    name = clean_text(form.get('name'), 255)
    if not name:
        return web.error(request, f"Please enter the name of the {noun}.")

    raw_quantity = form_str(form, 'quantity') or ''
    try:
        quantity = to_decimal(raw_quantity if raw_quantity.strip() else '0')
        if quantity < 0:
            raise ValueError
    except ValueError:
        return web.error(request, f"Please enter a valid quantity in {unit_label}.")
    if not is_whole_quantity_valid(quantity, not is_raw):
        return web.error(request, WHOLE_PIECES_ERROR)
    quantity = quantity.quantize(Decimal('0.001'))
    shown = format_quantity(quantity, unit)

    existing = db.scalars(
        select(Item).where(iexact(Item.name, name), Item.type == item_type)
        .order_by(Item.is_active.desc(), Item.current_stock.desc()).limit(1).with_for_update()
    ).first()
    if existing and existing.is_active and Decimal(existing.current_stock) > 0:
        db.rollback()
        return web.error(request, (
            f"'{existing.name}' already exists as a {existing.type} with "
            f"{existing.stock_display} {existing.unit_label}. Use Add Stock to increase its quantity."
        ))

    if existing:
        # Same product at zero stock: bring it back with the new quantity instead of a duplicate.
        existing.current_stock = quantity
        existing.is_active = True
        if quantity > 0:
            _ledger(db, existing, quantity, TransactionType.IN, 'RESTOCK', existing.moving_average_cost,
                    f"Restocked {shown} {unit_label} of '{existing.name}'.")
        db.commit()
        return web.success(request, f"'{existing.name}' was at zero stock - added {shown} {unit_label}.")

    item = Item(name=name, type=item_type, current_stock=quantity, is_active=True, description='',
                weight=Decimal('0'), moving_average_cost=Decimal('0'))
    db.add(item)
    db.flush()
    if quantity > 0:
        _ledger(db, item, quantity, TransactionType.IN, 'OPENING-STOCK', Decimal('0'),
                f"Opening stock of {shown} {unit_label} for new {noun} '{name}'.", total_cost=Decimal('0'))
    db.commit()
    web.success(request, f"{item.type} '{item.name}' created with {shown} {unit_label}.")
