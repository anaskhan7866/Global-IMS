"""Catalog lookups shared by the inventory, employee, vendor-order and dispatch pages."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Contact, Item, ItemType
from app.forms import to_decimal, to_pk


def iexact(column, value: str):
    """Case-insensitive equality (Django's __iexact)."""
    return func.lower(column) == value.lower()


def first(db: Session, stmt):
    return db.scalars(stmt.limit(1)).first()


def get_or_create_contact(db: Session, company_name: str, contact_type: str) -> Contact:
    """Return an existing contact of the given type and name, or create one."""
    contact = first(db, select(Contact).where(Contact.type == contact_type, iexact(Contact.company_name, company_name))
                    .order_by(Contact.id))
    if not contact:
        contact = Contact(type=contact_type, company_name=company_name, is_active=True)
        db.add(contact)
        db.flush()
    return contact


def backfill_zero_weight(item: Item, raw_weight) -> None:
    """Assign an explicit positive unit weight when an item still has weight 0.000."""
    if raw_weight and Decimal(item.weight or 0) == Decimal('0'):
        try:
            value = to_decimal(raw_weight)
        except (ValueError, TypeError):
            return
        if value > 0:
            item.weight = value


def active_items(db: Session) -> list[Item]:
    return list(db.scalars(select(Item).where(Item.is_active.is_(True)).order_by(Item.name, Item.id)))


def get_loggable_items(db: Session) -> list[Item]:
    """
    Active items offered when logging production: finished goods, or every active item when
    no finished goods exist yet.
    """
    items = active_items(db)
    finished = [item for item in items if item.type == ItemType.FINISHED_GOOD]
    return finished or items


def _new_finished_good(db: Session, name: str, weight: Decimal) -> Item:
    item = Item(
        name=name, type=ItemType.FINISHED_GOOD, current_stock=Decimal('0'),
        weight=weight, moving_average_cost=Decimal('0'), is_active=True, description='',
    )
    db.add(item)
    db.flush()
    return item


def get_or_resolve_production_item(db: Session, item_id=None, item_name=None, weight=None) -> Item:
    """Resolve an item from the catalog, or create a finished good when a new name is typed."""
    item_id = to_pk(item_id)
    if item_id:
        found = db.get(Item, item_id)
        if found:
            return found

    if item_name and str(item_name).strip():
        clean_name = str(item_name).strip()[:255]
        parsed_weight = None
        if weight is not None and str(weight).strip() != '':
            try:
                parsed_weight = to_decimal(weight)
                if parsed_weight < 0:
                    parsed_weight = None
            except (ValueError, TypeError):
                parsed_weight = None

        by_name = select(Item).where(iexact(Item.name, clean_name)).order_by(Item.id)
        if parsed_weight is not None:
            found = (first(db, by_name.where(Item.weight == parsed_weight, Item.is_active.is_(True)))
                     or first(db, by_name.where(Item.weight == parsed_weight)))
            if found:
                found.is_active = True
                return found

            # No box with that weight: reuse one whose weight was never set (0).
            unweighted = (first(db, by_name.where(Item.weight == 0, Item.is_active.is_(True)))
                          or first(db, by_name.where(Item.weight == 0)))
            if unweighted:
                unweighted.weight = parsed_weight
                unweighted.is_active = True
                return unweighted
        else:
            found = first(db, by_name.where(Item.is_active.is_(True))) or first(db, by_name)
            if found:
                return found

        return _new_finished_good(db, clean_name, parsed_weight if parsed_weight is not None else Decimal('0'))

    fallback = (first(db, select(Item).where(Item.type == ItemType.FINISHED_GOOD, Item.is_active.is_(True)).order_by(Item.name))
                or first(db, select(Item).where(Item.is_active.is_(True)).order_by(Item.name)))
    if fallback:
        return fallback
    # Empty catalog: create the standard core box.
    return _new_finished_good(db, 'GI Core Box', Decimal('0'))
