"""
Safe parsing of user-supplied form values.

Upper bounds keep values inside what the database columns can store, so bad input
produces a friendly validation message instead of a server error.
"""

import datetime
from decimal import Decimal, InvalidOperation

MAX_QUANTITY = 10_000_000
MAX_DECIMAL = Decimal('99999999')


def to_decimal(raw) -> Decimal:
    """
    Parse a finite decimal number. Raises ValueError for anything invalid (including
    'abc', NaN, Infinity and absurdly large values), so callers only need to catch ValueError.
    """
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("not a valid number") from None
    if not value.is_finite() or abs(value) > MAX_DECIMAL:
        raise ValueError("number out of range")
    return value


def to_quantity(raw) -> int:
    """Parse a whole-number quantity between 1 and MAX_QUANTITY. Raises ValueError otherwise."""
    try:
        value = int(str(raw).strip())
    except (ValueError, TypeError):
        raise ValueError("not a whole number") from None
    if not 0 < value <= MAX_QUANTITY:
        raise ValueError("quantity out of range")
    return value


def to_pk(raw):
    """Parse a database id from form input. Returns None for blank or non-numeric values."""
    try:
        value = int(str(raw).strip())
    except (ValueError, TypeError):
        return None
    return value if 0 < value < 2 ** 63 else None


def clean_text(raw, max_length: int) -> str:
    """Trim whitespace and clip to the column length."""
    if raw is None or not isinstance(raw, str):
        return ''
    return raw.strip()[:max_length]


def parse_iso_date(raw, default=None):
    """Parse an ISO (YYYY-MM-DD) date string, returning `default` if blank or invalid."""
    if not raw or not isinstance(raw, str):
        return default
    try:
        return datetime.date.fromisoformat(raw.strip())
    except (ValueError, TypeError):
        return default


def is_whole_quantity_valid(quantity: Decimal, is_whole: bool) -> bool:
    """Finished goods are counted in whole pieces; tonnes allow decimals."""
    return (not is_whole) or quantity == quantity.to_integral_value()


def form_text(form, *names: str) -> str:
    """First non-empty text value among several possible field names, stripped."""
    for name in names:
        value = form.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def form_str(form, name: str, default=None):
    """A text field's raw value (None when missing or when the field is a file)."""
    value = form.get(name)
    return value if isinstance(value, str) else default
