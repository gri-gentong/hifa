"""Service domain modul IoT: ingest pembacaan sensor, evaluasi ambang, alert."""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from iot.alerts import create_alert, evaluate_reading, format_threshold_message
from iot.errors import IoTPayloadError
from iot.models import IoTAlert, IoTReading, IoTThreshold

MAX_INGEST_BATCH = 500
DEVICE_LOG_ID_MAX_LENGTH = 100
ALERT_MESSAGE_MAX_LENGTH = 200
ALERT_VALUE_MAX = Decimal("999.99")
ALERT_VALUE_QUANTUM = Decimal("0.01")
SENSOR_VALUE_TEXT_MAX = 40

TEMP_MIN_PLAUSIBLE = Decimal("-20")
TEMP_MAX_PLAUSIBLE = Decimal("60")
HUMIDITY_MIN_PLAUSIBLE = Decimal("0")
HUMIDITY_MAX_PLAUSIBLE = Decimal("100")

_THRESHOLD_FIELDS = {
    IoTAlert.Kind.TEMP_HIGH: ("temperature_c", "temp_max"),
    IoTAlert.Kind.TEMP_LOW: ("temperature_c", "temp_min"),
    IoTAlert.Kind.HUMIDITY_HIGH: ("humidity_pct", "humidity_max"),
    IoTAlert.Kind.HUMIDITY_LOW: ("humidity_pct", "humidity_min"),
}


def _parse_occurred_at(value) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise IoTPayloadError("Waktu kejadian wajib diisi.")
        try:
            parsed = parse_datetime(raw)
        except (TypeError, ValueError):
            parsed = None
        if parsed is None:
            raise IoTPayloadError("Format waktu kejadian tidak valid.")
    else:
        raise IoTPayloadError("Waktu kejadian wajib diisi.")
    if timezone.is_naive(parsed):
        raise IoTPayloadError("Waktu kejadian wajib menyertakan zona waktu.")
    return parsed


def _parse_metric(value, field_name: str):
    if value is None:
        return None
    if isinstance(value, bool):
        raise IoTPayloadError(f"Nilai {field_name} tidak valid.")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise IoTPayloadError(f"Nilai {field_name} tidak valid.") from None
    if not parsed.is_finite():
        raise IoTPayloadError(f"Nilai {field_name} tidak valid.")
    return parsed


def _validate_item(item, index: int) -> dict:
    if not isinstance(item, dict):
        raise IoTPayloadError(
            f"Pembacaan ke-{index + 1} harus berupa objek."
        )
    log_id = item.get("device_log_id")
    if not isinstance(log_id, str) or not log_id.strip():
        raise IoTPayloadError(
            f"device_log_id pembacaan ke-{index + 1} wajib diisi."
        )
    if len(log_id) > DEVICE_LOG_ID_MAX_LENGTH:
        raise IoTPayloadError(
            f"device_log_id pembacaan ke-{index + 1} maksimal "
            f"{DEVICE_LOG_ID_MAX_LENGTH} karakter."
        )
    if "occurred_at" not in item:
        raise IoTPayloadError(
            f"occurred_at pembacaan ke-{index + 1} wajib diisi."
        )
    occurred_at = _parse_occurred_at(item.get("occurred_at"))
    temperature = _parse_metric(item.get("temperature_c"), "temperature_c")
    humidity = _parse_metric(item.get("humidity_pct"), "humidity_pct")
    if temperature is None and humidity is None:
        raise IoTPayloadError(
            "Pembacaan wajib memiliki minimal satu metrik suhu atau kelembapan."
        )
    return {
        "device_log_id": log_id,
        "occurred_at": occurred_at,
        "temperature_c": temperature,
        "humidity_pct": humidity,
    }


def _validate_batch(readings) -> list[dict]:
    if not isinstance(readings, list):
        raise IoTPayloadError("Data pembacaan harus berupa daftar.")
    if len(readings) > MAX_INGEST_BATCH:
        raise IoTPayloadError(
            f"Maksimal {MAX_INGEST_BATCH} pembacaan per permintaan."
        )
    return [
        _validate_item(item, index) for index, item in enumerate(readings)
    ]


