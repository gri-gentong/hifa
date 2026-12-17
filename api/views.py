from django.db import connection
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthView(APIView):
    """Pemeriksaan kesehatan API tanpa autentikasi."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        tags=["Sistem"],
        summary="Cek kesehatan layanan",
        responses={
            200: OpenApiResponse(description="Layanan dan database sehat."),
            503: OpenApiResponse(description="Database tidak dapat diakses."),
        },
    )
    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            database_ok = True
        except Exception:
            database_ok = False
        return Response(
            {"status": "ok" if database_ok else "error", "database": database_ok},
            status=status.HTTP_200_OK if database_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
