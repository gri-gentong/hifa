"""Batas periode jadwal gaji dan pembantu tanggal lokal modul HR."""

import calendar
from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from hr.models import PayPeriod, PaySchedule

MONTH_ABBREVIATIONS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "Mei",
    "Jun",
    "Jul",
    "Agu",
    "Sep",
    "Okt",
    "Nov",
    "Des",
)


def _clamped_date(year, month, day):
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last_day))


def _shift_month(year, month, offset):
    index = year * 12 + (month - 1) + offset
    shifted_year, shifted_month = divmod(index, 12)
    return shifted_year, shifted_month + 1


def _window_bounds(schedule, target_date, step_days):
    days = (target_date - schedule.anchor_date).days
    start = schedule.anchor_date + timedelta(days=(days // step_days) * step_days)
    return start, start + timedelta(days=step_days - 1)


def _monthly_bounds(schedule, target_date):
    anchor_day = schedule.anchor_date.day
    current_start = _clamped_date(target_date.year, target_date.month, anchor_day)
    if target_date < current_start:
        year, month = _shift_month(target_date.year, target_date.month, -1)
    else:
        year, month = target_date.year, target_date.month
    start = _clamped_date(year, month, anchor_day)
    next_year, next_month = _shift_month(year, month, 1)
    next_start = _clamped_date(next_year, next_month, anchor_day)
    return start, next_start - timedelta(days=1)


def period_bounds_for(schedule: PaySchedule, target_date: date) -> tuple[date, date]:
    """Kembalikan batas inklusif periode jadwal yang memuat target_date."""
    frequency = schedule.frequency
    if frequency == PaySchedule.Frequency.WEEKLY:
        return _window_bounds(schedule, target_date, 7)
    if frequency == PaySchedule.Frequency.BIWEEKLY:
        return _window_bounds(schedule, target_date, 14)
    if frequency == PaySchedule.Frequency.MONTHLY:
        return _monthly_bounds(schedule, target_date)
    raise ValidationError("Frekuensi jadwal gaji tidak dikenal.")


def format_period_range(start_date: date, end_date: date) -> str:
    """Format rentang tanggal periode berbahasa Indonesia."""
    start = (
        f"{start_date.day:02d} {MONTH_ABBREVIATIONS[start_date.month - 1]} "
        f"{start_date.year:04d}"
    )
    end = (
        f"{end_date.day:02d} {MONTH_ABBREVIATIONS[end_date.month - 1]} "
        f"{end_date.year:04d}"
    )
    return f"{start} – {end}"


def ensure_period(tenant, schedule: PaySchedule, target_date: date) -> PayPeriod:
    """Dapatkan atau buat PayPeriod untuk target_date secara idempoten."""
    if schedule.tenant_id != tenant.pk:
        raise ValidationError("Jadwal gaji harus berasal dari tenant yang sama.")
    start_date, end_date = period_bounds_for(schedule, target_date)
    with transaction.atomic():
        periods = PayPeriod.objects.select_for_update().filter(
            tenant=tenant, schedule=schedule
        )
        existing = periods.filter(start_date=start_date).first()
        overlap = periods.exclude(start_date=start_date).filter(
            start_date__lte=end_date, end_date__gte=start_date
        )
        if overlap.exists():
            raise ValidationError(
                "Periode gaji tidak boleh tumpang tindih untuk jadwal yang sama."
            )
        if existing is not None:
            if existing.end_date == end_date:
                return existing
            if existing.status != PayPeriod.Status.OPEN:
                raise ValidationError(
                    "Periode gaji sudah dikunci sehingga batas tanggal tidak dapat diubah."
                )
            existing.end_date = end_date
            existing.save(update_fields=["end_date", "updated_at"])
            return existing
        return PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=start_date,
            end_date=end_date,
        )


def local_day_bounds(day: date) -> tuple[datetime, datetime]:
    """Batas awal inklusif dan akhir eksklusif satu hari lokal yang aware."""
    current_tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), current_tz)
    next_day = day + timedelta(days=1)
    end = timezone.make_aware(datetime.combine(next_day, time.min), current_tz)
    return start, end
