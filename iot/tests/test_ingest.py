from datetime import UTC, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal

import pytest
from django.utils import timezone

from iot.errors import IoTPayloadError
from iot.models import IoTAlert, IoTReading, IoTThreshold
from iot.services import ingest_readings
from production.models import Kumbung

pytestmark = pytest.mark.django_db


def _payload(log_id="log-1", *, occurred_at=None, **metrics):
    data = {
        "device_log_id": log_id,
        "occurred_at": occurred_at or datetime(2026, 12, 31, 1, 0, tzinfo=UTC),
    }
    data.update(metrics)
    return data


def _make_threshold(tenant, kumbung, **overrides):
    defaults = {
        "tenant": tenant,
        "kumbung": kumbung,
        "temp_min": Decimal("18.00"),
        "temp_max": Decimal("28.00"),
        "humidity_min": Decimal("70.00"),
        "humidity_max": Decimal("90.00"),
    }
    defaults.update(overrides)
    return IoTThreshold.objects.create(**defaults)


def test_batch_accepted(tenant, kumbung, device_creds):
    device, _ = device_creds
    base = datetime(2026, 12, 31, 1, 0, tzinfo=UTC)
    readings = [
        _payload(
            f"log-{index}",
            occurred_at=base + timedelta(minutes=index),
            temperature_c=24.5 + index,
            humidity_pct=80,
        )
        for index in range(3)
    ]

    result = ingest_readings(device, readings)

    assert result == {"accepted": 3, "duplicates": 0, "alerts_created": 0}
    stored = IoTReading.objects.filter(
        tenant=tenant, device=device, kumbung=kumbung
    ).order_by("device_log_id")
    assert stored.count() == 3
    first = stored.first()
    assert first.device_log_id == "log-0"
    assert first.temperature_c == Decimal("24.50")
    assert first.humidity_pct == Decimal("80.00")
    assert first.occurred_at == base
    assert timezone.is_aware(first.occurred_at)


def test_idempotent_retry(tenant, device_creds):
    device, _ = device_creds
    readings = [
        _payload(
            f"log-{index}",
            occurred_at=datetime(2026, 12, 31, 1, index, tzinfo=UTC),
            temperature_c=24,
            humidity_pct=80,
        )
        for index in range(3)
    ]

    first = ingest_readings(device, readings)
    retry = ingest_readings(device, readings)

    assert first == {"accepted": 3, "duplicates": 0, "alerts_created": 0}
    assert retry == {"accepted": 0, "duplicates": 3, "alerts_created": 0}
    assert IoTReading.objects.filter(tenant=tenant, device=device).count() == 3


def test_batch_over_500_rejected(tenant, device_creds):
    device, _ = device_creds
    readings = [
        _payload(f"log-{index}", temperature_c=24) for index in range(501)
    ]

    with pytest.raises(IoTPayloadError):
        ingest_readings(device, readings)

    assert IoTReading.objects.filter(tenant=tenant, device=device).count() == 0


def test_naive_datetime_rejected(tenant, device_creds):
    device, _ = device_creds
    readings = [
        _payload("log-valid", temperature_c=24),
        _payload(
            "log-naive",
            occurred_at=datetime(2026, 12, 31, 1, 0),
            temperature_c=25,
        ),
    ]

    with pytest.raises(IoTPayloadError):
        ingest_readings(device, readings)

    assert IoTReading.objects.filter(tenant=tenant, device=device).count() == 0


def test_implausible_metric_sensor_invalid(tenant, kumbung, device_creds):
    device, _ = device_creds
    readings = [_payload("log-hot", temperature_c=999, humidity_pct=80)]

    result = ingest_readings(device, readings)

    assert result == {"accepted": 0, "duplicates": 0, "alerts_created": 1}
    assert not IoTReading.objects.filter(
        tenant=tenant, device=device, device_log_id="log-hot"
    ).exists()
    alert = IoTAlert.objects.get(
        tenant=tenant, kumbung=kumbung, kind=IoTAlert.Kind.SENSOR_INVALID
    )
    assert alert.device_id == device.id
    assert alert.value == Decimal("999")
    assert len(alert.message) <= 200
    assert "999" in alert.message

    retry = ingest_readings(device, readings)

    assert retry["accepted"] == 0
    assert retry["alerts_created"] == 0
    assert IoTAlert.objects.filter(
        tenant=tenant, kumbung=kumbung, kind=IoTAlert.Kind.SENSOR_INVALID
    ).count() == 1


def test_implausible_humidity_rejected(tenant, device_creds):
    device, _ = device_creds
    result = ingest_readings(
        device, [_payload("log-wet", temperature_c=24, humidity_pct=101)]
    )

    assert result["accepted"] == 0
    assert result["alerts_created"] == 1
    assert not IoTReading.objects.filter(
        tenant=tenant, device=device, device_log_id="log-wet"
    ).exists()
    alert = IoTAlert.objects.get(
        tenant=device.tenant, kind=IoTAlert.Kind.SENSOR_INVALID
    )
    assert alert.value == Decimal("101")


