"""Route HTML modul HR."""

from django.urls import path

from . import attendance_views, payroll_views, views

urlpatterns = [
    path("", views.hr_dashboard, name="hr-dashboard"),
    path("jadwal-gaji/", views.hr_schedule_list, name="hr-schedule-list"),
    path(
        "jadwal-gaji/baru/",
        views.hr_schedule_create,
        name="hr-schedule-create",
    ),
    path(
        "jadwal-gaji/<int:pk>/ubah/",
        views.hr_schedule_update,
        name="hr-schedule-update",
    ),
    path("pekerja/", views.hr_worker_list, name="hr-worker-list"),
    path("pekerja/baru/", views.hr_worker_create, name="hr-worker-create"),
    path(
        "pekerja/<int:pk>/ubah/",
        views.hr_worker_update,
        name="hr-worker-update",
    ),
    path("perangkat/", views.hr_device_list, name="hr-device-list"),
    path(
        "perangkat/baru/",
        views.hr_device_create,
        name="hr-device-create",
    ),
    path(
        "perangkat/<int:pk>/",
        views.hr_device_detail,
        name="hr-device-detail",
    ),
    path(
        "perangkat/<int:pk>/rotasi-token/",
        views.hr_device_rotate_token,
        name="hr-device-rotate-token",
    ),
    path(
        "perangkat/<int:pk>/toggle/",
        views.hr_device_toggle,
        name="hr-device-toggle",
    ),
    path(
        "perangkat/<int:pk>/identitas/baru/",
        views.hr_device_identity_create,
        name="hr-device-identity-create",
    ),
    path(
        "perangkat/identitas/<int:pk>/toggle/",
        views.hr_device_identity_toggle,
        name="hr-device-identity-toggle",
    ),
    path(
        "komponen-gaji/",
        views.hr_component_settings,
        name="hr-component-settings",
    ),
    # kehadiran, periode, koreksi
    path("kehadiran/", attendance_views.hr_attendance, name="hr-attendance"),
    path(
        "kehadiran/periode/kunci/",
        attendance_views.hr_period_lock,
        name="hr-period-lock",
    ),
    path(
        "kehadiran/periode/buka-kunci/",
        attendance_views.hr_period_unlock,
        name="hr-period-unlock",
    ),
    path(
        "koreksi/baru/",
        attendance_views.hr_correction_create,
        name="hr-correction-create",
    ),
    path(
        "koreksi/<int:pk>/setujui/",
        attendance_views.hr_correction_approve,
        name="hr-correction-approve",
    ),
    path(
        "koreksi/<int:pk>/tolak/",
        attendance_views.hr_correction_reject,
        name="hr-correction-reject",
    ),
    # borongan
    path("borongan/", attendance_views.hr_piecework_list, name="hr-piecework-list"),
    path(
        "borongan/baru/",
        attendance_views.hr_piecework_create,
        name="hr-piecework-create",
    ),
    path(
        "borongan/<int:pk>/ubah/",
        attendance_views.hr_piecework_update,
        name="hr-piecework-update",
    ),
    # entri komponen gaji
    path(
        "payroll/komponen/",
        attendance_views.hr_component_entry_list,
        name="hr-component-entry-list",
    ),
    path(
        "payroll/komponen/baru/",
        attendance_views.hr_component_entry_create,
        name="hr-component-entry-create",
    ),
    path(
        "payroll/komponen/<int:pk>/ubah/",
        attendance_views.hr_component_entry_update,
        name="hr-component-entry-update",
    ),
    # kasbon
    path("kasbon/", attendance_views.hr_advance_list, name="hr-advance-list"),
    path(
        "kasbon/baru/",
        attendance_views.hr_advance_create,
        name="hr-advance-create",
    ),
    path(
        "kasbon/ajukan/",
        attendance_views.hr_advance_request,
        name="hr-advance-request",
    ),
    path(
        "kasbon/<int:pk>/",
        attendance_views.hr_advance_detail,
        name="hr-advance-detail",
    ),
    path(
        "kasbon/<int:pk>/setujui/",
        attendance_views.hr_advance_approve,
        name="hr-advance-approve",
    ),
    path(
        "kasbon/<int:pk>/tolak/",
        attendance_views.hr_advance_reject,
        name="hr-advance-reject",
    ),
    # payroll
    path("payroll/", payroll_views.hr_payroll_list, name="hr-payroll-list"),
    path(
        "payroll/baru/",
        payroll_views.hr_payroll_create,
        name="hr-payroll-create",
    ),
    path(
        "payroll/<int:pk>/",
        payroll_views.hr_payroll_detail,
        name="hr-payroll-detail",
    ),
    path(
        "payroll/<int:pk>/hitung-ulang/",
        payroll_views.hr_payroll_recalculate,
        name="hr-payroll-recalculate",
    ),
    path(
        "payroll/<int:pk>/hapus/",
        payroll_views.hr_payroll_delete,
        name="hr-payroll-delete",
    ),
    path(
        "payroll/<int:pk>/finalisasi/",
        payroll_views.hr_payroll_finalize,
        name="hr-payroll-finalize",
    ),
    path(
        "payroll/<int:pk>/penyesuaian/baru/",
        payroll_views.hr_payroll_adjustment_create,
        name="hr-payroll-adjustment-create",
    ),
    path(
        "payroll/<int:run_pk>/slip/<int:item_pk>/pdf/",
        payroll_views.hr_payroll_slip_pdf,
        name="hr-payroll-slip-pdf",
    ),
    path(
        "payroll/<int:pk>/excel/",
        payroll_views.hr_payroll_excel,
        name="hr-payroll-excel",
    ),
]