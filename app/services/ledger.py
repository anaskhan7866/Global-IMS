"""
Stock movement services. Each one runs all-or-nothing (a savepoint inside the caller's
transaction), locks the item rows it changes, and appends to the immutable ledger.
The caller commits.
"""

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.database import atomic
from app.models import (
    BillOfMaterials, BOMComponent, Contact, Employee, InventoryLedger, Item, ItemType,
    ProductionLog, TransactionType,
)


class ValidationError(Exception):
    """Invalid input for a stock operation."""


class InsufficientStockError(Exception):
    """More quantity was requested than is physically on hand."""

    def __init__(self, message: str, item_name: str = "", required_qty=None, available_qty=None):
        super().__init__(message)
        self.message = message
        self.item_name = item_name
        self.required_qty = required_qty
        self.available_qty = available_qty

    def __str__(self) -> str:
        return self.message


class BOMNotFoundError(Exception):
    """No active Bill of Materials exists for the finished good."""


def lock_item(db: Session, item_id: int) -> Item:
    """Load an item with a row lock (SELECT ... FOR UPDATE) and fresh values."""
    return db.scalars(
        select(Item).where(Item.id == item_id).with_for_update().execution_options(populate_existing=True)
    ).one()


def process_purchase_order(db: Session, vendor: Contact, item: Item, quantity, unit_price,
                           reference_id: str = "", timestamp=None) -> InventoryLedger:
    """Receive purchased stock, update the moving weighted average cost, record the receipt."""
    quantity = Decimal(str(quantity))
    unit_price = Decimal(str(unit_price))
    if quantity <= 0:
        raise ValidationError("Purchase quantity must be strictly greater than zero.")
    if unit_price < 0:
        raise ValidationError("Purchase unit price cannot be negative.")

    with atomic(db):
        locked = lock_item(db, item.id)
        old_stock = Decimal(locked.current_stock)
        old_value = old_stock * Decimal(locked.moving_average_cost)
        purchase_value = quantity * unit_price
        new_stock = old_stock + quantity
        new_wac = (old_value + purchase_value) / new_stock if new_stock > 0 else unit_price

        locked.current_stock = new_stock
        locked.moving_average_cost = new_wac.quantize(Decimal('0.0001'))

        entry = InventoryLedger(
            item=locked, quantity_changed=quantity, transaction_type=TransactionType.IN, contact=vendor,
            generic_reference_id=reference_id, unit_cost=unit_price, total_cost=purchase_value,
            narration=f"Purchase receipt from {vendor.company_name} (PO Ref: {reference_id or 'N/A'})",
        )
        if timestamp:
            entry.timestamp = timestamp
        db.add(entry)
        db.flush()
    return entry


