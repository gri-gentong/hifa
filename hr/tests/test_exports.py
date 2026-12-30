"""Test slip gaji PDF dan ekspor Excel payroll."""

from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.utils import timezone
from openpyxl import load_workbook

from hr.advances import create_advance
from hr.attendance import create_correction
from hr.models import PaySchedule, Worker
from hr.payroll import create_payroll_run, finalize_payroll_run, lock_period
from hr.preferences import get_hr_setting
from hr.records import create_component_entry, create_piecework_record
from tenancy.models import Membership, Plan, Subscription, Tenant

User = get_user_model()

XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


# ---------- helper ----------

def make_worker(tenant, schedule, name, code, *, pay_type="daily",
                daily_rate=Decimal("50000"), **kwargs):
    kwargs.setdefault("start_date", date(2026, 11, 1))
    return Worker.objects.create(
        tenant=tenant, full_name=name, employee_code=code,
        phone="081234567890", pay_type=pay_type, daily_rate=daily_rate,
        pay_schedule=schedule, **kwargs,
    )


def _workbook(response):
    return load_workbook(BytesIO(response.content))


# ---------- fixtures ----------

@pytest.fixture
def plan():
    return Plan.objects.create(
        code="basic", name="Basic", monthly_price=100000,
        yearly_price=1000000, max_users=5,
    )


@pytest.fixture
def owner(plan):
    u = User.objects.create_user(
        email="pemilik@hifa", password="rahasia-kuat-123"
    )
    t = Tenant.objects.create(
        name="Perusahaan A", slug="perusahaan-a",
        status=Tenant.Status.ACTIVE, email=u.email,
    )
    Membership.objects.create(user=u, tenant=t, role=Membership.Role.OWNER)
    Subscription.objects.create(
        tenant=t, plan=plan, status=Subscription.Status.ACTIVE
    )
    return u, t


@pytest.fixture
def weekly_sched(owner):
    u, t = owner
    return PaySchedule.objects.create(
        tenant=t, name="Mingguan", frequency="weekly",
        anchor_date=date(2026, 12, 1),
    )


@pytest.fixture
def rf():
    return RequestFactory()


@pytest.fixture
def export_setup(owner, weekly_sched):
    """Periode terkunci + draft run: pekerja harian (koreksi + lembur + kasbon)
    dan pekerja borongan dengan catatan borongan."""
    from hr.periods import ensure_period

    u, t = owner
    w_daily = make_worker(t, weekly_sched, "Worker Harian", "H-001")
    create_correction(
        t, worker=w_daily, date=date(2026, 12, 2), is_present=True,
        check_in=time(8, 0), check_out=time(17, 0),
        reason="hadir", user=u,
    )
    w_piece = make_worker(
        t, weekly_sched, "Worker Borongan", "B-001",
        pay_type="piece_rate", daily_rate=Decimal("0"),
    )
    create_piecework_record(
        t, worker=w_piece, work_date=date(2026, 12, 3),
        description="Petik pagi", quantity=Decimal("10.5"),
        unit_label="kg", unit_rate=Decimal("5000"), user=u,
    )
    adv = create_advance(
        t, worker=w_daily, principal_amount=Decimal("40000"),
        installment_amount=Decimal("40000"),
        start_date=date(2026, 11, 1), reason="Kasbon Need", user=u,
    )
    period = ensure_period(t, weekly_sched, date(2026, 12, 3))
    setting = get_hr_setting(t)
    setting.enable_overtime = True
    setting.save()
    create_component_entry(
        t, worker=w_daily, period=period, component="overtime",
        entry_date=date(2026, 12, 2), quantity=Decimal("5"),
        rate=Decimal("20000"), description="Lembur Sabtu", user=u,
    )
    period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
    run = create_payroll_run(t, period, user=u)
    return SimpleNamespace(
        tenant=t, user=u, schedule=weekly_sched, period=period, run=run,
        w_daily=w_daily, w_piece=w_piece, adv=adv,
    )


# ---------- slip_context ----------

@pytest.mark.django_db
class TestSlipContext:
    def test_slip_context_keys(self, export_setup):
        from hr.exports import slip_context

        item = export_setup.run.items.get(worker=export_setup.w_daily)
        generated_at = timezone.localtime()
        ctx = slip_context(item, export_setup.tenant, generated_at)
        assert ctx["tenant"] == export_setup.tenant
        assert ctx["item"] == item
        assert ctx["run"] == export_setup.run
        assert ctx["period"] == export_setup.period
        assert ctx["schedule"] == export_setup.schedule
        assert ctx["generated_at"] == generated_at
        assert ctx["period_range"] == "01 Des 2026 – 07 Des 2026"


