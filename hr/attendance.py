"""Perangkat absensi, rekap kehadiran, dan koreksi."""

import hashlib
import hmac
import secrets
import string
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from hr.errors import HRActionError
from hr.models import (
    AttendanceCorrection,
    AttendanceDevice,
    AttendanceEvent,
    PayPeriod,
    Worker,
    WorkerDeviceIdentity,
)
from hr.periods import local_day_bounds
from tenancy.access import tenant_role
from tenancy.models import Membership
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


LOCKED_PERIOD_MESSAGE = (
    "Periode sudah dikunci. Catat penyesuaian di periode berikutnya."
)
PENDING_CORRECTION_MESSAGE = (
    "Masih ada koreksi menunggu persetujuan untuk pekerja dan tanggal ini."
)
WORKER_TENANT_MESSAGE = "Pekerja harus berasal dari tenant yang sama."
ABSENT_TIME_MESSAGE = (
    "Jam masuk dan jam keluar harus kosong bila pekerja tidak hadir."
)
TIME_ORDER_MESSAGE = "Jam keluar tidak boleh mendahului jam masuk."
REJECTION_REASON_MESSAGE = "Alasan penolakan wajib diisi."
CORRECTION_STATUS_MESSAGE = (
    "Koreksi tidak dalam status menunggu persetujuan."
)


SOURCE_LABELS = {
    "event": "Event",
    "correction": "Koreksi",
    "none": "Tidak ada",
}


@dataclass(frozen=True)
class DailyAttendanceRow:
    """Satu baris rekap kehadiran harian seorang pekerja."""

    worker: Worker
    date: date
    is_present: bool
    check_in: time | None
    check_out: time | None
    source: str
    events_count: int

    @property
    def worker_id(self):
        return self.worker.pk

    @property
    def source_label(self):
        """Label Indonesia sumber rekap untuk tampilan dan ekspor."""
        return SOURCE_LABELS.get(self.source, self.source)


def is_date_in_locked_period(tenant, worker, target_date: date) -> bool:
    """True bila target_date berada pada PayPeriod terkunci jadwal pekerja."""
    if tenant is None or worker is None:
        return False
    if worker.tenant_id != tenant.pk:
        return False
    return PayPeriod.objects.filter(
        tenant=tenant,
        schedule_id=worker.pay_schedule_id,
        status=PayPeriod.Status.LOCKED,
        start_date__lte=target_date,
        end_date__gte=target_date,
    ).exists()


def _event_day_info(event, days):
    local_dt = timezone.localtime(event.occurred_at)
    key = (event.worker_id, local_dt.date())
    info = days.get(key)
    if info is None:
        info = {"count": 0, "in": None, "out": None}
        days[key] = info
    info["count"] += 1
    if event.direction == AttendanceEvent.Direction.IN:
        if info["in"] is None or local_dt < info["in"]:
            info["in"] = local_dt
    elif event.direction == AttendanceEvent.Direction.OUT:
        if info["out"] is None or local_dt > info["out"]:
            info["out"] = local_dt
    return info


def _correction_sort_key(correction):
    approved_at = correction.approved_at or datetime.min.replace(tzinfo=UTC)
    return (correction.approved_at is not None, approved_at, correction.pk)


