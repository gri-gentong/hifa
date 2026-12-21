"""Parser dan formatter angka Indonesia bersama (tanpa ketergantungan Django).

Aturan format Indonesia:
- Titik (`.`) adalah pemisah ribuan dengan kelompok tepat tiga digit.
- Koma (`,`) adalah pemisah desimal.
- Titik desimal hanya diterima untuk angka berawalan nol (mis. ``0,5`` atau ``0.5``).
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_FORMAT_ERROR = "Format angka tidak valid. Contoh: 1.234,5, 0,5, atau 1.234"
_GROUPED_INDONESIAN = re.compile(r"^-?(?:(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?|[,.]\d+)$")
_GROUPED_DOTS_ONLY = re.compile(r"^-?\d{1,3}(?:\.\d{3})+$")
_INTEGER_ONLY = re.compile(r"^-?\d+$")
_ZERO_LEADING_DOT_DECIMAL = re.compile(r"^0\.\d+$")
_DOT_DECIMAL_NO_LEADING_ZERO = re.compile(r"^-?\.\d+$")


def _to_decimal(canonical: str) -> Decimal:
    try:
        return Decimal(canonical)
    except InvalidOperation as error:
        raise ValueError(_FORMAT_ERROR) from error


def parse_angka(teks: str | None) -> Decimal | None:
    """Ubah teks angka Indonesia menjadi ``Decimal`` secara ketat."""
    if teks is None or teks == "":
        return None
    if not isinstance(teks, str):
        raise ValueError(_FORMAT_ERROR)
    value = teks.strip()
    if not value:
        return None
    if "," in value:
        if not _GROUPED_INDONESIAN.fullmatch(value):
            raise ValueError(_FORMAT_ERROR)
        return _to_decimal(value.replace(".", "").replace(",", "."))
    unsigned = value.lstrip("-")
    if _ZERO_LEADING_DOT_DECIMAL.fullmatch(unsigned):
        return _to_decimal(value)
    if _DOT_DECIMAL_NO_LEADING_ZERO.fullmatch(value):
        return _to_decimal(value)
    if _GROUPED_DOTS_ONLY.fullmatch(value):
        if unsigned.split(".")[0] == "0":
            raise ValueError(_FORMAT_ERROR)
        return _to_decimal(value.replace(".", ""))
    if _INTEGER_ONLY.fullmatch(value):
        return _to_decimal(value)
    raise ValueError(_FORMAT_ERROR)


def format_angka(nilai, desimal: int | None = None) -> str:
    """Format nilai menjadi tampilan Indonesia (titik ribuan, koma desimal)."""
    if nilai is None or nilai == "":
        return ""
    try:
        number = nilai if isinstance(nilai, Decimal) else Decimal(str(nilai))
    except (InvalidOperation, ValueError, TypeError):
        return str(nilai)
    if not number.is_finite():
        raise ValueError("Nilai angka harus terbatas.")
    if number.is_zero():
        number = abs(number)
    if desimal is not None:
        number = number.quantize(Decimal("0.1") ** desimal, rounding=ROUND_HALF_UP)
    normalized = format(number, "f")
    integer, _, fraction = normalized.partition(".")
    fraction = fraction.rstrip("0")
    sign = ""
    if integer.startswith("-"):
        sign, integer = "-", integer[1:]
    groups = []
    while integer:
        groups.append(integer[-3:])
        integer = integer[:-3]
    formatted = f"{sign}{'.'.join(reversed(groups)) or '0'}"
    return f"{formatted},{fraction}" if fraction else formatted


def format_rupiah(nilai) -> str:
    """Format nilai rupiah bulat tanpa angka desimal."""
    if nilai is None or nilai == "":
        return ""
    formatted = format_angka(nilai, 0)
    if formatted.startswith("-"):
        return f"-Rp {formatted[1:]}"
    return f"Rp {formatted}"
