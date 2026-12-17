from decimal import Decimal, InvalidOperation

from django import template

from core.angka import format_angka

register = template.Library()


@register.filter
def angka_ringkas(value):
    """Format angka Indonesia tanpa nol desimal menggantung."""
    if value is None or value == "":
        return ""
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return value
    return format_angka(number)


@register.filter
def rupiah(value):
    """Format rupiah ringkas: Rp 1.500 atau Rp 1.500,50 bila ada pecahan."""
    if value is None or value == "":
        return ""
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return value
    formatted = format_angka(number, 2)
    if "," in formatted:
        formatted = formatted.rstrip("0").rstrip(",")
    sign = ""
    if formatted.startswith("-"):
        sign, formatted = "-", formatted[1:]
    return f"{sign}Rp {formatted}"
