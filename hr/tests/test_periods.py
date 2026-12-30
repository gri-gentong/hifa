from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from hr.models import PayPeriod, PaySchedule
from hr.periods import (
    ensure_period,
    format_period_range,
    local_day_bounds,
    period_bounds_for,
)

pytestmark = pytest.mark.django_db


def _schedule(tenant, frequency, anchor_date, name="Jadwal"):
    return PaySchedule.objects.create(
        tenant=tenant,
        name=name,
        frequency=frequency,
        anchor_date=anchor_date,
    )


class TestPeriodBoundsWeekly:
    def test_mid_week_anchor(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 7)
        )
        assert period_bounds_for(schedule, date(2026, 1, 7)) == (
            date(2026, 1, 7),
            date(2026, 1, 13),
        )
        assert period_bounds_for(schedule, date(2026, 1, 20)) == (
            date(2026, 1, 14),
            date(2026, 1, 20),
        )

    def test_target_before_anchor(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 12)
        )
        assert period_bounds_for(schedule, date(2026, 1, 1)) == (
            date(2025, 12, 29),
            date(2026, 1, 4),
        )
        assert period_bounds_for(schedule, date(2026, 1, 6)) == (
            date(2026, 1, 5),
            date(2026, 1, 11),
        )
        assert period_bounds_for(schedule, date(2026, 1, 11)) == (
            date(2026, 1, 5),
            date(2026, 1, 11),
        )


class TestPeriodBoundsBiweekly:
    def test_windows_step_fourteen_days(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.BIWEEKLY, date(2026, 1, 5)
        )
        assert period_bounds_for(schedule, date(2026, 1, 5)) == (
            date(2026, 1, 5),
            date(2026, 1, 18),
        )
        assert period_bounds_for(schedule, date(2026, 1, 18)) == (
            date(2026, 1, 5),
            date(2026, 1, 18),
        )
        assert period_bounds_for(schedule, date(2026, 1, 19)) == (
            date(2026, 1, 19),
            date(2026, 2, 1),
        )
        assert period_bounds_for(schedule, date(2026, 1, 4)) == (
            date(2025, 12, 22),
            date(2026, 1, 4),
        )


class TestPeriodBoundsMonthly:
    def test_anchor_first_is_calendar_month(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.MONTHLY, date(2026, 1, 1)
        )
        assert period_bounds_for(schedule, date(2026, 2, 15)) == (
            date(2026, 2, 1),
            date(2026, 2, 28),
        )
        assert period_bounds_for(schedule, date(2028, 2, 10)) == (
            date(2028, 2, 1),
            date(2028, 2, 29),
        )

    def test_anchor_mid_month(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.MONTHLY, date(2026, 1, 15)
        )
        assert period_bounds_for(schedule, date(2026, 2, 14)) == (
            date(2026, 1, 15),
            date(2026, 2, 14),
        )
        assert period_bounds_for(schedule, date(2026, 2, 15)) == (
            date(2026, 2, 15),
            date(2026, 3, 14),
        )
        assert period_bounds_for(schedule, date(2026, 2, 20)) == (
            date(2026, 2, 15),
            date(2026, 3, 14),
        )

    def test_anchor_thirty_one_clamped_in_february_and_short_months(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.MONTHLY, date(2026, 1, 31)
        )
        assert period_bounds_for(schedule, date(2026, 2, 15)) == (
            date(2026, 1, 31),
            date(2026, 2, 27),
        )
        assert period_bounds_for(schedule, date(2026, 2, 28)) == (
            date(2026, 2, 28),
            date(2026, 3, 30),
        )
        assert period_bounds_for(schedule, date(2026, 3, 1)) == (
            date(2026, 2, 28),
            date(2026, 3, 30),
        )
        assert period_bounds_for(schedule, date(2026, 4, 15)) == (
            date(2026, 3, 31),
            date(2026, 4, 29),
        )
        assert period_bounds_for(schedule, date(2026, 4, 30)) == (
            date(2026, 4, 30),
            date(2026, 5, 30),
        )

    def test_anchor_thirty_one_leap_february(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.MONTHLY, date(2024, 1, 31)
        )
        assert period_bounds_for(schedule, date(2024, 2, 15)) == (
            date(2024, 1, 31),
            date(2024, 2, 28),
        )
        assert period_bounds_for(schedule, date(2024, 2, 29)) == (
            date(2024, 2, 29),
            date(2024, 3, 30),
        )


