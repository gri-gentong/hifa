from django.urls import path

from . import views

urlpatterns = [
    path("hpp/", views.hpp_report, name="hpp-report"),
    path("hpp/pdf/", views.hpp_report_pdf, name="hpp-report-pdf"),
    path("hpp/excel/", views.hpp_report_excel, name="hpp-report-excel"),
    path("penjualan/", views.sales_report, name="sales-report"),
]
