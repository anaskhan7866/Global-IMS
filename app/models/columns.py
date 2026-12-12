"""Column helpers shared by the models."""

from sqlalchemy import DateTime
from sqlalchemy.orm import mapped_column

from app.core.database import utcnow


def created_column():
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


def updated_column():
    return mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
