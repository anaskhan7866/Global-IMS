"""Customer companies and the core boxes they take each day."""

import datetime

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, localdate
from app.models.columns import created_column, updated_column
from app.models.inventory import Item


class Company(Base):
    """Customer companies that take core boxes daily or in bulk."""
    __tablename__ = 'company'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()
    updated_at: Mapped[datetime.datetime] = updated_column()

    dispatches: Mapped[list['DailyCoreBoxDispatch']] = relationship(
        back_populates='company', cascade='all, delete-orphan', passive_deletes=True,
    )

    def __str__(self) -> str:
        return self.name


class DailyCoreBoxDispatch(Base):
    """Core boxes taken by a company on a date, with optional gate pass details and image."""
    __tablename__ = 'daily_core_box_dispatch'
    __table_args__ = (
        CheckConstraint('quantity > 0', name='daily_core_box_quantity_positive'),
        Index('ix_dispatch_company_date', 'company_id', 'dispatch_date'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey('company.id', ondelete='CASCADE'), nullable=False)
    box_type: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    item_id: Mapped[int | None] = mapped_column(ForeignKey('item.id', ondelete='SET NULL'), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    dispatch_date: Mapped[datetime.date] = mapped_column(Date, default=localdate, index=True, nullable=False)
    gate_pass_number: Mapped[str] = mapped_column(String(100), default='', server_default='', index=True, nullable=False)
    vehicle_number: Mapped[str] = mapped_column(String(50), default='', server_default='', index=True, nullable=False)
    location_to: Mapped[str] = mapped_column(String(255), default='', server_default='', nullable=False)
    # Image stored in the database: the hosting platform's disk is wiped on every redeploy.
    # Deferred so list pages never load the image bytes.
    attachment_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    attachment_content_type: Mapped[str] = mapped_column(String(100), default='', server_default='', nullable=False)
    attachment_name: Mapped[str] = mapped_column(String(255), default='', server_default='', nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()
    updated_at: Mapped[datetime.datetime] = updated_column()

    company: Mapped[Company] = relationship(back_populates='dispatches')
    item: Mapped[Item | None] = relationship()

    @property
    def has_attachment(self) -> bool:
        return bool(self.attachment_content_type)

    def __str__(self) -> str:
        return f"[{self.dispatch_date}] {self.company.name}: {self.quantity} x {self.box_type}"
