"""Relational integrity of the catalog, BOM and contacts."""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import BillOfMaterials, BOMComponent, Contact, ContactType, Item, ItemType
from tests import factories as f


@pytest.fixture
def catalog(db):
    vendor = f.contact(db, 'Steel Suppliers Inc', contact_person='David Miller', email='procurement@steelsuppliers.com',
                       phone='+1-555-0199', GST_number='07aabcs1429b1z1 ', address='Industrial Area Phase 2, New Delhi')
    raw = f.item(db, 'Galvanized Iron Sheet', type=ItemType.RAW_MATERIAL, stock='100', cost='45.5')
    finished = f.item(db, 'GI Core Box')
    return vendor, raw, finished


def test_bom_creation_and_relational_queries(db, catalog):
    _, raw, finished = catalog
    bom = f.bom(db, finished)
    f.component(db, bom, raw, '2', scrap='1.00')

    found = db.scalars(select(BillOfMaterials).where(BillOfMaterials.finished_good_id == finished.id,
                                                     BillOfMaterials.version == '1.0')).one()
    assert found.finished_good.name == 'GI Core Box'
    assert len(found.components) == 1
    comp = found.components[0]
    assert comp.raw_material.name == 'Galvanized Iron Sheet'
    assert comp.quantity == Decimal('2.0000')
    assert comp.scrap_percentage == Decimal('1.00')


def test_vendor_record_integrity(db, catalog):
    vendor = db.scalars(select(Contact).where(Contact.company_name == 'Steel Suppliers Inc')).one()
    assert vendor.type == ContactType.VENDOR
    assert vendor.GST_number == '07AABCS1429B1Z1'  # trimmed and upper-cased on save
    assert vendor.is_active


def test_duplicate_bom_version_constraint(db, catalog):
    _, _, finished = catalog
    f.bom(db, finished, '1.0')
    with pytest.raises(IntegrityError):
        f.bom(db, finished, '1.0')


def test_duplicate_raw_material_in_same_bom_constraint(db, catalog):
    _, raw, finished = catalog
    bom = f.bom(db, finished, '2.0')
    f.component(db, bom, raw, '2')
    with pytest.raises(IntegrityError):
        db.add(BOMComponent(bom_id=bom.id, raw_material_id=raw.id, quantity=Decimal('4')))
        db.commit()


def test_unit_follows_type(db):
    finished = f.item(db, 'Box A', type=ItemType.FINISHED_GOOD)
    raw = f.item(db, 'Steel', type=ItemType.RAW_MATERIAL)
    assert finished.unit_of_measure == 'pcs' and finished.unit_label == 'pcs'
    assert raw.unit_of_measure == 't' and raw.unit_label == 'tonnes'
    raw.type = ItemType.FINISHED_GOOD
    db.commit()
    assert raw.unit_of_measure == 'pcs'


def test_stock_display(db):
    assert f.item(db, 'Box', stock='120').stock_display == '120'
    assert f.item(db, 'Steel', type=ItemType.RAW_MATERIAL, stock='2.5').stock_display == '2.5'
    assert f.item(db, 'Zinc', type=ItemType.RAW_MATERIAL, stock='0').stock_display == '0'


def test_check_constraints_block_negative_stock(db):
    with pytest.raises(IntegrityError):
        db.add(Item(name='Bad', type=ItemType.FINISHED_GOOD, current_stock=Decimal('-1'), description=''))
        db.commit()
