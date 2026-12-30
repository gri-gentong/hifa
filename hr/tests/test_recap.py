from collections import Counter
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone

import pytest
from django.utils import timezone

from hr.attendance import (
    DailyAttendanceRow,
    approve_correction,
    attendance_events_for_period,
    create_correction,
    daily_recap,
    is_date_in_locked_period,
    reject_correction,
    unmapped_event_count,
    unmapped_events_queryset,
)
from hr.errors import HRActionError
from hr.models import (
    AttendanceCorrection,
    AttendanceDevice,
    AttendanceEvent,
    PayPeriod,
    PaySchedule,
    Worker,
)
from tenancy.models import Membership

pytestmark = pytest.mark.django_db

JAKARTA = dt_timezone(timedelta(hours=7))
LOCKED_MESSAGE = "Periode sudah dikunci. Catat penyesuaian di periode berikutnya."


@pytest.fixture
def schedule(tenant):
    return PaySchedule.objects.create(
        tenant=tenant,
        name="Mingguan Senin",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )


@pytest.fixture
def worker(tenant, schedule):
    return Worker.objects.create(
        tenant=tenant,
        full_name="Budi Santoso",
        employee_code="K-001",
        pay_type=Worker.PayType.DAILY,
        daily_rate="120000",
        pay_schedule=schedule,
        start_date=date(2026, 1, 1),
    )


@pytest.fixture
def device(tenant):
    return AttendanceDevice.objects.create(
        tenant=tenant, name="Perangkat Pintu", code="DEV-UTAMA01"
    )


@pytest.fixture
def second_device(tenant):
    return AttendanceDevice.objects.create(
        tenant=tenant, name="Perangkat Gudang", code="DEV-GUDANG2"
    )


def _make_event(
    tenant,
    device,
    worker,
    occurred_at,
    direction=AttendanceEvent.Direction.IN,
    *,
    log_id=None,
    device_user_id="12",
    is_late=False,
):
    return AttendanceEvent.objects.create(
        tenant=tenant,
        device=device,
        device_user_id=device_user_id,
        occurred_at=occurred_at,
        direction=direction,
        device_log_id=log_id or f"log-{AttendanceEvent.objects.count() + 1}",
        worker=worker,
        is_late=is_late,
    )


def _at(day, hour, minute=0, tz=JAKARTA):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)


def _locked_period(tenant, schedule, start=date(2026, 1, 5), end=date(2026, 1, 11)):
    return PayPeriod.objects.create(
        tenant=tenant,
        schedule=schedule,
        start_date=start,
        end_date=end,
        status=PayPeriod.Status.LOCKED,
        locked_at=timezone.now(),
    )


def test_rekap_pekerja_tanpa_event_menghasilkan_tidak_hadir(tenant, schedule, worker):
    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 7))

    assert len(rows) == 3
    assert all(isinstance(row, DailyAttendanceRow) for row in rows)
    assert [row.date for row in rows] == [
        date(2026, 1, 5),
        date(2026, 1, 6),
        date(2026, 1, 7),
    ]
    for row in rows:
        assert row.worker == worker
        assert row.is_present is False
        assert row.check_in is None
        assert row.check_out is None
        assert row.source == "none"
        assert row.events_count == 0


def test_rekap_kosong_bila_tidak_ada_pekerja(tenant, schedule):
    assert daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11)) == []


def test_rekap_event_in_saja(tenant, schedule, worker, device):
    _make_event(tenant, device, worker, _at(date(2026, 1, 5), 8, 15))

    row = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 5))[0]

    assert row.is_present is True
    assert row.check_in == time(8, 15)
    assert row.check_out is None
    assert row.source == "event"
    assert row.events_count == 1


def test_rekap_event_out_saja(tenant, schedule, worker, device):
    _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 5), 17, 0),
        AttendanceEvent.Direction.OUT,
    )

    row = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 5))[0]

    assert row.is_present is True
    assert row.check_in is None
    assert row.check_out == time(17, 0)
    assert row.source == "event"


