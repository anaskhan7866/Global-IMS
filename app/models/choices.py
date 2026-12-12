"""Fixed choices stored as text columns, and quantity formatting."""

from decimal import Decimal


class ItemType:
    RAW_MATERIAL = 'Raw Material'
    FINISHED_GOOD = 'Finished Good'
    values = (RAW_MATERIAL, FINISHED_GOOD)


class UnitOfMeasure:
    KILOGRAM = 'kg'
    GRAM = 'g'
    LITER = 'l'
    MILLILITER = 'ml'
    METER = 'm'
    PIECE = 'pcs'
    BOX = 'box'
    TONNE = 't'
    ROLL = 'roll'


class ContactType:
    VENDOR = 'Vendor'
    CLIENT = 'Client'
    values = (VENDOR, CLIENT)


class TransactionType:
    IN = 'In'
    OUT = 'Out'
    MANUFACTURED = 'Manufactured'
    values = (IN, OUT, MANUFACTURED)


class PurchaseOrderStatus:
    PENDING = 'Pending'
    DELIVERED = 'Delivered'
    values = (PENDING, DELIVERED)


# Each item type is measured in exactly one unit.
TYPE_UNITS = {
    ItemType.FINISHED_GOOD: UnitOfMeasure.PIECE,
    ItemType.RAW_MATERIAL: UnitOfMeasure.TONNE,
}
UNIT_LABELS = {
    UnitOfMeasure.PIECE: 'pcs',
    UnitOfMeasure.TONNE: 'tonnes',
}
WHOLE_NUMBER_UNITS = {UnitOfMeasure.PIECE, UnitOfMeasure.BOX}


def default_unit_for(item_type) -> str:
    return TYPE_UNITS.get(item_type, UnitOfMeasure.PIECE)


def format_quantity(value, unit=None) -> str:
    """Format a stock quantity: whole numbers for pieces, up to 3 decimals for tonnes."""
    if value is None:
        return '0'
    value = Decimal(value)
    if unit in WHOLE_NUMBER_UNITS:
        value = value.quantize(Decimal('1'))
    else:
        value = value.quantize(Decimal('0.001'))
    text = format(value.normalize(), 'f')
    return '0' if text in ('-0', '') else text
