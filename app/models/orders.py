"""Purchase orders placed with vendors."""

import datetime

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, localdate
from app.models.choices import PurchaseOrderStatus
from app.models.contacts import Contact
from app.models.inventory import Item


class PurchaseOrder(Base):
    """Order placed with a vendor for core boxes / materials."""
    __tablename__ = 'purchase_order'
    __table_args__ = (
        CheckConstraint('quantity > 0', name='purchase_order_quantity_positive'),
        Index('ix_po_vendor_status', 'vendor_id', 'status'),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey('contact.id', ondelete='RESTRICT'), nullable=False)
    item_id: Mapped[int] = mapped_column(ForeignKey('item.id', ondelete='RESTRICT'), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    order_date: Mapped[datetime.date] = mapped_column(Date, default=localdate, index=True, nullable=False)
    location: Mapped[str] = mapped_column(String(255), default='', server_default='', index=True, nullable=False)
    expected_delivery_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=PurchaseOrderStatus.PENDING, index=True, nullable=False)

    vendor: Mapped[Contact] = relationship()
    item: Mapped[Item] = relationship()

    def __str__(self) -> str:
        return f"PO #{self.id or 'New'}: {self.vendor.company_name} - {self.quantity} x {self.item.name} ({self.status})"
