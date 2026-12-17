from django.contrib.auth.views import (
    PasswordResetCompleteView,
    PasswordResetDoneView,
)
from django.urls import path

from . import views

urlpatterns = [
    path("login/", views.HifaLoginView.as_view(), name="login"),
    path("logout/", views.HifaLogoutView.as_view(), name="logout"),
    path("password-reset/", views.ThrottledPasswordResetView.as_view(), name="password-reset"),
    path(
        "password-reset/done/",
        PasswordResetDoneView.as_view(template_name="tenancy/auth/password_reset_done.html"),
        name="password-reset-done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        views.AuditedPasswordResetConfirmView.as_view(),
        name="password-reset-confirm",
    ),
    path(
        "reset/done/",
        PasswordResetCompleteView.as_view(
            template_name="tenancy/auth/password_reset_complete.html"
        ),
        name="password-reset-complete",
    ),
    path("password-change/", views.HifaPasswordChangeView.as_view(), name="password-change"),
    path(
        "password-change/done/",
        views.HifaPasswordChangeDoneView.as_view(),
        name="password-change-done",
    ),
]
