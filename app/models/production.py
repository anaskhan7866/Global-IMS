"""Shop-floor employees and their daily output."""

import datetime

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, localdate
from app.models.columns import created_column
from app.models.inventory import Item


class Employee(Base):
    """Shop-floor operators whose daily output is tracked."""
    __tablename__ = 'employee'
    __table_args__ = (Index('ix_employee_name', 'last_name', 'first_name'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    def __str__(self) -> str:
        return self.full_name


class ProductionLog(Base):
    """Daily output per employee."""
    __tablename__ = 'production_log'
    __table_args__ = (
        CheckConstraint('quantity > 0', name='production_log_quantity_positive'),
        Index('ix_production_log_employee_date', 'employee_id', 'production_date'),
        Index('ix_production_log_item_date', 'item_id', 'production_date'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey('employee.id', ondelete='RESTRICT'), nullable=False)
    item_id: Mapped[int] = mapped_column(ForeignKey('item.id', ondelete='RESTRICT'), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    production_date: Mapped[datetime.date] = mapped_column(Date, default=localdate, index=True, nullable=False)

    employee: Mapped[Employee] = relationship()
    item: Mapped[Item] = relationship()

    def __str__(self) -> str:
        return f"[{self.production_date}] {self.employee.full_name}: {self.quantity} x {self.item.name}"