def test_rekap_event_in_dan_out_ambil_ekstrem(tenant, schedule, worker, device):
    _make_event(tenant, device, worker, _at(date(2026, 1, 5), 8, 30))
    _make_event(tenant, device, worker, _at(date(2026, 1, 5), 8, 5))
    _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 5), 17, 0),
        AttendanceEvent.Direction.OUT,
    )
    _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 5), 17, 45),
        AttendanceEvent.Direction.OUT,
    )

    row = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 5))[0]

    assert row.is_present is True
    assert row.check_in == time(8, 5)
    assert row.check_out == time(17, 45)
    assert row.events_count == 4


def test_rekap_menggabungkan_event_dua_perangkat_satu_hari(
    tenant, schedule, worker, device, second_device
):
    _make_event(tenant, device, worker, _at(date(2026, 1, 5), 8, 0))
    _make_event(
        tenant,
        second_device,
        worker,
        _at(date(2026, 1, 5), 16, 0),
        AttendanceEvent.Direction.OUT,
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 5))

    assert len(rows) == 1
    assert rows[0].is_present is True
    assert rows[0].check_in == time(8, 0)
    assert rows[0].check_out == time(16, 0)
    assert rows[0].events_count == 2


def test_rekap_mengabaikan_event_terlambat(tenant, schedule, worker, device):
    _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 5), 8, 0),
        is_late=True,
    )

    row = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 5))[0]

    assert row.is_present is False
    assert row.source == "none"
    assert row.events_count == 0


def test_rekap_koreksi_approved_menimpa_event_hadir_jadi_tidak_hadir(
    tenant, schedule, worker, device, owner
):
    _make_event(tenant, device, worker, _at(date(2026, 1, 5), 8, 0))
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=False,
        reason="Salah absen",
        status=AttendanceCorrection.Status.APPROVED,
        requested_by=owner,
        approved_by=owner,
        approved_at=timezone.now(),
    )

    row = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 5))[0]

    assert row.is_present is False
    assert row.check_in is None
    assert row.check_out is None
    assert row.source == "correction"
    assert row.events_count == 1


def test_rekap_koreksi_approved_menambah_hadir_tanpa_event(
    tenant, schedule, worker, owner
):
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        check_in=time(9, 0),
        check_out=time(15, 0),
        reason="Hadir manual",
        status=AttendanceCorrection.Status.APPROVED,
        requested_by=owner,
        approved_by=owner,
        approved_at=timezone.now(),
    )

    row = daily_recap(tenant, schedule, date(2026, 1, 6), date(2026, 1, 6))[0]

    assert row.is_present is True
    assert row.check_in == time(9, 0)
    assert row.check_out == time(15, 0)
    assert row.source == "correction"
    assert row.events_count == 0


def test_rekap_koreksi_approved_boleh_tanpa_jam(tenant, schedule, worker, owner):
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        reason="Hadir tanpa jam",
        status=AttendanceCorrection.Status.APPROVED,
        requested_by=owner,
        approved_by=owner,
        approved_at=timezone.now(),
    )

    row = daily_recap(tenant, schedule, date(2026, 1, 6), date(2026, 1, 6))[0]

    assert row.is_present is True
    assert row.check_in is None
    assert row.check_out is None
    assert row.source == "correction"


def test_rekap_koreksi_terbaru_berdasarkan_approved_at_dan_id(
    tenant, schedule, worker, owner
):
    older = timezone.now() - timedelta(hours=2)
    newer = timezone.now() - timedelta(hours=1)
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        check_in=time(7, 0),
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=owner,
        approved_at=newer,
    )
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=False,
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=owner,
        approved_at=older,
    )
    # approved_at sama; id lebih besar menang.
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        check_in=time(8, 0),
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=owner,
        approved_at=newer,
    )
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=False,
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=owner,
        approved_at=newer,
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 6))

    assert rows[0].is_present is True
    assert rows[0].check_in == time(7, 0)
    assert rows[1].is_present is False
    assert rows[1].source == "correction"


def test_rekap_koreksi_pending_dan_rejected_tidak_mengubah(tenant, schedule, worker, owner):
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        status=AttendanceCorrection.Status.PENDING,
        requested_by=owner,
        requested_at=timezone.now(),
    )
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        status=AttendanceCorrection.Status.REJECTED,
        rejection_reason="Tidak valid",
        approved_by=owner,
        approved_at=timezone.now(),
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 6))

    assert all(row.is_present is False for row in rows)
    assert all(row.source == "none" for row in rows)


