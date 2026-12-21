"""Utilitas template untuk ukuran kolom grid formulir."""

from django import forms, template

register = template.Library()

ALLOWED_SPANS = {
    "quarter",
    "third",
    "half",
    "two-thirds",
    "full",
}


def _default_span(field):
    widget = field.field.widget
    if (
        isinstance(widget, forms.Textarea)
        or getattr(widget, "allow_multiple_selected", False)
        or isinstance(widget, forms.CheckboxInput)
        or field.name == "address"
    ):
        return "full"
    return "half"


@register.filter
def form_grid_cell(field, explicit=None):
    """Kembalikan kelas cell grid berdasarkan override, metadata, atau widget."""
    span = explicit or getattr(field.form, "field_spans", {}).get(field.name)
    if span not in ALLOWED_SPANS:
        span = _default_span(field)
    return f"form-grid__cell--{span}"