def daily_recap(tenant, schedule, start_date: date, end_date: date) -> list[DailyAttendanceRow]:
    """Hitung rekap kehadiran harian pekerja jadwal dalam rentang tanggal."""
    if start_date > end_date:
        return []

    workers = list(
        Worker.objects.filter(
            tenant=tenant,
            pay_schedule=schedule,
            start_date__lte=end_date,
        )
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=start_date))
        .order_by("full_name", "id")
    )

    start_dt, _ = local_day_bounds(start_date)
    _, end_dt = local_day_bounds(end_date)

    event_days = {}
    events = (
        AttendanceEvent.objects.filter(
            tenant=tenant,
            worker__pay_schedule=schedule,
            worker__isnull=False,
            is_late=False,
            occurred_at__gte=start_dt,
            occurred_at__lt=end_dt,
        )
        .select_related("worker")
        .order_by("occurred_at", "id")
    )
    for event in events:
        _event_day_info(event, event_days)

    latest_corrections = {}
    corrections = (
        AttendanceCorrection.objects.filter(
            tenant=tenant,
            worker__pay_schedule=schedule,
            status=AttendanceCorrection.Status.APPROVED,
            date__gte=start_date,
            date__lte=end_date,
        )
        .select_related("worker")
        .order_by("approved_at", "id")
    )
    for correction in corrections:
        key = (correction.worker_id, correction.date)
        current = latest_corrections.get(key)
        if current is None or _correction_sort_key(correction) > _correction_sort_key(
            current
        ):
            latest_corrections[key] = correction

    rows = []
    one_day = timedelta(days=1)
    for worker in workers:
        current_day = start_date
        while current_day <= end_date:
            key = (worker.pk, current_day)
            event_info = event_days.get(key)
            correction = latest_corrections.get(key)
            events_count = event_info["count"] if event_info else 0
            if correction is not None:
                if correction.is_present:
                    rows.append(
                        DailyAttendanceRow(
                            worker=worker,
                            date=current_day,
                            is_present=True,
                            check_in=correction.check_in,
                            check_out=correction.check_out,
                            source="correction",
                            events_count=events_count,
                        )
                    )
                else:
                    rows.append(
                        DailyAttendanceRow(
                            worker=worker,
                            date=current_day,
                            is_present=False,
                            check_in=None,
                            check_out=None,
                            source="correction",
                            events_count=events_count,
                        )
                    )
            elif event_info is not None:
                check_in = event_info["in"].time() if event_info["in"] else None
                check_out = event_info["out"].time() if event_info["out"] else None
                rows.append(
                    DailyAttendanceRow(
                        worker=worker,
                        date=current_day,
                        is_present=True,
                        check_in=check_in,
                        check_out=check_out,
                        source="event",
                        events_count=events_count,
                    )
                )
            else:
                rows.append(
                    DailyAttendanceRow(
                        worker=worker,
                        date=current_day,
                        is_present=False,
                        check_in=None,
                        check_out=None,
                        source="none",
                        events_count=0,
                    )
                )
            current_day += one_day

    rows.sort(key=lambda row: (row.date, row.worker.full_name.casefold(), row.worker.id))
    return rows


def unmapped_events_queryset(tenant, schedule=None):
    """Query event absensi yang belum terpetakan ke pekerja."""
    queryset = AttendanceEvent.objects.filter(
        tenant=tenant, worker__isnull=True
    ).select_related("device")
    if schedule is not None:
        queryset = queryset.filter(
            Exists(
                WorkerDeviceIdentity.objects.filter(
                    tenant=tenant,
                    worker__pay_schedule=schedule,
                    device_id=OuterRef("device_id"),
                    device_user_id=OuterRef("device_user_id"),
                )
            )
        )
    return queryset


def unmapped_event_count(tenant, schedule=None) -> int:
    """Jumlah event absensi belum terpetakan."""
    return unmapped_events_queryset(tenant, schedule=schedule).count()


def _is_auto_approver(user, tenant) -> bool:
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return tenant_role(user, tenant) in (
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
    )


def _user_or_none(user):
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if getattr(user, "pk", None) is None:
        return None
    return user


