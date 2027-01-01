"""API perangkat IoT: ingest sensor, sinkronisasi jadwal, eksekusi, perintah."""

from rest_framework.exceptions import ParseError, UnsupportedMediaType
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from iot.device_auth import verify_device_credentials
from iot.errors import DeviceAuthError, IoTPayloadError
from iot.models import IrrigationCommand
from iot.services import (
    claim_command,
    complete_command,
    fetch_active_schedules,
    ingest_readings,
    report_executions,
)

COMMAND_NOT_FOUND_MESSAGE = "Perintah tidak ditemukan."
INVALID_PAYLOAD_MESSAGE = "Payload permintaan tidak valid."


def _iso(value):
    return value.isoformat() if value is not None else None


def _serialize_schedule(schedule):
    return {
        "id": schedule.id,
        "name": schedule.name,
        "start_time": schedule.start_time.strftime("%H:%M:%S"),
        "duration_seconds": schedule.duration_seconds,
        "daily": schedule.daily,
        "weekdays": schedule.weekdays,
    }


def _serialize_command(command):
    return {
        "id": command.id,
        "kind": command.kind,
        "duration_seconds": command.duration_seconds,
        "status": command.status,
        "created_at": _iso(command.created_at),
        "dispatched_at": _iso(command.dispatched_at),
        "completed_at": _iso(command.completed_at),
        "result_note": command.result_note,
    }


class IoTDeviceAPIView(APIView):
    """Dasar view perangkat: auth header wajib, tanpa session/JWT."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def handle_exception(self, exc):
        if isinstance(exc, DeviceAuthError):
            return Response({"detail": exc.message}, status=exc.status_code)
        if isinstance(exc, IoTPayloadError):
            return Response({"detail": exc.message}, status=400)
        return super().handle_exception(exc)

    def authenticate_device(self, request):
        return verify_device_credentials(
            request.headers.get("X-Device-Code"),
            request.headers.get("X-Device-Token"),
        )

    def parse_body(self, request):
        try:
            data = request.data
        except (ParseError, UnsupportedMediaType):
            raise IoTPayloadError(INVALID_PAYLOAD_MESSAGE) from None
        if not isinstance(data, dict):
            raise IoTPayloadError(INVALID_PAYLOAD_MESSAGE)
        return data

    def parse_collection(self, request, key, missing_message):
        data = self.parse_body(request)
        if key not in data:
            raise IoTPayloadError(missing_message)
        return data[key]

    def find_command(self, device, pk):
        return (
            IrrigationCommand.objects.filter(tenant=device.tenant, pk=pk)
            .first()
        )


class ReadingIngestView(IoTDeviceAPIView):
    """POST /readings/ — ingest batch pembacaan sensor idempoten."""

    def post(self, request):
        device = self.authenticate_device(request)
        readings = self.parse_collection(
            request, "readings", "Data pembacaan wajib disertakan."
        )
        result = ingest_readings(device, readings)
        return Response(
            {
                "accepted": result["accepted"],
                "duplicates": result["duplicates"],
                "alerts_created": result["alerts_created"],
            },
            status=200,
        )


class ScheduleListView(IoTDeviceAPIView):
    """GET /schedules/ — jadwal penyiraman aktif untuk controller."""

    def get(self, request):
        device = self.authenticate_device(request)
        schedules = fetch_active_schedules(device)
        return Response(
            [_serialize_schedule(schedule) for schedule in schedules],
            status=200,
        )


class ExecutionReportView(IoTDeviceAPIView):
    """POST /executions/ — laporan eksekusi jadwal lokal idempoten."""

    def post(self, request):
        device = self.authenticate_device(request)
        executions = self.parse_collection(
            request,
            "executions",
            "Data laporan eksekusi wajib disertakan.",
        )
        result = report_executions(device, executions)
        return Response(
            {
                "accepted": result["accepted"],
                "duplicates": result["duplicates"],
            },
            status=200,
        )


class CommandListView(IoTDeviceAPIView):
    """GET /commands/ — daftar perintah pending untuk controller."""

    def get(self, request):
        device = self.authenticate_device(request)
        if not device.is_controller:
            return Response([], status=200)
        commands = IrrigationCommand.objects.filter(
            tenant=device.tenant,
            kumbung=device.kumbung,
            status=IrrigationCommand.Status.PENDING,
        ).order_by("created_at", "id")
        return Response(
            [
                {
                    "id": command.id,
                    "kind": command.kind,
                    "duration_seconds": command.duration_seconds,
                    "created_at": _iso(command.created_at),
                }
                for command in commands
            ],
            status=200,
        )


class CommandClaimView(IoTDeviceAPIView):
    """POST /commands/<id>/claim/ — klaim perintah pending menjadi dispatched."""

    def post(self, request, pk):
        device = self.authenticate_device(request)
        command = self.find_command(device, pk)
        if command is None:
            return Response(
                {"detail": COMMAND_NOT_FOUND_MESSAGE}, status=404
            )
        claimed = claim_command(device, command)
        return Response(_serialize_command(claimed), status=200)


class CommandResultView(IoTDeviceAPIView):
    """POST /commands/<id>/result/ — laporkan hasil perintah dispatched."""

    def post(self, request, pk):
        device = self.authenticate_device(request)
        command = self.find_command(device, pk)
        if command is None:
            return Response(
                {"detail": COMMAND_NOT_FOUND_MESSAGE}, status=404
            )
        data = self.parse_body(request)
        status = data.get("status")
        if status is None or (isinstance(status, str) and not status.strip()):
            raise IoTPayloadError("Status hasil perintah wajib diisi.")
        if "note" in data:
            note = data["note"]
            if not isinstance(note, str):
                raise IoTPayloadError(
                    "Catatan hasil perintah harus berupa teks."
                )
        else:
            note = ""
        completed = complete_command(device, command, status, note=note)
        return Response(_serialize_command(completed), status=200)
