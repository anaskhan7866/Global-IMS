"""Vendors and clients."""

import datetime

from sqlalchemy import Boolean, Index, Integer, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.columns import created_column, updated_column


class Contact(Base):
    """Vendors (suppliers) and clients (customers)."""
    __tablename__ = 'contact'
    __table_args__ = (
        Index('ix_contact_type_name', 'type', 'company_name'),
        Index('ix_contact_gst', 'GST_number'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    company_name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    contact_person: Mapped[str] = mapped_column(String(150), default='', nullable=False)
    email: Mapped[str] = mapped_column(String(254), default='', nullable=False)
    phone: Mapped[str] = mapped_column(String(30), default='', nullable=False)
    GST_number: Mapped[str] = mapped_column(String(20), default='', nullable=False)
    address: Mapped[str] = mapped_column(Text, default='', nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime.datetime] = created_column()
    updated_at: Mapped[datetime.datetime] = updated_column()

    def __str__(self) -> str:
        return f"{self.company_name} ({self.type})"


@event.listens_for(Contact, 'before_insert')
@event.listens_for(Contact, 'before_update')
def _normalise_gst(_mapper, _connection, target: Contact) -> None:
    if target.GST_number:
        target.GST_number = target.GST_number.strip().upper()
