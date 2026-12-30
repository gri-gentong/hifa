"""API endpoint HR: ingest event absensi dari perangkat BYOD."""

from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .attendance import (
    AttendancePayloadError,
    DeviceAuthError,
    authenticate_and_ingest,
)


class AttendanceEventIngestView(APIView):
    """Ingest batch event absensi; autentikasi lewat header perangkat.

    Session/JWT auth dimatikan secara eksplisit; hanya header
    ``X-Device-Code`` & ``X-Device-Token`` yang diterima. Token tidak
    pernah dicatat atau dibocorkan dalam respons.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        code = request.headers.get("X-Device-Code")
        token = request.headers.get("X-Device-Token")
        try:
            result = authenticate_and_ingest(code, token, request.data)
        except DeviceAuthError as exc:
            return Response(
                {"detail": exc.message}, status=exc.status_code
            )
        except AttendancePayloadError as exc:
            return Response({"detail": exc.message}, status=400)
        return Response(
            {
                "accepted": result["accepted"],
                "duplicates": result["duplicates"],
                "late": result["late"],
            },
            status=200,
        )