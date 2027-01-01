"""Helper paginasi bersama lintas modul (satu-satunya sumber)."""

from django.core.paginator import Paginator


def paginate(items, request, *, page_size=12, parameter="page"):
    """Halamin `items` berdasarkan `?parameter` di query string request."""
    return Paginator(items, page_size).get_page(request.GET.get(parameter))