def test_rekap_tanggal_di_luar_rentang_diabaikan(tenant, schedule, worker, device, owner):
    _make_event(tenant, device, worker, _at(date(2026, 1, 4), 8, 0), log_id="before")
    _make_event(tenant, device, worker, _at(date(2026, 1, 12), 8, 0), log_id="after")
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 12),
        is_present=True,
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=owner,
        approved_at=timezone.now(),
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 11))

    assert len(rows) == 7
    assert all(row.is_present is False for row in rows)
    assert all(row.source == "none" for row in rows)


def test_rekap_isolasi_tenant(tenant, schedule, worker, device, other_tenant):
    other, other_owner = other_tenant
    other_schedule = PaySchedule.objects.create(
        tenant=other,
        name="Mingguan Lain",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )
    other_worker = Worker.objects.create(
        tenant=other,
        full_name="Pekerja Lain",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=other_schedule,
        start_date=date(2026, 1, 1),
    )
    other_device = AttendanceDevice.objects.create(
        tenant=other, name="Perangkat Lain", code="DEV-LAIN001"
    )
    _make_event(
        other,
        other_device,
        other_worker,
        _at(date(2026, 1, 5), 8, 0),
        device_user_id="99",
    )
    _make_event(tenant, device, worker, _at(date(2026, 1, 6), 8, 0))
    # Event tenant lain yang menempel ke worker tenant ini tidak boleh terbaca.
    _make_event(
        other,
        other_device,
        worker,
        _at(date(2026, 1, 7), 8, 0),
        device_user_id="98",
    )
    AttendanceCorrection.objects.create(
        tenant=other,
        worker=other_worker,
        date=date(2026, 1, 5),
        is_present=True,
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=other_owner,
        approved_at=timezone.now(),
    )
    AttendanceCorrection.objects.create(
        tenant=other,
        worker=worker,
        date=date(2026, 1, 8),
        is_present=True,
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=other_owner,
        approved_at=timezone.now(),
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 8))

    assert len(rows) == 4
    assert {row.worker_id for row in rows} == {worker.pk}
    present_dates = {row.date for row in rows if row.is_present}
    assert present_dates == {date(2026, 1, 6)}
    other_rows = daily_recap(other, other_schedule, date(2026, 1, 5), date(2026, 1, 5))
    assert len(other_rows) == 1
    assert other_rows[0].is_present is True


def test_rekap_hanya_pekerja_jadwal_dan_jendela_kerja(tenant, schedule, worker):
    other_schedule = PaySchedule.objects.create(
        tenant=tenant,
        name="Bulanan",
        frequency=PaySchedule.Frequency.MONTHLY,
        anchor_date=date(2026, 1, 1),
    )
    Worker.objects.create(
        tenant=tenant,
        full_name="Jadwal Lain",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=other_schedule,
        start_date=date(2026, 1, 1),
    )
    Worker.objects.create(
        tenant=tenant,
        full_name="Belum Mulai",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=schedule,
        start_date=date(2026, 2, 1),
    )
    late_worker = Worker.objects.create(
        tenant=tenant,
        full_name="Ahmad Mulai",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=schedule,
        start_date=date(2026, 1, 7),
        end_date=date(2026, 1, 8),
        is_active=False,
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 9))

    assert {row.worker_id for row in rows} == {worker.pk, late_worker.pk}
    late_rows = [row for row in rows if row.worker_id == late_worker.pk]
    assert [row.date for row in late_rows] == [
        date(2026, 1, 5),
        date(2026, 1, 6),
        date(2026, 1, 7),
        date(2026, 1, 8),
        date(2026, 1, 9),
    ]
    # urut tanggal lalu nama
    assert rows[0].date == date(2026, 1, 5)
    assert [(row.date, row.worker.full_name) for row in rows] == sorted(
        [(row.date, row.worker.full_name) for row in rows]
    )


