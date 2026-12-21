from decimal import Decimal, InvalidOperation

from django import template

from core.angka import format_angka, format_rupiah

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
    """Format rupiah bulat tanpa angka desimal: Rp 1.500."""
    if value is None or value == "":
        return ""
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return value
    return format_rupiah(number)
