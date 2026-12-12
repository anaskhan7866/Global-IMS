"""Append-only stock ledger: entries can never be changed or deleted."""

import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, Text, event
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.core.database import Base, utcnow
from app.models.columns import created_column
from app.models.contacts import Contact
from app.models.inventory import Item


class ImmutableLedgerError(Exception):
    """Raised on any attempt to change or remove an InventoryLedger entry."""


class InventoryLedger(Base):
    """
    Append-only audit ledger of every stock movement. Entries can never be updated or
    deleted, neither one by one nor in bulk (enforced below).
    """
    __tablename__ = 'inventory_ledger'
    __table_args__ = (
        Index('ix_ledger_item_ts', 'item_id', 'timestamp'),
        Index('ix_ledger_type_ts', 'transaction_type', 'timestamp'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey('item.id', ondelete='RESTRICT'), nullable=False)
    quantity_changed: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    transaction_type: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey('contact.id', ondelete='RESTRICT'), nullable=True)
    generic_reference_id: Mapped[str] = mapped_column(String(100), default='', index=True, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal('0.0000'), nullable=False)
    selling_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal('0.0000'), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(16, 4), default=Decimal('0.0000'), nullable=False)
    narration: Mapped[str] = mapped_column(Text, default='', nullable=False)
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True, nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()

    item: Mapped[Item] = relationship()
    contact: Mapped[Contact | None] = relationship()

    def __str__(self) -> str:
        sign = "+" if self.quantity_changed > 0 else ""
        return (
            f"{self.transaction_type} | {self.item.name}: {sign}{self.quantity_changed} "
            f"(Ref: {self.generic_reference_id or 'N/A'})"
        )


@event.listens_for(InventoryLedger, 'before_insert')
def _ledger_default_total(_mapper, _connection, target: InventoryLedger) -> None:
    if target.unit_cost and target.quantity_changed and not target.total_cost:
        target.total_cost = abs(Decimal(target.quantity_changed)) * Decimal(target.unit_cost)


@event.listens_for(InventoryLedger, 'before_update')
def _ledger_no_update(*_args) -> None:
    raise ImmutableLedgerError("Append-Only Violation: InventoryLedger records are immutable and cannot be updated.")


@event.listens_for(InventoryLedger, 'before_delete')
def _ledger_no_delete(*_args) -> None:
    raise ImmutableLedgerError("Audit Preservation Violation: InventoryLedger records cannot be deleted.")


@event.listens_for(Session, 'do_orm_execute')
def _ledger_no_bulk_changes(state) -> None:
    """Block bulk UPDATE / DELETE statements against the ledger table."""
    if state.is_update or state.is_delete:
        table = getattr(state.statement, 'table', None)
        if table is not None and getattr(table, 'name', None) == InventoryLedger.__tablename__:
            raise ImmutableLedgerError("Append-Only Violation: bulk changes to InventoryLedger are prohibited.")