def test_rekap_event_dan_koreksi_di_luar_jendela_kerja_tetap_dihitung(
    tenant, schedule, owner, device
):
    worker = Worker.objects.create(
        tenant=tenant,
        full_name="Pekerja Jendela",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=schedule,
        start_date=date(2026, 1, 7),
        end_date=date(2026, 1, 8),
    )
    _make_event(tenant, device, worker, _at(date(2026, 1, 5), 8, 0))
    AttendanceCorrection.objects.create(
        tenant=tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        check_in=time(9, 0),
        reason="Koreksi di luar jendela",
        status=AttendanceCorrection.Status.APPROVED,
        approved_by=owner,
        approved_at=timezone.now(),
    )

    rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 9))

    assert len(rows) == 5
    by_date = {row.date: row for row in rows}
    assert by_date[date(2026, 1, 5)].is_present is True
    assert by_date[date(2026, 1, 5)].source == "event"
    assert by_date[date(2026, 1, 6)].is_present is True
    assert by_date[date(2026, 1, 6)].source == "correction"
    assert by_date[date(2026, 1, 9)].is_present is False
    assert by_date[date(2026, 1, 9)].source == "none"


def test_rekap_banyak_pekerja_query_konstan(
    tenant, schedule, device, django_assert_num_queries
):
    workers = [
        Worker.objects.create(
            tenant=tenant,
            full_name=f"Pekerja {index:02d}",
            pay_type=Worker.PayType.DAILY,
            daily_rate="100000",
            pay_schedule=schedule,
            start_date=date(2025, 12, 1),
        )
        for index in range(60)
    ]
    events = []
    for index, worker in enumerate(workers):
        events.append(
            AttendanceEvent(
                tenant=tenant,
                device=device,
                device_user_id=str(index),
                occurred_at=_at(date(2026, 1, 5), 8, 0),
                direction=AttendanceEvent.Direction.IN,
                device_log_id=f"bulk-{index}",
                worker=worker,
            )
        )
    AttendanceEvent.objects.bulk_create(events)
    AttendanceCorrection.objects.bulk_create(
        [
            AttendanceCorrection(
                tenant=tenant,
                worker=worker,
                date=date(2026, 1, 6),
                is_present=True,
                status=AttendanceCorrection.Status.APPROVED,
                approved_at=timezone.now(),
            )
            for worker in workers[:30]
        ]
    )

    with django_assert_num_queries(3):
        rows = daily_recap(tenant, schedule, date(2026, 1, 5), date(2026, 1, 7))

    assert len(rows) == 60 * 3
    by_worker_date = {(row.worker_id, row.date): row for row in rows}
    assert by_worker_date[(workers[0].pk, date(2026, 1, 5))].is_present is True
    assert by_worker_date[(workers[0].pk, date(2026, 1, 6))].source == "correction"
    assert by_worker_date[(workers[59].pk, date(2026, 1, 6))].source == "none"


def test_is_date_in_locked_period(tenant, schedule, worker, other_tenant):
    assert is_date_in_locked_period(tenant, worker, date(2026, 1, 5)) is False
    _locked_period(tenant, schedule)

    assert is_date_in_locked_period(tenant, worker, date(2026, 1, 5)) is True
    assert is_date_in_locked_period(tenant, worker, date(2026, 1, 11)) is True
    assert is_date_in_locked_period(tenant, worker, date(2026, 1, 12)) is False

    other, _owner = other_tenant
    assert is_date_in_locked_period(other, worker, date(2026, 1, 5)) is False


def test_create_correction_owner_langsung_approved(tenant, schedule, worker, owner):
    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        check_in=time(8, 0),
        check_out=time(17, 0),
        reason="Lupa absen",
        user=owner,
    )

    assert correction.status == AttendanceCorrection.Status.APPROVED
    assert correction.approved_by == owner
    assert correction.approved_at is not None
    assert correction.requested_by == owner
    assert correction.requested_at is not None
    assert correction.tenant == tenant
    assert correction.worker == worker


def test_create_correction_admin_langsung_approved(
    tenant, schedule, worker, make_member
):
    admin = make_member("admin@hifa", Membership.Role.ADMIN)

    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=False,
        reason="Tidak hadir",
        user=admin,
    )

    assert correction.status == AttendanceCorrection.Status.APPROVED
    assert correction.approved_by == admin


def test_create_correction_manager_pending(tenant, schedule, worker, make_member):
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)

    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        check_in=time(8, 0),
        reason="Koreksi hadir",
        user=manager,
    )

    assert correction.status == AttendanceCorrection.Status.PENDING
    assert correction.requested_by == manager
    assert correction.requested_at is not None
    assert correction.approved_by is None
    assert correction.approved_at is None


