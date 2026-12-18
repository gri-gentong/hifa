from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def querystring(context, key, value):
    """Pertahankan filter aktif sambil mengganti parameter halaman."""
    query = context["request"].GET.copy()
    for page_key in ("page", "tenant_page", "feature_page", "plan_page", "movement_page"):
        if page_key != key:
            query.pop(page_key, None)
    query.setlist(key, [str(value)])
    encoded = query.urlencode()
    return f"?{encoded}" if encoded else ""
