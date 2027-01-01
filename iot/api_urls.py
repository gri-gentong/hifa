"""Route API perangkat modul IoT."""

from django.urls import path

from .api_views import (
    CommandClaimView,
    CommandListView,
    CommandResultView,
    ExecutionReportView,
    ReadingIngestView,
    ScheduleListView,
)

urlpatterns = [
    path(
        "readings/",
        ReadingIngestView.as_view(),
        name="api-iot-readings",
    ),
    path(
        "schedules/",
        ScheduleListView.as_view(),
        name="api-iot-schedules",
    ),
    path(
        "executions/",
        ExecutionReportView.as_view(),
        name="api-iot-executions",
    ),
    path(
        "commands/",
        CommandListView.as_view(),
        name="api-iot-commands",
    ),
    path(
        "commands/<int:pk>/claim/",
        CommandClaimView.as_view(),
        name="api-iot-command-claim",
    ),
    path(
        "commands/<int:pk>/result/",
        CommandResultView.as_view(),
        name="api-iot-command-result",
    ),
]