def test_create_correction_menolak_pending_ganda(tenant, schedule, worker, make_member):
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        reason="Pertama",
        user=manager,
    )

    with pytest.raises(HRActionError) as exc:
        create_correction(
            tenant,
            worker=worker,
            date=date(2026, 1, 5),
            is_present=False,
            reason="Kedua",
            user=manager,
        )

    assert str(exc.value) == (
        "Masih ada koreksi menunggu persetujuan untuk pekerja dan tanggal ini."
    )
    assert (
        AttendanceCorrection.objects.filter(
            tenant=tenant,
            worker=worker,
            date=date(2026, 1, 5),
            status=AttendanceCorrection.Status.PENDING,
        ).count()
        == 1
    )


def test_create_correction_menolak_tanggal_terkunci(
    tenant, schedule, worker, owner
):
    _locked_period(tenant, schedule)

    with pytest.raises(HRActionError) as exc:
        create_correction(
            tenant,
            worker=worker,
            date=date(2026, 1, 5),
            is_present=True,
            reason="Terlambat",
            user=owner,
        )

    assert str(exc.value) == LOCKED_MESSAGE
    assert AttendanceCorrection.objects.count() == 0


@pytest.mark.parametrize(
    "kwargs,message",
    [
        (
            {
                "is_present": False,
                "check_in": time(8, 0),
                "reason": "x",
            },
            "Jam masuk dan jam keluar harus kosong bila pekerja tidak hadir.",
        ),
        (
            {
                "is_present": False,
                "check_out": time(17, 0),
                "reason": "x",
            },
            "Jam masuk dan jam keluar harus kosong bila pekerja tidak hadir.",
        ),
        (
            {
                "is_present": True,
                "check_in": time(17, 0),
                "check_out": time(8, 0),
                "reason": "x",
            },
            "Jam keluar tidak boleh mendahului jam masuk.",
        ),
    ],
)
def test_create_correction_validasi_jam(tenant, schedule, worker, owner, kwargs, message):
    with pytest.raises(HRActionError) as exc:
        create_correction(
            tenant,
            worker=worker,
            date=date(2026, 1, 5),
            user=owner,
            **kwargs,
        )

    assert str(exc.value) == message
    assert AttendanceCorrection.objects.count() == 0


def test_create_correction_is_present_true_boleh_tanpa_jam(tenant, schedule, worker, owner):
    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        reason="Hadir manual",
        user=owner,
    )

    assert correction.check_in is None
    assert correction.check_out is None
    assert correction.is_present is True


def test_create_correction_menolak_worker_tenant_lain(
    tenant, schedule, other_tenant, owner
):
    other, _other_owner = other_tenant
    other_schedule = PaySchedule.objects.create(
        tenant=other,
        name="Lain",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )
    other_worker = Worker.objects.create(
        tenant=other,
        full_name="Pekerja Lain",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=other_schedule,
        start_date=date(2026, 1, 1),
    )

    with pytest.raises(HRActionError):
        create_correction(
            tenant,
            worker=other_worker,
            date=date(2026, 1, 5),
            is_present=True,
            reason="Salah tenant",
            user=owner,
        )

    assert AttendanceCorrection.objects.count() == 0


def test_approve_correction_mengubah_status(tenant, schedule, worker, make_member):
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    owner_like = make_member("admin@hifa", Membership.Role.ADMIN)
    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        check_in=time(8, 0),
        reason="Koreksi",
        user=manager,
    )

    approved = approve_correction(correction, user=owner_like)

    approved.refresh_from_db()
    assert approved.status == AttendanceCorrection.Status.APPROVED
    assert approved.approved_by == owner_like
    assert approved.approved_at is not None


def test_reject_correction_mengubah_status_dan_wajib_alasan(
    tenant, schedule, worker, make_member
):
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    owner = make_member("pemilik2@hifa", Membership.Role.OWNER)
    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        reason="Koreksi",
        user=manager,
    )

    with pytest.raises(HRActionError):
        reject_correction(correction, user=owner, rejection_reason="   ")
    correction.refresh_from_db()
    assert correction.status == AttendanceCorrection.Status.PENDING

    rejected = reject_correction(correction, user=owner, rejection_reason="Tidak sesuai")
    rejected.refresh_from_db()
    assert rejected.status == AttendanceCorrection.Status.REJECTED
    assert rejected.approved_by == owner
    assert rejected.approved_at is not None
    assert rejected.rejection_reason == "Tidak sesuai"


