"""Products and their bills of materials."""

import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, event
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.choices import UNIT_LABELS, WHOLE_NUMBER_UNITS, ItemType, UnitOfMeasure, default_unit_for, format_quantity
from app.models.columns import created_column, updated_column


class Item(Base):
    """Raw materials and finished goods, with live stock balance and moving average cost."""
    __tablename__ = 'item'
    __table_args__ = (
        CheckConstraint('current_stock >= 0', name='item_current_stock_non_negative'),
        CheckConstraint('weight >= 0', name='item_weight_non_negative'),
        CheckConstraint('moving_average_cost >= 0', name='item_moving_avg_cost_non_negative'),
        Index('ix_item_type_name', 'type', 'name'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(20), default=ItemType.RAW_MATERIAL, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default='', nullable=False)
    unit_of_measure: Mapped[str] = mapped_column(String(20), default=UnitOfMeasure.PIECE, nullable=False)
    current_stock: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal('0.0000'), nullable=False)
    weight: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal('0.000'), nullable=False)
    moving_average_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal('0.0000'), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()
    updated_at: Mapped[datetime.datetime] = updated_column()

    @property
    def total_weight(self) -> Decimal:
        """Total weight of on-hand stock in kilograms."""
        if self.weight and self.current_stock:
            return (Decimal(self.current_stock) * Decimal(self.weight)).quantize(Decimal('0.001'))
        return Decimal('0.000')

    @property
    def unit_label(self) -> str:
        """Short unit shown next to quantities: 'pcs' for finished goods, 'tonnes' for raw material."""
        return UNIT_LABELS.get(self.unit_of_measure, self.unit_of_measure)

    @property
    def is_whole_unit(self) -> bool:
        """Pieces are counted in whole numbers; tonnes (and other units) may have decimals."""
        return self.unit_of_measure in WHOLE_NUMBER_UNITS

    @property
    def stock_display(self) -> str:
        """Current stock without trailing zeros: '120' pcs, '2.5' tonnes."""
        return format_quantity(self.current_stock, self.unit_of_measure)

    def __str__(self) -> str:
        return f"{self.name} ({self.type})"


@event.listens_for(Item, 'before_insert')
@event.listens_for(Item, 'before_update')
def _item_unit_follows_type(_mapper, _connection, target: Item) -> None:
    # Each product type has one fixed unit: finished goods in pieces, raw material in tonnes.
    target.unit_of_measure = default_unit_for(target.type)


class BillOfMaterials(Base):
    """Recipe of raw materials needed to produce one unit of a finished good."""
    __tablename__ = 'bill_of_materials'
    __table_args__ = (
        UniqueConstraint('finished_good_id', 'version', name='unique_bom_version_per_finished_good'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    finished_good_id: Mapped[int] = mapped_column(ForeignKey('item.id', ondelete='CASCADE'), index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(20), default='1.0', nullable=False)
    description: Mapped[str] = mapped_column(Text, default='', nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()
    updated_at: Mapped[datetime.datetime] = updated_column()

    finished_good: Mapped[Item] = relationship(foreign_keys=[finished_good_id])
    components: Mapped[list['BOMComponent']] = relationship(
        back_populates='bom', cascade='all, delete-orphan', passive_deletes=True,
    )

    def __str__(self) -> str:
        return f"BOM: {self.finished_good.name} (v{self.version})"


class BOMComponent(Base):
    """Quantity of one raw material required per unit of the finished good."""
    __tablename__ = 'bom_component'
    __table_args__ = (
        UniqueConstraint('bom_id', 'raw_material_id', name='unique_raw_material_per_bom'),
        CheckConstraint('quantity > 0', name='bom_component_quantity_positive'),
        CheckConstraint('scrap_percentage >= 0', name='bom_component_scrap_non_negative'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bom_id: Mapped[int] = mapped_column(ForeignKey('bill_of_materials.id', ondelete='CASCADE'), index=True, nullable=False)
    raw_material_id: Mapped[int] = mapped_column(ForeignKey('item.id', ondelete='RESTRICT'), index=True, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    scrap_percentage: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal('0.00'), nullable=False)

    bom: Mapped[BillOfMaterials] = relationship(back_populates='components')
    raw_material: Mapped[Item] = relationship(foreign_keys=[raw_material_id])

    def __str__(self) -> str:
        return f"{self.quantity} {self.raw_material.unit_of_measure} x {self.raw_material.name}"