# ---------- slip PDF ----------

@pytest.mark.django_db
class TestSlipPdf:
    def test_slip_pdf_response_headers(self, rf, export_setup):
        from hr.exports import slip_pdf_response

        item = export_setup.run.items.get(worker=export_setup.w_daily)
        response = slip_pdf_response(rf.get("/"), item)
        assert response["Content-Type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")
        assert response["Content-Disposition"] == (
            f'inline; filename="slip-2026-12-01-2026-12-07-{item.pk}.pdf"'
        )

    def test_slip_html_contains_required_text(self, export_setup):
        from hr.exports import slip_context

        item = export_setup.run.items.get(worker=export_setup.w_daily)
        html = render_to_string(
            "hr/slip_pdf.html",
            slip_context(item, export_setup.tenant, timezone.localtime()),
        )
        # identitas tenant, jadwal, rentang periode
        assert export_setup.tenant.name in html
        assert "Mingguan" in html
        assert "01 Des 2026 – 07 Des 2026" in html
        # identitas pekerja
        assert "Worker Harian" in html
        assert "H-001" in html
        assert "Harian" in html
        # ringkasan kehadiran & komponen nonzero
        assert "1 hari" in html
        assert "Uang Lembur" in html
        assert "100.000" in html
        assert "Potongan Kasbon" in html
        assert "40.000" in html
        assert "Upah Bruto" in html
        assert "150.000" in html
        assert "Upah Bersih" in html
        assert "110.000" in html
        # catatan wajib
        assert (
            "Dokumen ini bukan bukti pembayaran atau perhitungan "
            "statutori resmi." in html
        )

    def test_slip_piece_worker_html(self, export_setup):
        from hr.exports import slip_context

        item = export_setup.run.items.get(worker=export_setup.w_piece)
        html = render_to_string(
            "hr/slip_pdf.html",
            slip_context(item, export_setup.tenant, timezone.localtime()),
        )
        assert "Borongan" in html
        assert "52.500" in html

    def test_slip_zero_components_render(self, owner, weekly_sched, rf):
        from hr.exports import slip_context, slip_pdf_response

        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        item = run.items.get()
        html = render_to_string(
            "hr/slip_pdf.html",
            slip_context(item, t, timezone.localtime()),
        )
        assert "Upah Bruto" in html
        assert "Uang Lembur" not in html
        assert "Bonus" not in html
        response = slip_pdf_response(rf.get("/"), item)
        assert response.content.startswith(b"%PDF")


# ---------- build_payroll_export ----------

@pytest.mark.django_db
class TestBuildPayrollExport:
    def test_export_draft_structure(self, export_setup):
        from hr.exports import build_payroll_export

        data = build_payroll_export(export_setup.tenant, export_setup.run)
        assert [i.worker_name for i in data["items"]] == [
            "Worker Borongan",
            "Worker Harian",
        ]
        # 2 pekerja x 7 hari
        assert len(data["attendance_rows"]) == 14
        assert len(data["piecework_records"]) == 1
        assert data["schedule"] == export_setup.schedule
        assert data["period"] == export_setup.period
        adv_row = next(
            a for a in data["advances"] if a["advance"].pk == export_setup.adv.pk
        )
        # draft: potongan periode dari alokasi yang sama dengan snapshot item
        assert adv_row["period_deduction"] == Decimal("40000.00")
        assert data["totals"]["gross_wage"] == Decimal("202500.00")
        assert data["totals"]["advance_deduction"] == Decimal("40000.00")
        assert data["totals"]["total_deductions"] == Decimal("40000.00")
        assert data["totals"]["net_wage"] == Decimal("162500.00")

    def test_export_final_uses_repayments(self, export_setup):
        from hr.exports import build_payroll_export

        finalize_payroll_run(export_setup.run, user=export_setup.user)
        data = build_payroll_export(export_setup.tenant, export_setup.run)
        adv_row = next(
            a for a in data["advances"] if a["advance"].pk == export_setup.adv.pk
        )
        assert adv_row["period_deduction"] == Decimal("40000.00")
        export_setup.adv.refresh_from_db()
        assert export_setup.adv.remaining_balance == Decimal("0.00")
        assert export_setup.adv.status == "paid"


# ---------- Excel ----------

