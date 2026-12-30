"""Perangkat absensi, autentikasi token, ingest batch, dan pemetaan pekerja."""

import hashlib
import hmac
import secrets
import string
from collections.abc import Mapping
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from hr.models import (
    AttendanceDevice,
    AttendanceEvent,
    PayPeriod,
    WorkerDeviceIdentity,
)
from tenancy.services import feature_enabled

MAX_BATCH_EVENTS = 500
DEVICE_CODE_ALPHABET = string.ascii_uppercase + string.digits
DEVICE_CODE_LENGTH = 10

INVALID_CREDENTIALS_MESSAGE = "Kredensial perangkat tidak valid."
DEVICE_FORBIDDEN_MESSAGE = "Perangkat tidak diizinkan."


class DeviceAuthError(Exception):
    """Kegagalan autentikasi perangkat dengan kode status HTTP."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


class AttendancePayloadError(Exception):
    """Payload ingest absensi tidak valid; seluruh batch ditolak."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


def hash_device_token(raw: str) -> str:
    """Hash token perangkat dengan SHA-256 dalam bentuk hex."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_device_token() -> tuple[str, str, str]:
    """Buat token mentah acak beserta hash dan 4 karakter terakhirnya."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_device_token(raw), raw[-4:]


def _generate_device_code() -> str:
    suffix = "".join(
        secrets.choice(DEVICE_CODE_ALPHABET) for _ in range(DEVICE_CODE_LENGTH)
    )
    return f"DEV-{suffix}"


def _unique_device_code() -> str:
    code = _generate_device_code()
    while AttendanceDevice.objects.filter(code=code).exists():
        code = _generate_device_code()
    return code


def create_device(tenant, *, name, notes="", user=None):
    """Daftarkan perangkat baru; kembalikan perangkat dan token mentah sekali."""
    if not isinstance(name, str) or not name.strip():
        raise ValidationError({"name": "Nama perangkat wajib diisi."})
    cleaned_name = name.strip()
    if AttendanceDevice.objects.filter(
        tenant=tenant, name__iexact=cleaned_name
    ).exists():
        raise ValidationError(
            {"name": "Nama perangkat sudah digunakan di tenant ini."}
        )

    raw, token_hash, token_last4 = generate_device_token()
    device = AttendanceDevice.objects.create(
        tenant=tenant,
        name=cleaned_name,
        code=_unique_device_code(),
        notes=notes or "",
        token_hash=token_hash,
        token_last4=token_last4,
    )
    return device, raw


def rotate_device_token(device, *, user=None) -> str:
    """Ganti token perangkat dan kembalikan token mentah baru."""
    raw, token_hash, token_last4 = generate_device_token()
    device.token_hash = token_hash
    device.token_last4 = token_last4
    device.save(update_fields=["token_hash", "token_last4", "updated_at"])
    return raw


def set_device_active(device, is_active: bool, *, user=None) -> AttendanceDevice:
    """Aktifkan atau nonaktifkan perangkat."""
    device.is_active = bool(is_active)
    device.save(update_fields=["is_active", "updated_at"])
    return device


def verify_device_credentials(code: str, token: str) -> AttendanceDevice:
    """Autentikasi kode dan token perangkat tanpa membocorkan detail rahasia."""
    if not isinstance(code, str) or not code.strip():
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)
    if not isinstance(token, str) or not token.strip():
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)

    device = (
        AttendanceDevice.objects.select_related("tenant")
        .filter(code=code.strip())
        .first()
    )
    if device is None:
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)

    provided_hash = hash_device_token(token)
    stored_hash = device.token_hash or ""
    if not hmac.compare_digest(provided_hash, stored_hash):
        raise DeviceAuthError(401, INVALID_CREDENTIALS_MESSAGE)

    if not device.is_active or not feature_enabled(device.tenant, "hr"):
        raise DeviceAuthError(403, DEVICE_FORBIDDEN_MESSAGE)
    return device


