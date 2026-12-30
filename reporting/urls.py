from django.urls import path

from . import operational_views, views

urlpatterns = [
    path("hpp/", views.hpp_report, name="hpp-report"),
    path("hpp/pdf/", views.hpp_report_pdf, name="hpp-report-pdf"),
    path("hpp/excel/", views.hpp_report_excel, name="hpp-report-excel"),
    path("penjualan/", views.sales_report, name="sales-report"),
    path("penjualan/pdf/", views.sales_report_pdf, name="sales-report-pdf"),
    path("penjualan/excel/", views.sales_report_excel, name="sales-report-excel"),
    path(
        "operasional/",
        operational_views.operational_report,
        name="operational-report",
    ),
    path(
        "operasional/pdf/",
        operational_views.operational_report_pdf,
        name="operational-report-pdf",
    ),
    path(
        "operasional/excel/",
        operational_views.operational_report_excel,
        name="operational-report-excel",
    ),
]
