"""Utilitas template untuk ukuran kolom grid formulir."""

from django import forms, template
from django.utils.safestring import mark_safe

register = template.Library()

ALLOWED_SPANS = {"half", "full"}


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


@register.simple_tag
def render_form_widget(field):
    """Render widget dengan relasi ARIA statis ke error dan help text.

    Django sudah merender pesan error/help di partial. Hubungan ARIA harus ada
    sejak HTML server agar pembaca layar dan tes non-JS tetap mendapat konteks
    sebelum JavaScript runtime berjalan.
    """
    field_id = field.auto_id or f"id_{field.html_name}"
    described_by = []
    attrs = {}

    existing_described = field.field.widget.attrs.get("aria-describedby", "")
    if existing_described:
        described_by.extend(str(existing_described).split())

    if field.errors:
        error_id = f"{field_id}_error"
        described_by.append(error_id)
        attrs["aria-invalid"] = "true"
        attrs["aria-errormessage"] = error_id
        existing_class = field.field.widget.attrs.get("class", "")
        attrs["class"] = f"{existing_class} field-invalid".strip()

    if field.help_text:
        described_by.append(f"{field_id}_helptext")

    if described_by:
        attrs["aria-describedby"] = " ".join(dict.fromkeys(described_by))

    return mark_safe(field.as_widget(attrs=attrs))