def test_approve_correction_wajib_pending(tenant, schedule, worker, owner):
    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 6),
        is_present=True,
        reason="Koreksi",
        user=owner,
    )
    assert correction.status == AttendanceCorrection.Status.APPROVED

    with pytest.raises(HRActionError):
        approve_correction(correction, user=owner)
    with pytest.raises(HRActionError):
        reject_correction(correction, user=owner, rejection_reason="x")


def test_approve_correction_menolak_periode_terkunci(
    tenant, schedule, worker, make_member
):
    manager = make_member("manajer@hifa", Membership.Role.MANAGER)
    owner = make_member("pemilik2@hifa", Membership.Role.OWNER)
    correction = create_correction(
        tenant,
        worker=worker,
        date=date(2026, 1, 5),
        is_present=True,
        reason="Koreksi",
        user=manager,
    )
    _locked_period(tenant, schedule)

    with pytest.raises(HRActionError) as exc:
        approve_correction(correction, user=owner)

    assert str(exc.value) == LOCKED_MESSAGE
    correction.refresh_from_db()
    assert correction.status == AttendanceCorrection.Status.PENDING


def test_attendance_events_for_period_termasuk_terlambat_dan_urut(
    tenant, schedule, worker, device, other_tenant
):
    late_event = _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 6), 8, 0),
        is_late=True,
        log_id="late",
    )
    early_event = _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 5), 7, 0),
        log_id="early",
    )
    _make_event(
        tenant,
        device,
        worker,
        _at(date(2026, 1, 12), 7, 0),
        log_id="outside",
    )
    other, _other_owner = other_tenant
    other_device = AttendanceDevice.objects.create(
        tenant=other, name="Perangkat Lain", code="DEV-LAIN001"
    )
    _make_event(
        other,
        other_device,
        worker,
        _at(date(2026, 1, 5), 7, 0),
        log_id="other-tenant",
    )

    events = list(
        attendance_events_for_period(
            tenant, schedule, date(2026, 1, 5), date(2026, 1, 11)
        )
    )

    assert events == [early_event, late_event]


def test_unmapped_events_queryset_dan_count(tenant, schedule, device, other_tenant):
    unmapped = _make_event(
        tenant,
        device,
        None,
        _at(date(2026, 1, 5), 8, 0),
        log_id="unmapped-1",
        device_user_id="404",
    )
    mapped = _make_event(
        tenant,
        device,
        Worker.objects.create(
            tenant=tenant,
            full_name="Budi",
            pay_type=Worker.PayType.DAILY,
            daily_rate="100000",
            pay_schedule=schedule,
            start_date=date(2026, 1, 1),
        ),
        _at(date(2026, 1, 5), 8, 0),
        log_id="mapped-1",
    )
    other, other_owner = other_tenant
    other_schedule = PaySchedule.objects.create(
        tenant=other,
        name="Lain",
        frequency=PaySchedule.Frequency.WEEKLY,
        anchor_date=date(2026, 1, 5),
    )
    other_device = AttendanceDevice.objects.create(
        tenant=other, name="Perangkat Lain", code="DEV-LAIN001"
    )
    other_worker = Worker.objects.create(
        tenant=other,
        full_name="Lain",
        pay_type=Worker.PayType.DAILY,
        daily_rate="100000",
        pay_schedule=other_schedule,
        start_date=date(2026, 1, 1),
    )
    other_unmapped = _make_event(
        other,
        other_device,
        None,
        _at(date(2026, 1, 5), 8, 0),
        log_id="other-unmapped",
        device_user_id="404",
    )

    events = list(unmapped_events_queryset(tenant))
    assert events == [unmapped]
    assert mapped not in events
    assert other_unmapped not in events
    assert unmapped_event_count(tenant) == 1
    assert unmapped_event_count(other) == 1
    # Filter schedule tidak error dan membatasi pada event yang terkait jadwal.
    assert unmapped_event_count(tenant, schedule) == 0
    assert other_worker is not None
    assert Counter(
        AttendanceEvent.objects.filter(tenant=tenant, worker__isnull=True).values_list(
            "id", flat=True
        )
    ) == Counter([unmapped.pk])
