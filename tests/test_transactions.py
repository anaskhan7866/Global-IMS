"""Ledger services: weighted average cost, all-or-nothing manufacturing, sales COGS, immutability."""

from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update

from app.models import (
    Contact, ContactType, ImmutableLedgerError, InventoryLedger, Item, ItemType, ProductionLog, PurchaseOrder,
    PurchaseOrderStatus, TransactionType,
)
from app.services.ledger import (
    InsufficientStockError, ValidationError, process_manufacturing_order, process_purchase_order, process_sales_order,
)
from tests import factories as f


@pytest.fixture
def setup(db):
    vendor = f.contact(db, 'Steel Suppliers Inc', contact_person='Marcus Vance', GST_number='07aabcs1429b1z1')
    client = f.contact(db, 'Apex Construction Ltd', type=ContactType.CLIENT, GST_number='27AABCA5512D1Z8')
    sheet = f.item(db, 'GI Sheet', type=ItemType.RAW_MATERIAL)
    box = f.item(db, 'GI Core Box')
    bom = f.bom(db, box)
    f.component(db, bom, sheet, '2')
    return {'vendor': vendor, 'client': client, 'sheet': sheet, 'box': box}


def stock(db, item):
    db.rollback()
    return db.get(Item, item.id)


def buy(db, s, qty='10', price='50', ref='PO-1'):
    entry = process_purchase_order(db, s['vendor'], s['sheet'], Decimal(qty), Decimal(price), reference_id=ref)
    db.commit()
    return entry


def test_gst_number_is_uppercased(db, setup):
    assert db.get(Contact, setup['vendor'].id).GST_number == '07AABCS1429B1Z1'


def test_purchase_sets_stock_and_average_cost(db, setup):
    entry = buy(db, setup)
    sheet = stock(db, setup['sheet'])
    assert sheet.current_stock == Decimal('10') and sheet.moving_average_cost == Decimal('50')
    assert entry.quantity_changed == Decimal('10') and entry.transaction_type == TransactionType.IN
    assert entry.total_cost == Decimal('500')


def test_weighted_average_cost_recalculates(db, setup):
    buy(db, setup, '10', '50')
    buy(db, setup, '30', '70', ref='PO-2')
    assert stock(db, setup['sheet']).moving_average_cost == Decimal('65')  # (500 + 2100) / 40


def test_manufacturing_failure_rolls_back(db, setup):
    buy(db, setup)
    with pytest.raises(InsufficientStockError) as exc:
        process_manufacturing_order(db, setup['box'], Decimal('10'), reference_id='WO-FAIL-20')
    db.commit()
    assert "Insufficient stock for raw material 'GI Sheet'" in str(exc.value)
    assert stock(db, setup['sheet']).current_stock == Decimal('10')
    assert stock(db, setup['box']).current_stock == Decimal('0')
    assert db.scalars(select(InventoryLedger).where(InventoryLedger.transaction_type != TransactionType.IN)).first() is None


def test_end_to_end_build_and_sell(db, setup):
    buy(db, setup)
    result = process_manufacturing_order(db, setup['box'], Decimal('5'), reference_id='WO-05')
    db.commit()
    assert stock(db, setup['sheet']).current_stock == Decimal('0')
    box = stock(db, setup['box'])
    assert box.current_stock == Decimal('5') and box.moving_average_cost == Decimal('100')
    assert result['unit_production_cost'] == Decimal('100')

    sale = process_sales_order(db, setup['client'], box, Decimal('5'), Decimal('100'), reference_id='SO-5001')
    db.commit()
    assert stock(db, setup['box']).current_stock == Decimal('0')
    assert sale['revenue'] == Decimal('500') and sale['cogs'] == Decimal('500')


def test_sale_beyond_stock_is_rejected(db, setup):
    with pytest.raises(InsufficientStockError):
        process_sales_order(db, setup['client'], setup['box'], Decimal('1'), Decimal('100'))
    db.commit()
    assert db.scalars(select(InventoryLedger)).first() is None


def test_manufacturing_with_employee_logs_production(db, setup):
    emp = f.employee(db, 'Alex', 'Kowalski')
    buy(db, setup, '6')
    result = process_manufacturing_order(db, setup['box'], Decimal('3'), reference_id='WO-EMP', employee=emp)
    db.commit()
    log = result['production_log']
    assert (log.employee_id, log.item_id, log.quantity) == (emp.id, setup['box'].id, 3)
    db.rollback()
    assert [pl.quantity for pl in db.scalars(select(ProductionLog).where(ProductionLog.employee_id == emp.id))] == [3]


def test_manufacturing_with_employee_rejects_fractions(db, setup):
    emp = f.employee(db, 'Sam', 'Lee')
    buy(db, setup)
    with pytest.raises(ValidationError):
        process_manufacturing_order(db, setup['box'], Decimal('0.5'), reference_id='WO-FRAC', employee=emp)
    db.commit()
    assert stock(db, setup['sheet']).current_stock == Decimal('10')


def test_purchase_order_lifecycle(db, setup):
    po = f.order(db, setup['vendor'], setup['sheet'], 100, f.days_ahead(14))
    assert po.status == PurchaseOrderStatus.PENDING
    po.status = PurchaseOrderStatus.DELIVERED
    db.commit()
    db.rollback()
    assert db.get(PurchaseOrder, po.id).status == PurchaseOrderStatus.DELIVERED


def test_ledger_is_append_only(db, setup):
    entry = buy(db, setup)
    entry.narration = 'tampered'
    with pytest.raises(ImmutableLedgerError):
        db.commit()
    db.rollback()
    entry = db.get(InventoryLedger, entry.id)
    db.delete(entry)
    with pytest.raises(ImmutableLedgerError):
        db.commit()
    db.rollback()
    with pytest.raises(ImmutableLedgerError):
        db.execute(update(InventoryLedger).values(narration='x'))
    with pytest.raises(ImmutableLedgerError):
        db.execute(delete(InventoryLedger))
    db.rollback()
    assert db.get(InventoryLedger, entry.id).narration != 'tampered'