def process_manufacturing_order(db: Session, finished_good: Item, quantity_to_build, reference_id: str = "",
                                employee: Employee | None = None) -> dict[str, Any]:
    """Build finished goods from the active BOM: consume raw materials, add output, log the work."""
    quantity_to_build = Decimal(str(quantity_to_build))
    if quantity_to_build <= 0:
        raise ValidationError("Manufacturing quantity to build must be strictly greater than zero.")
    if finished_good.type != ItemType.FINISHED_GOOD:
        raise ValidationError(f"Item '{finished_good.name}' is not classified as a Finished Good.")
    if employee is not None and quantity_to_build != quantity_to_build.to_integral_value():
        raise ValidationError("Production log quantity must be a whole number of units.")

    bom = db.scalars(
        select(BillOfMaterials)
        .where(BillOfMaterials.finished_good_id == finished_good.id, BillOfMaterials.is_active.is_(True))
        .options(selectinload(BillOfMaterials.components).selectinload(BOMComponent.raw_material))
        .order_by(BillOfMaterials.version)
        .limit(1)
    ).first()
    if not bom:
        raise BOMNotFoundError(f"No active Bill of Materials found for finished good '{finished_good.name}'.")
    components = list(bom.components)
    if not components:
        raise ValidationError(f"Bill of Materials for '{finished_good.name}' does not contain any active components.")

    # Gross requirement per component, including the scrap factor
    required: dict[int, Decimal] = {}
    for comp in components:
        scrap = Decimal('1') + Decimal(comp.scrap_percentage) / Decimal('100')
        required[comp.raw_material_id] = (Decimal(comp.quantity) * quantity_to_build * scrap).quantize(Decimal('0.0001'))

    with atomic(db):
        # Lock raw materials in id order so two builds can never deadlock each other.
        locked = {
            item.id: item for item in db.scalars(
                select(Item).where(Item.id.in_(sorted(required))).order_by(Item.id)
                .with_for_update().execution_options(populate_existing=True)
            )
        }
        for comp in components:
            rm = locked[comp.raw_material_id]
            needed = required[comp.raw_material_id]
            if Decimal(rm.current_stock) < needed:
                raise InsufficientStockError(
                    f"Insufficient stock for raw material '{rm.name}'. "
                    f"Required: {needed:.4f} {rm.unit_of_measure}, "
                    f"Available: {Decimal(rm.current_stock):.4f} {rm.unit_of_measure}",
                    item_name=rm.name, required_qty=needed, available_qty=rm.current_stock,
                )

        total_cost = Decimal('0.0000')
        consumed = []
        for comp in components:
            rm = locked[comp.raw_material_id]
            needed = required[comp.raw_material_id]
            unit_cost = Decimal(rm.moving_average_cost)
            cost = (needed * unit_cost).quantize(Decimal('0.0001'))
            total_cost += cost
            rm.current_stock = Decimal(rm.current_stock) - needed
            out = InventoryLedger(
                item=rm, quantity_changed=-needed, transaction_type=TransactionType.OUT, unit_cost=unit_cost,
                total_cost=cost, generic_reference_id=reference_id,
                narration=(f"Consumed {needed:.4f} {rm.unit_of_measure} for manufacturing {quantity_to_build} "
                           f"{finished_good.name} (WO Ref: {reference_id or 'N/A'})"),
            )
            db.add(out)
            db.flush()
            consumed.append({'raw_material': rm, 'quantity_consumed': needed, 'unit_cost': unit_cost,
                             'total_cost': cost, 'ledger_id': out.id})

        fg = lock_item(db, finished_good.id)
        unit_cost = (total_cost / quantity_to_build).quantize(Decimal('0.0001'))
        old_stock = Decimal(fg.current_stock)
        old_value = old_stock * Decimal(fg.moving_average_cost)
        new_stock = old_stock + quantity_to_build
        fg.moving_average_cost = ((old_value + total_cost) / new_stock).quantize(Decimal('0.0001')) if new_stock > 0 else unit_cost
        fg.current_stock = new_stock

        fg_entry = InventoryLedger(
            item=fg, quantity_changed=quantity_to_build, transaction_type=TransactionType.MANUFACTURED,
            unit_cost=unit_cost, total_cost=total_cost, generic_reference_id=reference_id,
            narration=f"Manufactured {quantity_to_build} {fg.name} via BOM v{bom.version} (WO Ref: {reference_id or 'N/A'})",
        )
        db.add(fg_entry)

        production_log = None
        if employee is not None:
            production_log = ProductionLog(employee=employee, item=fg, quantity=int(quantity_to_build))
            db.add(production_log)
        db.flush()

    return {
        'finished_good': fg,
        'quantity_built': quantity_to_build,
        'unit_production_cost': unit_cost,
        'total_production_cost': total_cost,
        'consumed_components': consumed,
        'output_ledger_id': fg_entry.id,
        'production_log': production_log,
    }


def process_sales_order(db: Session, client: Contact, item: Item, quantity, selling_price,
                        reference_id: str = "", timestamp=None) -> dict[str, Any]:
    """Dispatch sold stock to a client, compute COGS and revenue, record the outward entry."""
    quantity = Decimal(str(quantity))
    selling_price = Decimal(str(selling_price))
    if quantity <= 0:
        raise ValidationError("Sales order quantity must be strictly greater than zero.")
    if selling_price < 0:
        raise ValidationError("Selling price cannot be negative.")

    with atomic(db):
        locked = lock_item(db, item.id)
        stock = Decimal(locked.current_stock)
        if stock < quantity:
            raise InsufficientStockError(
                f"Insufficient stock for '{locked.name}'. Requested: {quantity:.4f} {locked.unit_of_measure}, "
                f"Available: {stock:.4f} {locked.unit_of_measure}",
                item_name=locked.name, required_qty=quantity, available_qty=stock,
            )
        unit_cost = Decimal(locked.moving_average_cost)
        cogs = (quantity * unit_cost).quantize(Decimal('0.0001'))
        revenue = (quantity * selling_price).quantize(Decimal('0.0001'))
        locked.current_stock = stock - quantity

        entry = InventoryLedger(
            item=locked, quantity_changed=-quantity, transaction_type=TransactionType.OUT, contact=client,
            generic_reference_id=reference_id, unit_cost=unit_cost, selling_price=selling_price, total_cost=cogs,
            narration=(f"Dispatched {quantity:.4f} {locked.unit_of_measure} to {client.company_name} "
                       f"(SO Ref: {reference_id or 'N/A'})"),
        )
        if timestamp:
            entry.timestamp = timestamp
        db.add(entry)
        db.flush()

    return {
        'revenue': revenue,
        'cogs': cogs,
        'gross_profit': (revenue - cogs).quantize(Decimal('0.0001')),
        'quantity': quantity,
        'unit_selling_price': selling_price,
        'unit_cost': unit_cost,
        'remaining_stock': locked.current_stock,
        'ledger_id': entry.id,
    }