@pytest.mark.django_db
class TestPayrollExcel:
    def test_excel_response_headers(self, export_setup):
        from hr.exports import payroll_excel_response

        response = payroll_excel_response(export_setup.run)
        assert response["Content-Type"] == XLSX_CONTENT_TYPE
        assert response["Content-Disposition"] == (
            "attachment; "
            f"filename=\"payroll-{export_setup.schedule.pk}"
            "-2026-12-01-2026-12-07.xlsx\""
        )
        workbook = _workbook(response)
        assert workbook.sheetnames == [
            "Rekap Payroll",
            "Kehadiran",
            "Borongan",
            "Kasbon",
        ]

    def test_rekap_sheet(self, export_setup):
        from hr.exports import payroll_excel_response

        ws = _workbook(payroll_excel_response(export_setup.run))[
            "Rekap Payroll"
        ]
        # judul + tenant + jadwal + rentang
        assert ws.cell(1, 1).value == "Rekap Payroll"
        assert export_setup.tenant.name in str(ws.cell(2, 1).value)
        assert "Mingguan" in str(ws.cell(2, 1).value)
        assert "01 Des 2026 – 07 Des 2026" in str(ws.cell(3, 1).value)

        headers = [
            "Pekerja", "Kode", "Jenis", "Hari Hadir", "Upah Dasar", "Lembur",
            "Bonus", "Uang Makan", "Tunjangan Jabatan", "Tunjangan Hadir",
            "Penyesuaian Lain", "Upah Bruto", "Potongan PPh 21",
            "Potongan BPJS", "Potongan Kasbon", "Total Potongan",
            "Upah Bersih",
        ]
        assert [ws.cell(5, c).value for c in range(1, 18)] == headers

        # baris borongan
        assert ws.cell(6, 1).value == "Worker Borongan"
        assert ws.cell(6, 3).value == "Borongan"
        assert ws.cell(6, 4).value == 0
        assert float(ws.cell(6, 5).value) == 52500
        assert ws.cell(6, 5).number_format == "#,##0.00"

        # baris harian
        assert ws.cell(7, 1).value == "Worker Harian"
        assert ws.cell(7, 3).value == "Harian"
        assert ws.cell(7, 4).value == 1
        assert float(ws.cell(7, 5).value) == 50000
        assert float(ws.cell(7, 6).value) == 100000
        assert float(ws.cell(7, 12).value) == 150000
        assert float(ws.cell(7, 15).value) == 40000
        assert float(ws.cell(7, 17).value) == 110000

        # baris total
        assert ws.cell(8, 1).value == "Total"
        assert ws.cell(8, 4).value == 1
        assert float(ws.cell(8, 12).value) == 202500
        assert float(ws.cell(8, 16).value) == 40000
        assert float(ws.cell(8, 17).value) == 162500
        assert ws.cell(8, 1).font.bold is True

        assert ws.freeze_panes == "A6"
        assert ws.auto_filter.ref == "A5:Q8"
        assert ws.sheet_view.showGridLines is False

    def test_kehadiran_sheet(self, export_setup):
        from hr.exports import payroll_excel_response

        ws = _workbook(payroll_excel_response(export_setup.run))["Kehadiran"]
        assert [ws.cell(1, c).value for c in range(1, 8)] == [
            "Pekerja", "Kode", "Tanggal", "Hadir", "Jam Masuk", "Jam Keluar",
            "Sumber",
        ]
        # 2 pekerja x 7 hari
        assert ws.max_row == 15

        # baris 2: 01 Des, Worker Borongan, tidak hadir
        assert ws.cell(2, 1).value == "Worker Borongan"
        date_cell = ws.cell(2, 3)
        assert date_cell.value == datetime(2026, 12, 1)
        assert date_cell.number_format == "DD-MM-YYYY"
        assert ws.cell(2, 4).value == "Tidak"
        assert ws.cell(2, 7).value == "Tidak ada"

        # baris 5: 02 Des, Worker Harian, hadir via koreksi
        assert ws.cell(5, 1).value == "Worker Harian"
        assert ws.cell(5, 3).value == datetime(2026, 12, 2)
        assert ws.cell(5, 4).value == "Ya"
        assert ws.cell(5, 5).value == time(8, 0)
        assert ws.cell(5, 5).number_format == "HH:MM"
        assert ws.cell(5, 6).value == time(17, 0)
        assert ws.cell(5, 7).value == "Koreksi"

        assert ws.freeze_panes == "A2"
        assert ws.sheet_view.showGridLines is False

    def test_borongan_sheet(self, export_setup):
        from hr.exports import payroll_excel_response

        ws = _workbook(payroll_excel_response(export_setup.run))["Borongan"]
        assert [ws.cell(1, c).value for c in range(1, 9)] == [
            "Tanggal", "Pekerja", "Kode", "Deskripsi", "Kuantitas", "Satuan",
            "Tarif", "Jumlah",
        ]
        assert ws.max_row == 2
        assert ws.cell(2, 1).value == datetime(2026, 12, 3)
        assert ws.cell(2, 1).number_format == "DD-MM-YYYY"
        assert ws.cell(2, 4).value == "Petik pagi"
        qty = ws.cell(2, 5)
        assert float(qty.value) == 10.5
        assert qty.number_format == "#,##0.0000"
        assert ws.cell(2, 6).value == "kg"
        assert float(ws.cell(2, 7).value) == 5000
        assert ws.cell(2, 7).number_format == "#,##0.00"
        assert float(ws.cell(2, 8).value) == 52500
        assert ws.cell(2, 8).number_format == "#,##0.00"
        assert ws.sheet_view.showGridLines is False

    def test_kasbon_sheet_draft(self, export_setup):
        from hr.exports import payroll_excel_response

        ws = _workbook(payroll_excel_response(export_setup.run))["Kasbon"]
        assert [ws.cell(1, c).value for c in range(1, 10)] == [
            "Pekerja", "Kode", "Tanggal Mulai", "Alasan", "Pokok",
            "Sisa Saldo", "Cicilan", "Potongan Periode Ini", "Status",
        ]
        assert ws.max_row == 2
        assert ws.cell(2, 3).value == datetime(2026, 11, 1)
        assert ws.cell(2, 3).number_format == "DD-MM-YYYY"
        assert ws.cell(2, 4).value == "Kasbon Need"
        assert float(ws.cell(2, 5).value) == 40000
        assert float(ws.cell(2, 6).value) == 40000
        assert float(ws.cell(2, 7).value) == 40000
        deduction = ws.cell(2, 8)
        assert float(deduction.value) == 40000
        assert deduction.number_format == "#,##0.00"
        assert ws.cell(2, 9).value == "Aktif"

    def test_kasbon_sheet_final(self, export_setup):
        from hr.exports import payroll_excel_response

        finalize_payroll_run(export_setup.run, user=export_setup.user)
        ws = _workbook(payroll_excel_response(export_setup.run))["Kasbon"]
        assert float(ws.cell(2, 6).value) == 0
        assert float(ws.cell(2, 8).value) == 40000
        assert ws.cell(2, 9).value == "Lunas"

    def test_sanitizes_dangerous_text(self, owner, weekly_sched):
        from hr.exports import payroll_excel_response

        u, t = owner
        w_evil = make_worker(t, weekly_sched, "=SUM(1,1)", "S-001")
        w_piece = make_worker(
            t, weekly_sched, "Pekerja Borongan", "B-002",
            pay_type="piece_rate", daily_rate=Decimal("0"),
        )
        create_piecework_record(
            t, worker=w_piece, work_date=date(2026, 12, 2),
            description="+cmd", quantity=Decimal("1"),
            unit_label="@satuan", unit_rate=Decimal("1000"), user=u,
        )
        create_advance(
            t, worker=w_evil, principal_amount=Decimal("10000"),
            installment_amount=Decimal("10000"),
            start_date=date(2026, 11, 1), reason="-1", user=u,
        )
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        workbook = _workbook(payroll_excel_response(run))

        rekap = workbook["Rekap Payroll"]
        assert rekap.cell(6, 1).value == "'=SUM(1,1)"

        kehadiran = workbook["Kehadiran"]
        evil_names = [
            kehadiran.cell(r, 1).value
            for r in range(2, kehadiran.max_row + 1)
        ]
        assert "'=SUM(1,1)" in evil_names
        assert "=SUM(1,1)" not in evil_names

        borongan = workbook["Borongan"]
        assert borongan.cell(2, 4).value == "'+cmd"
        assert borongan.cell(2, 6).value == "'@satuan"

        kasbon = workbook["Kasbon"]
        assert kasbon.cell(2, 4).value == "'-1"

    def test_excel_zero_components_no_error(self, owner, weekly_sched):
        from hr.exports import payroll_excel_response

        u, t = owner
        make_worker(t, weekly_sched, "Worker A", "A-001")
        period = lock_period(t, weekly_sched, date(2026, 12, 3), user=u)
        run = create_payroll_run(t, period, user=u)
        workbook = _workbook(payroll_excel_response(run))
        ws = workbook["Rekap Payroll"]
        assert float(ws.cell(6, 12).value) == 0
        assert workbook["Borongan"].max_row == 1
        assert workbook["Kasbon"].max_row == 1