def test_plausible_bounds_inclusive(tenant, device_creds):
    device, _ = device_creds
    readings = [
        _payload("log-min", temperature_c=-20, humidity_pct=0),
        _payload("log-max", temperature_c=60, humidity_pct=100),
    ]

    result = ingest_readings(device, readings)

    assert result == {"accepted": 2, "duplicates": 0, "alerts_created": 0}


def test_threshold_alerts_created(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)

    result = ingest_readings(
        device,
        [
            _payload(
                "log-outlier",
                occurred_at=datetime(2026, 12, 31, 1, 0, tzinfo=UTC),
                temperature_c=31.2,
                humidity_pct=80,
            )
        ],
    )

    assert result == {"accepted": 1, "duplicates": 0, "alerts_created": 1}
    alert = IoTAlert.objects.get(
        tenant=tenant, kumbung=kumbung, kind=IoTAlert.Kind.TEMP_HIGH
    )
    assert alert.device_id == device.id
    assert alert.value == Decimal("31.20")
    assert alert.threshold == Decimal("28.00")
    assert "31.20" in alert.message
    assert "28.00" in alert.message

    follow_up = ingest_readings(
        device,
        [
            _payload(
                "log-outlier-2",
                occurred_at=datetime(2026, 12, 31, 1, 5, tzinfo=UTC),
                temperature_c=32,
                humidity_pct=80,
            )
        ],
    )

    assert follow_up == {"accepted": 1, "duplicates": 0, "alerts_created": 0}
    assert IoTAlert.objects.filter(tenant=tenant, kumbung=kumbung).count() == 1


def test_threshold_multiple_alerts_created(tenant, kumbung, device_creds):
    device, _ = device_creds
    _make_threshold(tenant, kumbung)

    result = ingest_readings(
        device,
        [
            _payload(
                "log-low-hum",
                temperature_c=15,
                humidity_pct=95,
            )
        ],
    )

    assert result["accepted"] == 1
    assert result["alerts_created"] == 2
    kinds = set(
        IoTAlert.objects.filter(tenant=tenant, kumbung=kumbung).values_list(
            "kind", flat=True
        )
    )
    assert kinds == {IoTAlert.Kind.TEMP_LOW, IoTAlert.Kind.HUMIDITY_HIGH}


def test_cross_device_kumbung_isolation(
    tenant, kumbung, device_creds, other_tenant
):
    device, _ = device_creds
    other, _ = other_tenant
    other_kumbung = Kumbung.objects.create(tenant=other, name="Kumbung Lain")

    result = ingest_readings(
        device,
        [
            _payload(
                "log-cross",
                temperature_c=24,
                kumbung_id=other_kumbung.id,
                kumbung=other_kumbung.id,
                tenant_id=other.id,
            )
        ],
    )

    assert result["accepted"] == 1
    reading = IoTReading.objects.get(
        tenant=tenant, device=device, device_log_id="log-cross"
    )
    assert reading.kumbung_id == kumbung.id
    assert reading.tenant_id == tenant.id
    assert not IoTReading.objects.filter(kumbung=other_kumbung).exists()


@pytest.mark.parametrize("raw_grid", ["not-a-list", None, 10, {"a": 1}])
def test_non_list_payload_rejected(tenant, device_creds, raw_grid):
    device, _ = device_creds

    with pytest.raises(IoTPayloadError):
        ingest_readings(device, raw_grid)


@pytest.mark.parametrize("item", ["not-a-dict", None, 5])
def test_non_dict_item_rejected(tenant, device_creds, item):
    device, _ = device_creds

    with pytest.raises(IoTPayloadError):
        ingest_readings(device, [item])


def test_missing_metrics_rejected(tenant, device_creds):
    device, _ = device_creds

    with pytest.raises(IoTPayloadError):
        ingest_readings(device, [_payload("log-empty")])


def test_invalid_device_log_id_rejected(tenant, device_creds):
    device, _ = device_creds

    for bad_id in ("", "   ", "x" * 101, None, 123):
        with pytest.raises(IoTPayloadError):
            ingest_readings(device, [_payload(bad_id, temperature_c=24)])
    assert IoTReading.objects.filter(tenant=tenant, device=device).count() == 0


def test_missing_occurred_at_rejected(tenant, device_creds):
    device, _ = device_creds

    with pytest.raises(IoTPayloadError):
        ingest_readings(
            device,
            [{"device_log_id": "log-1", "temperature_c": 24}],
        )


def test_malformed_metric_rejected(tenant, device_creds):
    device, _ = device_creds

    for bad_value in ("abc", "NaN", "Infinity", True):
        with pytest.raises(IoTPayloadError):
            ingest_readings(
                device,
                [_payload("log-bad", temperature_c=bad_value)],
            )
    assert IoTReading.objects.filter(tenant=tenant, device=device).count() == 0


