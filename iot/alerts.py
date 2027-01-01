"""Service alert IoT: evaluasi ambang dengan histeresis, dedup, re-alert, ack, auto-resolve."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from iot.models import IoTAlert, IoTReading, IoTThreshold

RE_ALERT_INTERVAL = timedelta(minutes=60)
HYSTERESIS_BAND = {
    "temperature_c": Decimal("0.5"),
    "humidity_pct": Decimal("2"),
}

LOCAL_TZ = ZoneInfo("Asia/Jakarta")

_METRIC_RULES = (
    (
        "temperature_c",
        IoTAlert.Kind.TEMP_HIGH,
        IoTAlert.Kind.TEMP_LOW,
        "temp_max",
        "temp_min",
    ),
    (
        "humidity_pct",
        IoTAlert.Kind.HUMIDITY_HIGH,
        IoTAlert.Kind.HUMIDITY_LOW,
        "humidity_max",
        "humidity_min",
    ),
)


def _format_value(value) -> str:
    if value is None:
        return "-"
    return f"{Decimal(value):.2f}"


def format_threshold_message(kumbung, kind, value, threshold) -> str:
    """Susun pesan alert ambang berbahasa Indonesia dengan nilai terformat."""
    is_temperature = kind in (IoTAlert.Kind.TEMP_HIGH, IoTAlert.Kind.TEMP_LOW)
    label = "Suhu" if is_temperature else "Kelembapan"
    unit = "°C" if is_temperature else "%"
    value_text = _format_value(value)
    threshold_text = _format_value(threshold)
    if kind in (IoTAlert.Kind.TEMP_HIGH, IoTAlert.Kind.HUMIDITY_HIGH):
        return (
            f"{label} {kumbung.name} {value_text}{unit} melebihi "
            f"batas maksimum {threshold_text}{unit}"
        )
    if kind in (IoTAlert.Kind.TEMP_LOW, IoTAlert.Kind.HUMIDITY_LOW):
        return (
            f"{label} {kumbung.name} {value_text}{unit} di bawah "
            f"batas minimum {threshold_text}{unit}"
        )
    return f"{label} {kumbung.name} {value_text}{unit} (ambang {threshold_text}{unit})"


def _rearmed_since(
    alert,
    kumbung,
    metric,
    *,
    bound,
    band,
    is_high,
    previous_reading,
) -> bool:
    """True bila ada pembacaan setelah alert kembali ke dalam band histeresis."""
    rearm_limit = bound - band if is_high else bound + band

    def is_rearmed(value) -> bool:
        if value is None:
            return False
        decimal_value = Decimal(value)
        if is_high:
            return decimal_value <= rearm_limit
        return decimal_value >= rearm_limit

    history = IoTReading.objects.filter(
        tenant_id=kumbung.tenant_id,
        kumbung=kumbung,
        received_at__gt=alert.created_at,
        **{f"{metric}__isnull": False},
    ).only("id", metric)
    for reading in history:
        if is_rearmed(getattr(reading, metric)):
            return True

    if previous_reading is not None:
        if is_rearmed(getattr(previous_reading, metric, None)):
            if previous_reading.pk is not None:
                received_at = getattr(previous_reading, "received_at", None)
                if received_at is not None and received_at <= alert.created_at:
                    return False
            return True
    return False


def _should_fire(
    kumbung,
    kind,
    metric,
    *,
    bound,
    is_high,
    previous_reading,
    now,
) -> bool:
    alerts = IoTAlert.objects.filter(
        tenant_id=kumbung.tenant_id,
        kumbung=kumbung,
        kind=kind,
    )
    if alerts.filter(acknowledged_at__isnull=True).exists():
        return False

    latest = alerts.order_by("-created_at", "-id").first()
    if latest is None:
        return True

    if _rearmed_since(
        latest,
        kumbung,
        metric,
        bound=bound,
        band=HYSTERESIS_BAND[metric],
        is_high=is_high,
        previous_reading=previous_reading,
    ):
        return True

    if (
        latest.acknowledged_at is not None
        and now - latest.acknowledged_at >= RE_ALERT_INTERVAL
    ):
        return True
    return False


def evaluate_reading(kumbung, reading, previous_reading=None) -> list[str]:
    """Kembalikan daftar kind alert yang harus menyala untuk pembacaan ini."""
    threshold = IoTThreshold.objects.filter(
        tenant_id=kumbung.tenant_id,
        kumbung=kumbung,
    ).first()
    if threshold is None or not threshold.enabled:
        return []

    now = timezone.now()
    fired: list[str] = []
    for (
        metric,
        high_kind,
        low_kind,
        high_field,
        low_field,
    ) in _METRIC_RULES:
        value = getattr(reading, metric, None)
        if value is None:
            continue
        decimal_value = Decimal(value)

        high_bound = getattr(threshold, high_field)
        if high_bound is not None and decimal_value > high_bound:
            if _should_fire(
                kumbung,
                high_kind,
                metric,
                bound=high_bound,
                is_high=True,
                previous_reading=previous_reading,
                now=now,
            ):
                fired.append(high_kind)

        low_bound = getattr(threshold, low_field)
        if low_bound is not None and decimal_value < low_bound:
            if _should_fire(
                kumbung,
                low_kind,
                metric,
                bound=low_bound,
                is_high=False,
                previous_reading=previous_reading,
                now=now,
            ):
                fired.append(low_kind)
    return fired


def create_alert(
    kumbung,
    kind,
    *,
    device=None,
    message,
    value=None,
    threshold=None,
):
    """Buat alert baru bila tidak ada alert terbuka/re-alert < 60 menit."""
    tenant_id = kumbung.tenant_id
    now = timezone.now()
    alerts = IoTAlert.objects.filter(
        tenant_id=tenant_id,
        kumbung=kumbung,
        kind=kind,
    )
    if alerts.filter(acknowledged_at__isnull=True).exists():
        return None

    last_acknowledged = (
        alerts.filter(acknowledged_at__isnull=False)
        .order_by("-acknowledged_at", "-id")
        .first()
    )
    if (
        last_acknowledged is not None
        and now - last_acknowledged.acknowledged_at < RE_ALERT_INTERVAL
    ):
        return None

    alert = IoTAlert(
        tenant_id=tenant_id,
        kumbung=kumbung,
        device=device,
        kind=kind,
        message=(message or "")[:200],
        value=value,
        threshold=threshold,
    )
    alert.save()
    return alert


def acknowledge_alert(alert, *, user):
    """Tandai alert diakui oleh pengguna."""
    alert.acknowledged_at = timezone.now()
    alert.acknowledged_by = user
    alert.save(update_fields=["acknowledged_at", "acknowledged_by"])
    return alert


def _to_local_date(value) -> date:
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            raise ValueError("started_at wajib menyertakan zona waktu.")
        return timezone.localtime(value, LOCAL_TZ).date()
    if isinstance(value, date):
        return value
    raise TypeError("started_at harus berupa date atau datetime.")


def resolve_alert_late_report(kumbung, schedule, started_at):
    """Auto-ack alert schedule_missed untuk slot jadwal yang laporannya telat tiba."""
    local_date = _to_local_date(started_at)
    date_text = local_date.isoformat()
    alert = (
        IoTAlert.objects.filter(
            tenant_id=kumbung.tenant_id,
            kumbung=kumbung,
            kind=IoTAlert.Kind.SCHEDULE_MISSED,
            acknowledged_at__isnull=True,
        )
        .filter(message__contains=schedule.name)
        .filter(message__contains=date_text)
        .order_by("-created_at", "-id")
        .first()
    )
    if alert is None:
        return None
    alert.acknowledged_at = timezone.now()
    alert.resolved_note = (
        f"Diselesaikan otomatis: laporan jadwal {schedule.name} "
        f"tanggal {date_text} diterima."
    )[:200]
    alert.save(update_fields=["acknowledged_at", "resolved_note"])
    return alert


def open_alerts_queryset(tenant):
    """Query alert belum diakui untuk tenant, terbaru lebih dulu."""
    return (
        IoTAlert.objects.filter(tenant=tenant, acknowledged_at__isnull=True)
        .select_related("kumbung", "device")
        .order_by("-created_at", "-id")
    )
