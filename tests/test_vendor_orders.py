"""Vendor orders: intake, editing, removal, order date / location and filters."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.database import localdate
from app.models import Contact, ContactType, PurchaseOrder
from tests import factories as f


@pytest.fixture
def setup(db):
    item = f.item(db, 'Test GI Core Box', stock='20', cost='50')
    vendor = f.contact(db, 'Apex Metals Ltd', GST_number='07AABCS9999Z1Z5')
    f.order(db, vendor, item, 50, f.days_ahead(7))
    f.order(db, vendor, item, 100, f.days_ahead(14))
    return {'item': item, 'vendor': vendor}


def order_for(db, company_name):
    db.rollback()
    return db.scalars(select(PurchaseOrder).join(PurchaseOrder.vendor)
                      .where(Contact.company_name == company_name)).first()


def test_list_shows_orders_with_relations(web, setup):
    orders = web.get('/vendor-orders/').context['purchase_orders']
    assert len(orders) == 2
    assert orders[0].vendor.company_name and orders[0].item.name and orders[0].quantity and orders[0].expected_delivery_date


def test_overdue_highlight(web, db, setup):
    f.order(db, setup['vendor'], setup['item'], 25, f.days_ago(3))
    page = web.get('/vendor-orders/')
    assert page.template.name == 'vendor_orders/list.html'
    for text in ('Apex Metals Ltd', 'Due', 'bg-rose-950/20'):
        assert text in page.text


def test_add_and_remove_order(web, db, setup):
    future = f.days_ahead(5).isoformat()
    res = web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'Steel Corp', 'box_name': 'Test GI Core Box',
                                       'quantity': '8', 'weight': '7.500', 'expected_delivery_date': future})
    assert res.status_code == 303
    order = order_for(db, 'Steel Corp')
    assert order.quantity == 8
    assert order.item_id == setup['item'].id
    assert order.item.weight == Decimal('7.500')  # zero weight back-filled
    assert order.expected_delivery_date.isoformat() == future

    page = web.get('/vendor-orders/').text
    for text in ('Steel Corp', 'Test GI Core Box', 'openRemoveOrderModal', 'openEditOrderModal', 'editOrderModal'):
        assert text in page
    for text in ('<th scope="col" class="px-3 py-3.5">Weight</th>', 'Total Boxes Demanded', 'openAddVendorModal', 'openDeliverModal'):
        assert text not in page

    order_id = order.id
    assert web.post('/vendor-orders/', {'action': 'remove_order', 'order_id': order_id}).status_code == 303
    db.rollback()
    assert db.get(PurchaseOrder, order_id) is None


def test_edit_order(web, db, setup):
    web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'Original Corp', 'box_name': 'Original Box',
                                 'weight': '6.000', 'quantity': '10', 'expected_delivery_date': f.days_ahead(3).isoformat()})
    order = order_for(db, 'Original Corp')
    assert order.quantity == 10 and order.item.weight == Decimal('6.000')
    order_id = order.id

    new_date = f.days_ahead(14).isoformat()
    res = web.post('/vendor-orders/', {'action': 'edit_order', 'order_id': order_id, 'company_name': 'Apex Electricals Updated',
                                       'box_name': 'Super Core Box', 'weight': '8.250', 'quantity': '45',
                                       'expected_delivery_date': new_date})
    assert res.status_code == 303
    db.rollback()
    order = db.get(PurchaseOrder, order_id)
    assert order.vendor.company_name == 'Apex Electricals Updated'
    assert order.item.name == 'Super Core Box'
    assert order.item.weight == Decimal('8.250')
    assert order.quantity == 45
    assert order.expected_delivery_date.isoformat() == new_date

    page = web.get('/vendor-orders/').text
    for text in ('Apex Electricals Updated', 'Super Core Box', '45', 'openEditOrderModal', 'editOrderModal'):
        assert text in page
    assert 'Total Boxes Demanded' not in page


def test_new_company_created_on_the_fly(web, db, setup):
    web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'Precision Engineering Works',
                                 'box_name': 'New Cast Box', 'quantity': '25',
                                 'expected_delivery_date': f.days_ahead(10).isoformat()})
    vendor = db.scalars(select(Contact).where(Contact.company_name == 'Precision Engineering Works')).one()
    assert vendor.type == ContactType.VENDOR
    order = order_for(db, 'Precision Engineering Works')
    assert order.quantity == 25 and order.item.name == 'New Cast Box'


def test_order_date_and_optional_location(web, db, setup):
    today = localdate()
    delivery = f.days_ahead(7).isoformat()
    past = f.days_ago(4).isoformat()
    web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'Located Corp', 'location': '  Nagpur Site 4  ',
                                 'box_name': 'Test GI Core Box', 'quantity': '5', 'order_date': past,
                                 'expected_delivery_date': delivery})
    order = order_for(db, 'Located Corp')
    assert order.order_date.isoformat() == past
    assert order.location == 'Nagpur Site 4'
    order_id = order.id

    web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'No Location Corp', 'box_name': 'Test GI Core Box',
                                 'quantity': '3', 'expected_delivery_date': delivery})
    plain = order_for(db, 'No Location Corp')
    assert plain.location == '' and plain.order_date == today

    new_order_date = f.days_ago(1).isoformat()
    web.post('/vendor-orders/', {'action': 'edit_order', 'order_id': order_id, 'company_name': 'Located Corp', 'location': '',
                                 'box_name': 'Test GI Core Box', 'quantity': '5', 'order_date': new_order_date,
                                 'expected_delivery_date': delivery})
    db.rollback()
    order = db.get(PurchaseOrder, order_id)
    assert order.order_date.isoformat() == new_order_date and order.location == ''

    page = web.get('/vendor-orders/').text
    assert 'Order Date' in page and new_order_date in page


def test_filters(web, db, setup):
    db.query(PurchaseOrder).delete()
    db.commit()
    zenith = f.contact(db, 'Zenith Mining')
    overdue = f.order(db, setup['vendor'], setup['item'], 11, f.days_ago(2), order_date=f.days_ago(20), location='Nagpur').id
    upcoming = f.order(db, zenith, setup['item'], 22, f.days_ahead(5), order_date=f.days_ago(2), location='Raipur').id

    def ids(params):
        res = web.get('/vendor-orders/', params=params)
        assert res.status_code == 200
        return {o.id for o in res.context['purchase_orders']}

    assert ids({}) == {overdue, upcoming}
    assert ids({'vendor': 'zenith'}) == {upcoming}
    assert ids({'location': 'nagp'}) == {overdue}
    assert ids({'box': 'Test GI Core Box'}) == {overdue, upcoming}
    assert ids({'box': 'Nonexistent Box'}) == set()
    assert ids({'status': 'due'}) == {overdue}
    assert ids({'status': 'upcoming'}) == {upcoming}
    assert ids({'order_from': f.days_ago(5).isoformat()}) == {upcoming}
    assert ids({'order_to': f.days_ago(10).isoformat()}) == {overdue}
    assert ids({'order_from': 'not-a-date', 'status': 'bogus'}) == {overdue, upcoming}
    assert ids({'vendor': '100%_'}) == set()  # LIKE wildcards are matched literally

    page = web.get('/vendor-orders/', params={'vendor': 'nobody-matches'}).text
    assert 'No Orders Match These Filters' in page and 'Clear Filters' in page


def test_duplicate_vendor_names_do_not_crash(web, db, setup):
    f.contact(db, 'apex metals ltd')  # same name, different case
    res = web.post('/vendor-orders/', {'action': 'add_order', 'company_name': 'APEX METALS LTD', 'box_name': 'Test GI Core Box',
                                       'quantity': '4', 'expected_delivery_date': f.days_ahead(3).isoformat()})
    assert res.status_code == 303