def test_iso_string_timestamps_accepted(tenant, device_creds):
    device, _ = device_creds
    readings = [
        _payload(
            "log-z",
            occurred_at="2026-12-31T01:00:00Z",
            temperature_c=24,
        ),
        _payload(
            "log-offset",
            occurred_at="2026-12-31T08:05:00+07:00",
            humidity_pct=80,
        ),
        _payload(
            "log-tz",
            occurred_at=datetime(
                2026, 12, 31, 9, 10, tzinfo=dt_timezone(timedelta(hours=7))
            ),
            temperature_c=25,
        ),
    ]

    result = ingest_readings(device, readings)

    assert result["accepted"] == 3
    stored = {
        reading.device_log_id: reading
        for reading in IoTReading.objects.filter(tenant=tenant, device=device)
    }
    assert stored["log-z"].occurred_at == datetime(2026, 12, 31, 1, 0, tzinfo=UTC)
    assert stored["log-offset"].occurred_at == datetime(
        2026, 12, 31, 1, 5, tzinfo=UTC
    )
    assert stored["log-tz"].occurred_at == datetime(2026, 12, 31, 2, 10, tzinfo=UTC)


def test_iso_string_without_timezone_rejected(tenant, device_creds):
    device, _ = device_creds

    with pytest.raises(IoTPayloadError):
        ingest_readings(
            device,
            [
                _payload(
                    "log-naive-string",
                    occurred_at="2026-12-31T01:00:00",
                    temperature_c=24,
                )
            ],
        )
    assert IoTReading.objects.filter(tenant=tenant, device=device).count() == 0


def test_existing_reading_from_other_device_does_not_collide(
    tenant, kumbung, device_creds
):
    from iot.device_auth import generate_device_token
    from iot.models import IoTDevice

    first_device, _ = device_creds
    raw, token_hash, last4 = generate_device_token()
    second_device = IoTDevice.objects.create(
        tenant=tenant,
        name="Sensor 2",
        code="IOT-TEST-2",
        token_hash=token_hash,
        token_last4=last4,
        kumbung=kumbung,
    )
    ingest_readings(first_device, [_payload("shared-log", temperature_c=24)])

    result = ingest_readings(
        second_device, [_payload("shared-log", temperature_c=25)]
    )

    assert result["accepted"] == 1
    assert IoTReading.objects.filter(
        tenant=tenant, device=second_device, device_log_id="shared-log"
    ).exists()
    assert IoTReading.objects.filter(tenant=tenant).count() == 2


@pytest.mark.parametrize("raw_value", [1000, 65535, "1e99", "1e1000000"])
def test_oversized_implausible_value_produces_safe_alert(
    tenant, kumbung, device_creds, raw_value
):
    device, _ = device_creds

    result = ingest_readings(
        device, [_payload("log-oversized", temperature_c=raw_value)]
    )

    assert result == {"accepted": 0, "duplicates": 0, "alerts_created": 1}
    assert not IoTReading.objects.filter(
        tenant=tenant, device=device, device_log_id="log-oversized"
    ).exists()
    alert = IoTAlert.objects.get(
        tenant=tenant, kumbung=kumbung, kind=IoTAlert.Kind.SENSOR_INVALID
    )
    assert alert.device_id == device.id
    assert alert.value is None
    assert len(alert.message) <= 200


def test_mixed_batch_preserves_valid_reading(
    tenant, kumbung, device_creds
):
    device, _ = device_creds
    base = datetime(2026, 12, 31, 1, 0, tzinfo=UTC)

    result = ingest_readings(
        device,
        [
            _payload("log-oversized", occurred_at=base, temperature_c=1000),
            _payload(
                "log-valid",
                occurred_at=base + timedelta(minutes=1),
                temperature_c=24,
                humidity_pct=80,
            ),
        ],
    )

    assert result == {"accepted": 1, "duplicates": 0, "alerts_created": 1}
    assert IoTReading.objects.filter(
        tenant=tenant, device=device, device_log_id="log-valid"
    ).exists()
    assert not IoTReading.objects.filter(
        tenant=tenant, device=device, device_log_id="log-oversized"
    ).exists()
    alert = IoTAlert.objects.get(
        tenant=tenant, kumbung=kumbung, kind=IoTAlert.Kind.SENSOR_INVALID
    )
    assert alert.value is None


def test_existing_log_id_duplicate_skips_alerts(tenant, device_creds):
    device, _ = device_creds
    ingest_readings(device, [_payload("log-same", temperature_c=24)])

    result = ingest_readings(
        device, [_payload("log-same", temperature_c=999)]
    )

    assert result == {"accepted": 0, "duplicates": 1, "alerts_created": 0}
    assert not IoTAlert.objects.filter(
        tenant=tenant, kind=IoTAlert.Kind.SENSOR_INVALID
    ).exists()


def test_blank_batch_returns_zeroes(tenant, device_creds):
    device, _ = device_creds

    result = ingest_readings(device, [])

    assert result == {"accepted": 0, "duplicates": 0, "alerts_created": 0}