def create_correction(
    tenant,
    *,
    worker,
    date,
    is_present,
    check_in=None,
    check_out=None,
    reason,
    user,
) -> AttendanceCorrection:
    """Buat koreksi kehadiran; owner/admin langsung approved, manager pending."""
    if worker is None or worker.tenant_id != tenant.pk:
        raise HRActionError(WORKER_TENANT_MESSAGE)
    if not is_present and (check_in is not None or check_out is not None):
        raise HRActionError(ABSENT_TIME_MESSAGE)
    if check_in is not None and check_out is not None and check_out < check_in:
        raise HRActionError(TIME_ORDER_MESSAGE)

    with transaction.atomic():
        locked_worker = (
            Worker.objects.select_for_update()
            .filter(pk=worker.pk, tenant=tenant)
            .first()
        )
        if locked_worker is None:
            raise HRActionError(WORKER_TENANT_MESSAGE)
        if is_date_in_locked_period(tenant, locked_worker, date):
            raise HRActionError(LOCKED_PERIOD_MESSAGE)
        if AttendanceCorrection.objects.filter(
            tenant=tenant,
            worker=locked_worker,
            date=date,
            status=AttendanceCorrection.Status.PENDING,
        ).exists():
            raise HRActionError(PENDING_CORRECTION_MESSAGE)

        now = timezone.now()
        requester = _user_or_none(user)
        auto_approved = _is_auto_approver(user, tenant)
        status = (
            AttendanceCorrection.Status.APPROVED
            if auto_approved
            else AttendanceCorrection.Status.PENDING
        )
        return AttendanceCorrection.objects.create(
            tenant=tenant,
            worker=locked_worker,
            date=date,
            is_present=bool(is_present),
            check_in=check_in,
            check_out=check_out,
            reason=(reason or "").strip(),
            status=status,
            requested_by=requester,
            requested_at=now,
            approved_by=requester if auto_approved else None,
            approved_at=now if auto_approved else None,
        )


def approve_correction(correction, *, user) -> AttendanceCorrection:
    """Setujui koreksi pending; tolak bila tanggal kini di periode terkunci."""
    with transaction.atomic():
        locked = (
            AttendanceCorrection.objects.select_for_update()
            .select_related("tenant", "worker")
            .get(pk=correction.pk)
        )
        if locked.status != AttendanceCorrection.Status.PENDING:
            raise HRActionError(CORRECTION_STATUS_MESSAGE)
        if is_date_in_locked_period(locked.tenant, locked.worker, locked.date):
            raise HRActionError(LOCKED_PERIOD_MESSAGE)
        locked.status = AttendanceCorrection.Status.APPROVED
        locked.approved_by = _user_or_none(user)
        locked.approved_at = timezone.now()
        locked.save(
            update_fields=[
                "status",
                "approved_by",
                "approved_at",
                "updated_at",
            ]
        )
        return locked


def reject_correction(
    correction, *, user, rejection_reason
) -> AttendanceCorrection:
    """Tolak koreksi pending dengan alasan penolakan wajib."""
    if not isinstance(rejection_reason, str) or not rejection_reason.strip():
        raise HRActionError(REJECTION_REASON_MESSAGE)
    with transaction.atomic():
        locked = (
            AttendanceCorrection.objects.select_for_update()
            .select_related("tenant", "worker")
            .get(pk=correction.pk)
        )
        if locked.status != AttendanceCorrection.Status.PENDING:
            raise HRActionError(CORRECTION_STATUS_MESSAGE)
        locked.status = AttendanceCorrection.Status.REJECTED
        locked.approved_by = _user_or_none(user)
        locked.approved_at = timezone.now()
        locked.rejection_reason = rejection_reason.strip()
        locked.save(
            update_fields=[
                "status",
                "approved_by",
                "approved_at",
                "rejection_reason",
                "updated_at",
            ]
        )
        return locked


def attendance_events_for_period(tenant, schedule, start_date, end_date):
    """Query event periode termasuk event terlambat untuk tampilan status."""
    start_dt, _ = local_day_bounds(start_date)
    _, end_dt = local_day_bounds(end_date)
    return (
        AttendanceEvent.objects.filter(
            tenant=tenant,
            worker__pay_schedule=schedule,
            worker__isnull=False,
            occurred_at__gte=start_dt,
            occurred_at__lt=end_dt,
        )
        .select_related("worker", "device")
        .order_by("occurred_at", "id")
    )