class TestFormatPeriodRange:
    def test_same_month(self):
        assert (
            format_period_range(date(2026, 1, 5), date(2026, 1, 11))
            == "05 Jan 2026 – 11 Jan 2026"
        )

    def test_cross_month_and_indonesian_abbreviations(self):
        assert (
            format_period_range(date(2026, 1, 31), date(2026, 2, 27))
            == "31 Jan 2026 – 27 Feb 2026"
        )
        assert (
            format_period_range(date(2026, 8, 1), date(2026, 8, 31))
            == "01 Agu 2026 – 31 Agu 2026"
        )
        assert (
            format_period_range(date(2026, 10, 1), date(2026, 10, 31))
            == "01 Okt 2026 – 31 Okt 2026"
        )
        assert (
            format_period_range(date(2026, 12, 1), date(2026, 12, 31))
            == "01 Des 2026 – 31 Des 2026"
        )


class TestEnsurePeriod:
    def test_idempotent_create_and_lookup(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5)
        )
        first = ensure_period(tenant, schedule, date(2026, 1, 6))
        assert first.start_date == date(2026, 1, 5)
        assert first.end_date == date(2026, 1, 11)
        assert first.status == PayPeriod.Status.OPEN
        again = ensure_period(tenant, schedule, date(2026, 1, 10))
        assert again.pk == first.pk
        assert PayPeriod.objects.filter(tenant=tenant, schedule=schedule).count() == 1

    def test_tenant_mismatch_rejected(self, tenant, other_tenant):
        other, _user = other_tenant
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5)
        )
        with pytest.raises(ValidationError):
            ensure_period(other, schedule, date(2026, 1, 5))
        assert not PayPeriod.objects.filter(schedule=schedule).exists()

    def test_rejects_overlapping_other_period(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5)
        )
        PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=date(2026, 1, 8),
            end_date=date(2026, 1, 14),
        )
        with pytest.raises(ValidationError):
            ensure_period(tenant, schedule, date(2026, 1, 6))
        assert not PayPeriod.objects.filter(
            schedule=schedule, start_date=date(2026, 1, 5)
        ).exists()

    def test_other_schedule_and_tenant_do_not_block(self, tenant, other_tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5), name="A"
        )
        other_schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5), name="B"
        )
        other, _user = other_tenant
        foreign_schedule = _schedule(
            other, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5), name="A"
        )
        PayPeriod.objects.create(
            tenant=tenant,
            schedule=other_schedule,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 11),
        )
        PayPeriod.objects.create(
            tenant=other,
            schedule=foreign_schedule,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 11),
        )
        period = ensure_period(tenant, schedule, date(2026, 1, 6))
        assert period.start_date == date(2026, 1, 5)

    def test_updates_end_date_when_open(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5)
        )
        period = PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 8),
        )
        updated = ensure_period(tenant, schedule, date(2026, 1, 6))
        assert updated.pk == period.pk
        updated.refresh_from_db()
        assert updated.end_date == date(2026, 1, 11)

    def test_does_not_update_end_date_when_locked(self, tenant):
        schedule = _schedule(
            tenant, PaySchedule.Frequency.WEEKLY, date(2026, 1, 5)
        )
        period = PayPeriod.objects.create(
            tenant=tenant,
            schedule=schedule,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 8),
            status=PayPeriod.Status.LOCKED,
        )
        with pytest.raises(ValidationError):
            ensure_period(tenant, schedule, date(2026, 1, 6))
        period.refresh_from_db()
        assert period.end_date == date(2026, 1, 8)


class TestLocalDayBounds:
    def test_bounds_are_aware_and_local_midnight_exclusive_end(self, settings):
        settings.TIME_ZONE = "Asia/Jakarta"
        start, end = local_day_bounds(date(2026, 1, 5))
        assert timezone.is_aware(start)
        assert timezone.is_aware(end)
        assert timezone.localtime(start) == datetime.combine(
            date(2026, 1, 5), time.min, tzinfo=timezone.get_current_timezone()
        )
        assert timezone.localtime(end) == datetime.combine(
            date(2026, 1, 6), time.min, tzinfo=timezone.get_current_timezone()
        )
        assert end - start == timedelta(days=1)
        assert start.astimezone(UTC) == datetime(2026, 1, 4, 17, 0, tzinfo=UTC)
