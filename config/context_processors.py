from django.conf import settings


def app_context(request):
    return {
        "BRAND_NAME": "Hifa",
        "STATIC_VERSION": settings.STATIC_VERSION,
    }
