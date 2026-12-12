"""Inventory page: add / remove / edit / delete stock, multi-weight products, zero-stock rules."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import InventoryLedger, Item, ItemType, TransactionType
from tests import factories as f


@pytest.fixture
def item(db):
    return f.item(db, 'Test GI Core Box', stock='20', cost='50')


def fresh(db, model, pk):
    db.rollback()
    return db.get(model, pk)


def items_named(db, name):
    db.rollback()
    return list(db.scalars(select(Item).where(func.lower(Item.name) == name.lower()).order_by(Item.id)))


def ledger_for(db, item_id, **filters):
    db.rollback()
    stmt = select(InventoryLedger).where(InventoryLedger.item_id == item_id)
    for key, value in filters.items():
        stmt = stmt.where(getattr(InventoryLedger, key) == value)
    return list(db.scalars(stmt.order_by(InventoryLedger.id)))


def test_page_and_stock_inward(web, db, item):
    vendor = f.contact(db, 'Apex Metals Ltd')
    page = web.get('/add-inventory/')
    assert page.template.name == 'inventory/index.html'
    assert 'Add Inventory Stock' in page.text

    res = web.post('/add-inventory/', {'item_id': item.id, 'quantity': '30', 'unit_cost': '60.00', 'vendor_id': vendor.id,
                                       'reference_id': 'TEST-INW-01', 'narration': 'Test stock delivery inward'})
    assert res.status_code == 303
    assert fresh(db, Item, item.id).current_stock == Decimal('50')
    entry = db.scalars(select(InventoryLedger).where(InventoryLedger.generic_reference_id == 'TEST-INW-01')).one()
    assert entry.transaction_type == TransactionType.IN
    assert entry.quantity_changed == Decimal('30')
    assert entry.contact_id == vendor.id
    # Moving average: (20*50 + 30*60) / 50 = 56
    assert fresh(db, Item, item.id).moving_average_cost == Decimal('56.0000')


def test_new_product_with_three_questions(web, db):
    web.post('/add-inventory/', {'name': 'GI Industrial Core Box 300mm', 'quantity': '40', 'weight': '6.250'})
    new = items_named(db, 'GI Industrial Core Box 300mm')[0]
    assert new.current_stock == Decimal('40')
    assert new.weight == Decimal('6.250')
    assert new.type == ItemType.FINISHED_GOOD and new.unit_of_measure == 'pcs'
    assert new.total_weight == Decimal('250.000')
    entry = ledger_for(db, new.id)[0]
    assert entry.transaction_type == TransactionType.IN and entry.quantity_changed == Decimal('40')


def test_same_name_same_weight_adds_to_stock(web, db, item):
    item.weight = Decimal('4.8')
    db.commit()
    web.post('/add-inventory/', {'name': 'Test GI Core Box', 'quantity': '15', 'weight': '4.800'})
    updated = fresh(db, Item, item.id)
    assert updated.current_stock == Decimal('35') and updated.weight == Decimal('4.800')


def test_same_name_different_weight_is_a_separate_product(web, db, item):
    item.weight = Decimal('3.5')
    db.commit()
    web.post('/add-inventory/', {'name': 'Test GI Core Box', 'quantity': '25', 'weight': '5.200'})
    by_weight = {i.weight: i for i in items_named(db, 'Test GI Core Box')}
    assert set(by_weight) == {Decimal('3.500'), Decimal('5.200')}
    assert by_weight[Decimal('3.500')].current_stock == Decimal('20')
    assert by_weight[Decimal('5.200')].current_stock == Decimal('25')


def test_table_columns(web, db, item):
    item.weight = Decimal('3.5')
    db.commit()
    page = web.get('/add-inventory/').text
    for text in ('All Products Inventory Details', 'Test GI Core Box', 'Name of Product', 'Quantity', 'Action'):
        assert text in page
    for text in ('<th class="px-3 py-3.5">Weight</th>', 'Classification', 'Total Weight on Hand',
                 'Total Stock Weight', 'Total Batch Weight'):
        assert text not in page


def test_remove_stock(web, db, item):
    res = web.post('/add-inventory/', {'action': 'remove_stock', 'item_id': item.id, 'quantity': '5',
                                       'reason': 'Customer Dispatch / Sale'})
    assert res.status_code == 303
    assert fresh(db, Item, item.id).current_stock == Decimal('15')
    entry = ledger_for(db, item.id, transaction_type=TransactionType.OUT)[0]
    assert entry.quantity_changed == Decimal('-5') and entry.generic_reference_id == 'STOCK-REMOVAL'
    assert entry.narration == 'Customer Dispatch / Sale'


def test_remove_more_than_stock_fails(web, db, item):
    web.post('/add-inventory/', {'action': 'remove_stock', 'item_id': item.id, 'quantity': '50'})
    assert fresh(db, Item, item.id).current_stock == Decimal('20')
    assert 'Only 20' in web.get('/add-inventory/').text


def test_remove_stock_by_name(web, db, item):
    web.post('/add-inventory/', {'action': 'remove_stock', 'name': 'test gi core box', 'quantity': '8'})
    assert fresh(db, Item, item.id).current_stock == Decimal('12')


def test_remove_stock_by_name_and_weight(web, db):
    box1 = f.item(db, 'Precision Casting Box', stock='20', weight='3.5').id
    box2 = f.item(db, 'Precision Casting Box', stock='30', weight='5.2').id
    web.post('/add-inventory/', {'action': 'remove_stock', 'name': 'Precision Casting Box', 'weight': '3.500', 'quantity': '6'})
    assert fresh(db, Item, box1).current_stock == Decimal('14')
    assert fresh(db, Item, box2).current_stock == Decimal('30')
    page = web.get('/add-inventory/').text
    assert 'Reason for Stock Removal' not in page and 'Reason for Removal' not in page


def test_delete_zero_stock_product(web, db):
    zero = f.item(db, 'Zero Stock Core Box', weight='2.5').id
    assert web.post('/add-inventory/', {'action': 'delete_product', 'item_id': zero}).status_code == 303
    assert fresh(db, Item, zero) is None  # nothing references it, so it is really deleted
    assert 'has been completely removed from inventory' in web.get('/add-inventory/').text
    assert 'Zero Stock Core Box' not in web.get('/add-inventory/').text


def test_delete_zero_stock_product_with_history_is_hidden(web, db):
    box = f.item(db, 'Historic Box', stock='5').id
    web.post('/add-inventory/', {'action': 'remove_stock', 'item_id': box, 'quantity': '5'})
    web.post('/add-inventory/', {'action': 'delete_product', 'item_id': box})
    kept = fresh(db, Item, box)
    assert kept is not None and kept.is_active is False  # ledger history keeps the row
    assert len(ledger_for(db, box)) == 1


def test_delete_product_with_stock_fails(web, db, item):
    web.post('/add-inventory/', {'action': 'delete_product', 'item_id': item.id})
    kept = fresh(db, Item, item.id)
    assert kept.is_active and kept.current_stock == Decimal('20')


def test_zero_stock_hidden_from_list_but_kept_in_dropdown(web, db, item):
    f.item(db, 'Empty Core Box')
    page = web.get('/add-inventory/').text
    assert page.count('data-unit="pcs">Empty Core Box</option>') == 1
    assert 'product-name">Empty Core Box' not in page
    assert 'title="Empty Core Box"' not in page


def test_remove_to_zero_keeps_product_for_restocking(web, db):
    box = f.item(db, 'Depletable Box', stock='10').id
    web.post('/add-inventory/', {'action': 'remove_stock', 'item_id': box, 'quantity': '10'})
    kept = fresh(db, Item, box)
    assert kept.is_active and kept.current_stock == Decimal('0')

    page = web.get('/add-inventory/').text
    assert 'Stock is now zero' in page
    assert 'data-unit="pcs">Depletable Box</option>' in page
    assert 'product-name">Depletable Box' not in page

    web.post('/add-inventory/', {'action': 'add_stock', 'name': 'Depletable Box', 'quantity': '7'})
    assert len(items_named(db, 'Depletable Box')) == 1
    assert fresh(db, Item, box).current_stock == Decimal('7')
    assert 'product-name">Depletable Box' in web.get('/add-inventory/').text


def test_edit_quantity_to_zero_keeps_product(web, db):
    box = f.item(db, 'Zero Out Box', stock='5', weight='3').id
    web.post('/add-inventory/', {'action': 'edit_product', 'item_id': box, 'name': 'Zero Out Box', 'quantity': '0', 'weight': '3.000'})
    kept = fresh(db, Item, box)
    assert kept.is_active and kept.current_stock == Decimal('0')
    assert 'data-unit="pcs">Zero Out Box</option>' in web.get('/add-inventory/').text


def test_edit_product(web, db, item):
    web.post('/add-inventory/', {'action': 'edit_product', 'item_id': item.id, 'name': 'Corrected GI Core Box 110mm',
                                 'quantity': '35', 'weight': '4.250'})
    edited = fresh(db, Item, item.id)
    assert (edited.name, edited.current_stock, edited.weight) == ('Corrected GI Core Box 110mm', Decimal('35'), Decimal('4.250'))
    entry = ledger_for(db, item.id, generic_reference_id='EDIT-CORRECTION')[0]
    assert entry.quantity_changed == Decimal('15') and entry.transaction_type == TransactionType.IN


def test_edit_rejects_negative_values(web, db, item):
    web.post('/add-inventory/', {'action': 'edit_product', 'item_id': item.id, 'name': 'Negative Stock Test',
                                 'quantity': '-10', 'weight': '3.000'})
    kept = fresh(db, Item, item.id)
    assert kept.name == 'Test GI Core Box' and kept.current_stock == Decimal('20')


def test_edit_allows_new_name_and_blocks_duplicate(web, db, item):
    other = f.item(db, 'Other Box', stock='3').id
    web.post('/add-inventory/', {'action': 'edit_product', 'item_id': item.id, 'name': 'Test GI Core Bx', 'quantity': '20'})
    assert fresh(db, Item, item.id).name == 'Test GI Core Bx'
    web.post('/add-inventory/', {'action': 'edit_product', 'item_id': other, 'name': 'test gi core bx', 'quantity': '3'})
    assert fresh(db, Item, other).name == 'Other Box'
    assert 'already exists' in web.get('/add-inventory/').text


def test_edit_button_and_modal(web, item):
    page = web.get('/add-inventory/').text
    for text in ('openEditProductModal', 'editProductModal', 'Edit Product Details'):
        assert text in page


def test_cards_show_each_box_total(web, db, item):
    page = web.get('/add-inventory/').text
    assert 'Test GI Core Box' in page and '20' in page and 'Total Stock' in page
    assert 'Total Units in Stock' not in page
    f.item(db, 'Precision Cast Box', stock='35', weight='5.2')
    f.item(db, 'Heavy Duty Core Box', stock='12', weight='9.8')
    page = web.get('/add-inventory/').text
    for text in ('Test GI Core Box', 'Precision Cast Box', 'Heavy Duty Core Box', '35', '12'):
        assert text in page


def test_add_stock_by_item_id_keeps_raw_and_finished_apart(web, db):
    raw = f.item(db, 'Copper', type=ItemType.RAW_MATERIAL, stock='1.5').id
    finished = f.item(db, 'Copper', stock='4').id
    web.post('/add-inventory/', {'item_id': raw, 'quantity': '0.25'})
    assert fresh(db, Item, raw).current_stock == Decimal('1.75')
    assert fresh(db, Item, finished).current_stock == Decimal('4')


def test_finished_goods_reject_fractional_pieces(web, db, item):
    for data in ({'item_id': item.id, 'quantity': '1.5'},
                 {'action': 'remove_stock', 'item_id': item.id, 'quantity': '0.5'},
                 {'action': 'edit_product', 'item_id': item.id, 'name': 'Test GI Core Box', 'quantity': '2.5'},
                 {'action': 'add_product', 'type': 'Finished Good', 'name': 'Half Box', 'quantity': '0.5'},
                 {'name': 'Brand New Box', 'quantity': '3.5'}):
        web.post('/add-inventory/', data)
    assert fresh(db, Item, item.id).current_stock == Decimal('20')
    assert not items_named(db, 'Half Box') and not items_named(db, 'Brand New Box')


# ---------------------------------------------------------------------------
# "New Product" form
# ---------------------------------------------------------------------------
def test_new_product_form_is_shown(web):
    page = web.get('/add-inventory/').text
    assert 'name="action" value="add_product"' in page
    assert 'Finished Good' in page and 'Raw Material' in page


def test_create_finished_good_in_pieces(web, db):
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Finished Good', 'name': 'NQ Box', 'quantity': '12'})
    new = items_named(db, 'NQ Box')[0]
    assert (new.type, new.unit_of_measure, new.current_stock) == (ItemType.FINISHED_GOOD, 'pcs', Decimal('12'))
    assert ledger_for(db, new.id, generic_reference_id='OPENING-STOCK')[0].quantity_changed == Decimal('12')


def test_create_raw_material_in_tonnes(web, db):
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Raw Material', 'name': 'MS Steel', 'quantity': '2.75'})
    new = items_named(db, 'MS Steel')[0]
    assert (new.type, new.unit_of_measure, new.current_stock) == (ItemType.RAW_MATERIAL, 't', Decimal('2.75'))
    assert '2.75 tonnes' in web.get('/add-inventory/').text


def test_unit_cannot_be_overridden(web, db):
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Raw Material', 'name': 'Zinc', 'quantity': '1',
                                 'unit_of_measure': 'pcs'})
    assert items_named(db, 'Zinc')[0].unit_of_measure == 't'


def test_blank_quantity_creates_product_without_ledger(web, db):
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Finished Good', 'name': 'Empty Box', 'quantity': ''})
    new = items_named(db, 'Empty Box')[0]
    assert new.current_stock == Decimal('0') and ledger_for(db, new.id) == []


def test_same_name_same_type_is_rejected(web, db):
    f.item(db, 'BQ Box', stock='3')
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Finished Good', 'name': 'bq box', 'quantity': '5'})
    assert len(items_named(db, 'BQ Box')) == 1
    assert 'Use Add Stock to increase its quantity' in web.get('/add-inventory/').text


def test_same_name_other_type_is_allowed(web, db):
    f.item(db, 'Copper', stock='3')
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Raw Material', 'name': 'Copper', 'quantity': '1'})
    assert {i.type for i in items_named(db, 'Copper')} == {ItemType.FINISHED_GOOD, ItemType.RAW_MATERIAL}


@pytest.mark.parametrize('data', [
    {'type': 'Gadget', 'name': 'X', 'quantity': '1'},
    {'type': 'Finished Good', 'name': '', 'quantity': '1'},
    {'type': 'Finished Good', 'name': 'X', 'quantity': 'abc'},
    {'type': 'Raw Material', 'name': 'X', 'quantity': '-1'},
])
def test_invalid_new_product_input_is_rejected(web, db, data):
    res = web.post('/add-inventory/', {'action': 'add_product', **data})
    assert res.status_code == 303
    db.rollback()
    assert db.scalar(select(func.count(Item.id))) == 0


def test_new_product_with_zero_stock_name_restocks_it(web, db):
    box = f.item(db, 'Restock Box').id
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Finished Good', 'name': 'Restock Box', 'quantity': '9'})
    assert len(items_named(db, 'Restock Box')) == 1
    assert fresh(db, Item, box).current_stock == Decimal('9')
    assert ledger_for(db, box, generic_reference_id='RESTOCK')


def test_new_product_brings_back_hidden_product(web, db):
    box = f.item(db, 'Hidden Box', active=False).id
    web.post('/add-inventory/', {'action': 'add_product', 'type': 'Finished Good', 'name': 'Hidden Box', 'quantity': '2'})
    back = fresh(db, Item, box)
    assert back.is_active and back.current_stock == Decimal('2')
