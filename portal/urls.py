from django.urls import path

from .views import invitations, manage, partner

urlpatterns = [
    path("", partner.home, name="portal-home"),
    path(
        "notifikasi/",
        partner.notification_list,
        name="portal-notification-list",
    ),
    path(
        "notifikasi/<int:pk>/baca/",
        partner.notification_read,
        name="portal-notification-read",
    ),
    path(
        "undangan/<uuid:token>/",
        invitations.invitation_detail,
        name="portal-invitation",
    ),
    path("kelola/", manage.manage_home, name="portal-manage-home"),
    path(
        "kelola/mitra/",
        manage.partner_list,
        name="portal-manage-partner-list",
    ),
    path(
        "kelola/mitra/undang/",
        manage.partner_invite,
        name="portal-manage-partner-invite",
    ),
    path(
        "kelola/mitra/undangan/<int:pk>/batalkan/",
        manage.partner_invite_cancel,
        name="portal-manage-partner-invite-cancel",
    ),
    path(
        "kelola/mitra/undangan/<int:pk>/kirim-ulang/",
        manage.partner_invite_resend,
        name="portal-manage-partner-invite-resend",
    ),
    path(
        "kelola/mitra/<int:pk>/cabut/",
        manage.partner_revoke,
        name="portal-manage-partner-revoke",
    ),
    path(
        "kelola/mitra/<int:pk>/aktifkan/",
        manage.partner_reactivate,
        name="portal-manage-partner-reactivate",
    ),
]
