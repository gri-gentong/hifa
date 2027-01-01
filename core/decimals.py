"""Helper konversi desimal bersama (semantik inventory/pricing)."""

from decimal import Decimal, InvalidOperation


def parse_decimal(value, label):
    """Konversi nilai ke Decimal; kosong dianggap 0; pesan galat verbatim."""
    try:
        number = Decimal(str(value if value not in (None, "") else 0))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Nilai {label} tidak valid.") from None
    if not number.is_finite():
        raise ValueError(f"Nilai {label} tidak valid.")
    return number