"""Route API publik modul HR."""

from django.urls import path

from .api_views import AttendanceEventIngestView

urlpatterns = [
    path(
        "attendance-events/",
        AttendanceEventIngestView.as_view(),
        name="api-hr-attendance-events",
    ),
]