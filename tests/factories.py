"""Small helpers to create records directly in the test database."""

import datetime
from decimal import Decimal

from app.core.database import localdate
from app.models import (
    BillOfMaterials, BOMComponent, Company, Contact, ContactType, DailyCoreBoxDispatch, Employee,
    InventoryLedger, Item, ItemType, ProductionLog, PurchaseOrder,
)


def _save(db, obj):
    db.add(obj)
    db.commit()
    return obj


def item(db, name='Test GI Core Box', type=ItemType.FINISHED_GOOD, stock='0', weight='0', cost='0', active=True, **kw):
    return _save(db, Item(name=name, type=type, current_stock=Decimal(stock), weight=Decimal(weight),
                          moving_average_cost=Decimal(cost), is_active=active, description=kw.pop('description', ''), **kw))


def employee(db, first='John', last='Doe', active=True):
    return _save(db, Employee(first_name=first, last_name=last, is_active=active))


def log(db, emp, itm, quantity, day=None):
    return _save(db, ProductionLog(employee_id=emp.id, item_id=itm.id, quantity=quantity, production_date=day or localdate()))


def contact(db, name='Apex Metals Ltd', type=ContactType.VENDOR, **kw):
    return _save(db, Contact(company_name=name, type=type, **kw))


def order(db, vendor, itm, quantity, delivery, order_date=None, location='', status='Pending'):
    return _save(db, PurchaseOrder(vendor_id=vendor.id, item_id=itm.id, quantity=quantity, location=location,
                                   order_date=order_date or localdate(), expected_delivery_date=delivery, status=status))


def company(db, name='Acme Foundry', active=True):
    return _save(db, Company(name=name, is_active=active))


def dispatch(db, comp, box_type='Core Box', quantity=1, day=None, **kw):
    return _save(db, DailyCoreBoxDispatch(company_id=comp.id, box_type=box_type, quantity=quantity,
                                          dispatch_date=day or localdate(), **kw))


def bom(db, finished, version='1.0', active=True):
    return _save(db, BillOfMaterials(finished_good_id=finished.id, version=version, is_active=active, description=''))


def component(db, b, raw, quantity, scrap='0'):
    return _save(db, BOMComponent(bom_id=b.id, raw_material_id=raw.id, quantity=Decimal(quantity), scrap_percentage=Decimal(scrap)))


def ledger(db, itm, quantity, tx_type, **kw):
    return _save(db, InventoryLedger(item_id=itm.id, quantity_changed=Decimal(quantity), transaction_type=tx_type, **kw))


def days_ago(n: int) -> datetime.date:
    return localdate() - datetime.timedelta(days=n)


def days_ahead(n: int) -> datetime.date:
    return localdate() + datetime.timedelta(days=n)
