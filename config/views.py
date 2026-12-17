from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render


def home(request):
    return render(request, "home.html", {"brand": "Hifa"})


def health(request):
    """Liveness + koneksi database untuk pemeriksaan operasional."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        database_ok = True
    except Exception:
        database_ok = False
    payload = {
        "status": "ok" if database_ok else "error",
        "service": "hifa",
        "database": database_ok,
    }
    return JsonResponse(payload, status=200 if database_ok else 503)