def _implausible_metric(item: dict):
    temperature = item["temperature_c"]
    if temperature is not None and not (
        TEMP_MIN_PLAUSIBLE <= temperature <= TEMP_MAX_PLAUSIBLE
    ):
        return "suhu", temperature
    humidity = item["humidity_pct"]
    if humidity is not None and not (
        HUMIDITY_MIN_PLAUSIBLE <= humidity <= HUMIDITY_MAX_PLAUSIBLE
    ):
        return "kelembapan", humidity
    return None


def _format_sensor_value(value: Decimal) -> str:
    if -ALERT_VALUE_MAX <= value <= ALERT_VALUE_MAX:
        return f"{value:.2f}"
    text = str(value)
    if len(text) > SENSOR_VALUE_TEXT_MAX:
        text = f"{text[: SENSOR_VALUE_TEXT_MAX - 3]}..."
    return text


def _alert_value_for(value: Decimal):
    if not (-ALERT_VALUE_MAX <= value <= ALERT_VALUE_MAX):
        return None
    quantized = value.quantize(ALERT_VALUE_QUANTUM)
    if abs(quantized) > ALERT_VALUE_MAX:
        return None
    return quantized


def _sensor_invalid_message(kumbung, label: str, value: Decimal) -> str:
    value_text = _format_sensor_value(value)
    if label == "suhu":
        message = (
            f"Sensor {kumbung.name}: suhu {value_text}°C di luar rentang layak "
            "(-20..60°C)."
        )
    else:
        message = (
            f"Sensor {kumbung.name}: kelembapan {value_text}% di luar rentang "
            "layak (0..100%)."
        )
    return message[:ALERT_MESSAGE_MAX_LENGTH]


def _alert_threshold_params(tenant_id, kumbung_id, kind):
    metric_name, field_name = _THRESHOLD_FIELDS.get(kind, (None, None))
    if metric_name is None:
        return None, None, None
    threshold = (
        IoTThreshold.objects.filter(
            tenant_id=tenant_id,
            kumbung_id=kumbung_id,
        )
        .only(field_name)
        .first()
    )
    threshold_value = (
        getattr(threshold, field_name) if threshold is not None else None
    )
    return metric_name, field_name, threshold_value


def ingest_readings(device, readings) -> dict:
    """Validasi dan simpan batch pembacaan sensor secara idempoten."""
    validated = _validate_batch(readings)
    tenant = device.tenant
    kumbung = device.kumbung
    accepted = 0
    duplicates = 0
    alerts_created = 0

    with transaction.atomic():
        for item in validated:
            log_id = item["device_log_id"]
            if IoTReading.objects.filter(
                tenant=tenant,
                device=device,
                device_log_id=log_id,
            ).exists():
                duplicates += 1
                continue

            problem = _implausible_metric(item)
            if problem is not None:
                label, offending_value = problem
                alert = create_alert(
                    kumbung,
                    IoTAlert.Kind.SENSOR_INVALID,
                    device=device,
                    message=_sensor_invalid_message(
                        kumbung, label, offending_value
                    ),
                    value=_alert_value_for(offending_value),
                )
                if alert is not None:
                    alerts_created += 1
                continue

            previous_reading = (
                IoTReading.objects.filter(
                    tenant=tenant,
                    kumbung=kumbung,
                )
                .order_by("-occurred_at", "-id")
                .first()
            )
            reading, created = IoTReading.objects.get_or_create(
                tenant=tenant,
                device=device,
                device_log_id=log_id,
                defaults={
                    "kumbung": kumbung,
                    "occurred_at": item["occurred_at"],
                    "temperature_c": item["temperature_c"],
                    "humidity_pct": item["humidity_pct"],
                },
            )
            if not created:
                duplicates += 1
                continue

            accepted += 1
            for kind in evaluate_reading(kumbung, reading, previous_reading):
                metric_name, _field_name, threshold_value = (
                    _alert_threshold_params(tenant.id, kumbung.id, kind)
                )
                if metric_name is None:
                    continue
                value = getattr(reading, metric_name)
                alert = create_alert(
                    kumbung,
                    kind,
                    device=device,
                    message=format_threshold_message(
                        kumbung, kind, value, threshold_value
                    ),
                    value=value,
                    threshold=threshold_value,
                )
                if alert is not None:
                    alerts_created += 1

    return {
        "accepted": accepted,
        "duplicates": duplicates,
        "alerts_created": alerts_created,
    }