def _clean_required_string(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _parse_occurred_at(value, label: str) -> datetime:
    if isinstance(value, datetime):
        occurred_at = value
    else:
        if not isinstance(value, str) or not value.strip():
            raise AttendancePayloadError(f"occurred_at {label} wajib diisi.")
        try:
            occurred_at = datetime.fromisoformat(value.strip())
        except (TypeError, ValueError):
            raise AttendancePayloadError(
                f"Format occurred_at {label} tidak valid."
            ) from None
    if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
        raise AttendancePayloadError(
            f"occurred_at {label} wajib menyertakan offset zona waktu."
        )
    return occurred_at


def _normalize_event(item, index: int) -> dict:
    label = f"event ke-{index}"
    if not isinstance(item, Mapping):
        raise AttendancePayloadError(f"{label.capitalize()} harus berupa objek.")

    device_log_id = _clean_required_string(item.get("device_log_id"))
    if device_log_id is None:
        raise AttendancePayloadError(f"device_log_id {label} wajib diisi.")
    if len(device_log_id) > 100:
        raise AttendancePayloadError(
            f"device_log_id {label} maksimal 100 karakter."
        )

    device_user_id = _clean_required_string(item.get("device_user_id"))
    if device_user_id is None:
        raise AttendancePayloadError(f"device_user_id {label} wajib diisi.")
    if len(device_user_id) > 100:
        raise AttendancePayloadError(
            f"device_user_id {label} maksimal 100 karakter."
        )

    direction = item.get("direction")
    if direction not in (
        AttendanceEvent.Direction.IN,
        AttendanceEvent.Direction.OUT,
    ):
        raise AttendancePayloadError(
            f"direction {label} harus bernilai 'in' atau 'out'."
        )

    occurred_at = _parse_occurred_at(item.get("occurred_at"), label)

    verification_mode = item.get("verification_mode", "")
    if verification_mode is None:
        verification_mode = ""
    if not isinstance(verification_mode, str):
        raise AttendancePayloadError(
            f"verification_mode {label} harus berupa string."
        )
    verification_mode = verification_mode.strip()
    if len(verification_mode) > 40:
        raise AttendancePayloadError(
            f"verification_mode {label} maksimal 40 karakter."
        )

    return {
        "device_log_id": device_log_id,
        "device_user_id": device_user_id,
        "occurred_at": occurred_at,
        "direction": direction,
        "verification_mode": verification_mode,
    }


def _normalize_event_list(events) -> list[dict]:
    if not isinstance(events, (list, tuple)):
        raise AttendancePayloadError("Field events wajib berupa daftar.")
    if not 1 <= len(events) <= MAX_BATCH_EVENTS:
        raise AttendancePayloadError(
            "Daftar events wajib berisi 1 sampai 500 event."
        )
    return [
        _normalize_event(item, index)
        for index, item in enumerate(events, start=1)
    ]


def parse_event_payload(payload) -> list[dict]:
    """Validasi seluruh payload ingest; satu item gagal membatalkan batch."""
    if not isinstance(payload, Mapping):
        raise AttendancePayloadError("Payload harus berupa objek JSON.")
    events = payload.get("events")
    if not isinstance(events, list):
        raise AttendancePayloadError("Field events wajib berupa daftar.")
    return _normalize_event_list(events)


def _load_locked_ranges(tenant, schedule_ids):
    if not schedule_ids:
        return {}
    ranges = {}
    rows = PayPeriod.objects.filter(
        tenant=tenant,
        schedule_id__in=schedule_ids,
        status=PayPeriod.Status.LOCKED,
    ).values_list("schedule_id", "start_date", "end_date")
    for schedule_id, start_date, end_date in rows:
        ranges.setdefault(schedule_id, []).append((start_date, end_date))
    return ranges


def _date_in_locked_ranges(target_date, ranges) -> bool:
    return any(
        start_date <= target_date <= end_date
        for start_date, end_date in ranges
    )


def ingest_attendance_events(device, events, *, received_at=None) -> dict:
    """Simpan batch event absensi secara idempoten dan tandai event terlambat."""
    normalized = _normalize_event_list(events)
    now = received_at or timezone.now()
    accepted = 0
    duplicates = 0
    late = 0

    with transaction.atomic():
        locked_device = (
            AttendanceDevice.objects.select_for_update()
            .select_related("tenant")
            .get(pk=device.pk)
        )
        tenant = locked_device.tenant

        identities = {
            identity.device_user_id: identity.worker
            for identity in WorkerDeviceIdentity.objects.filter(
                tenant=tenant, device=locked_device, is_active=True
            ).select_related("worker")
        }
        locked_ranges = _load_locked_ranges(
            tenant, {worker.pay_schedule_id for worker in identities.values()}
        )

        for item in normalized:
            worker = identities.get(item["device_user_id"])
            worker_ranges = (
                locked_ranges.get(worker.pay_schedule_id, ()) if worker else ()
            )
            local_date = timezone.localtime(item["occurred_at"]).date()
            is_late = bool(
                worker and _date_in_locked_ranges(local_date, worker_ranges)
            )
            event, created = AttendanceEvent.objects.get_or_create(
                tenant=tenant,
                device=locked_device,
                device_log_id=item["device_log_id"],
                defaults={
                    "device_user_id": item["device_user_id"],
                    "occurred_at": item["occurred_at"],
                    "direction": item["direction"],
                    "verification_mode": item["verification_mode"],
                    "worker": worker,
                    "is_late": is_late,
                },
            )
            if created:
                accepted += 1
                if is_late:
                    late += 1
                if received_at is not None:
                    AttendanceEvent.objects.filter(pk=event.pk).update(
                        received_at=received_at
                    )
                    event.received_at = received_at
            else:
                duplicates += 1

        locked_device.last_seen_at = now
        locked_device.save(update_fields=["last_seen_at", "updated_at"])

    device.last_seen_at = locked_device.last_seen_at
    device.updated_at = locked_device.updated_at
    return {"accepted": accepted, "duplicates": duplicates, "late": late}


def authenticate_and_ingest(code, token, payload) -> dict:
    """Verifikasi kredensial perangkat lalu parse dan simpan payload ingest."""
    device = verify_device_credentials(code, token)
    events = parse_event_payload(payload)
    return ingest_attendance_events(device, events)


def create_worker_identity(
    tenant, *, worker, device, device_user_id, user=None
) -> WorkerDeviceIdentity:
    """Petakan ID pengguna perangkat ke pekerja dan backfill event lama."""
    cleaned_user_id = (
        "" if device_user_id is None else str(device_user_id).strip()
    )
    errors = {}
    if worker is None or worker.tenant_id != tenant.pk:
        errors["worker"] = "Pekerja harus berasal dari tenant yang sama."
    if device is None or device.tenant_id != tenant.pk:
        errors["device"] = "Perangkat harus berasal dari tenant yang sama."
    if not cleaned_user_id:
        errors["device_user_id"] = "ID pengguna perangkat wajib diisi."
    if errors:
        raise ValidationError(errors)

    with transaction.atomic():
        AttendanceDevice.objects.select_for_update().get(pk=device.pk)
        if WorkerDeviceIdentity.objects.filter(
            tenant=tenant, device=device, device_user_id=cleaned_user_id
        ).exists():
            raise ValidationError(
                {
                    "device_user_id": (
                        "ID pengguna perangkat sudah dipetakan pada perangkat ini."
                    )
                }
            )
        if WorkerDeviceIdentity.objects.filter(
            tenant=tenant, worker=worker, device=device
        ).exists():
            raise ValidationError(
                {"worker": "Pekerja sudah dipetakan ke perangkat ini."}
            )

        identity = WorkerDeviceIdentity.objects.create(
            tenant=tenant,
            worker=worker,
            device=device,
            device_user_id=cleaned_user_id,
        )

        worker_ranges = _load_locked_ranges(
            tenant, {worker.pay_schedule_id}
        ).get(worker.pay_schedule_id, ())
        events = list(
            AttendanceEvent.objects.select_for_update().filter(
                tenant=tenant,
                device=device,
                device_user_id=cleaned_user_id,
                worker__isnull=True,
            )
        )
        for event in events:
            local_date = timezone.localtime(event.occurred_at).date()
            event.worker = worker
            if _date_in_locked_ranges(local_date, worker_ranges):
                event.is_late = True
        if events:
            AttendanceEvent.objects.bulk_update(
                events, ["worker", "is_late"], batch_size=500
            )
    return identity


def toggle_worker_identity(identity, is_active: bool, *, user=None):
    """Aktifkan atau nonaktifkan pemetaan identitas perangkat."""
    identity.is_active = bool(is_active)
    identity.save(update_fields=["is_active", "updated_at"])
    return identity
