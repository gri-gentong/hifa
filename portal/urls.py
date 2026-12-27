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
    path("penawaran/", partner.offer_list, name="portal-offer-list"),
    path(
        "penawaran/<int:pk>/",
        partner.offer_detail,
        name="portal-offer-detail",
    ),
    path(
        "undangan/<uuid:token>/",
        invitations.invitation_detail,
        name="portal-invitation",
    ),
    path("kelola/", manage.manage_home, name="portal-manage-home"),
    path(
        "kelola/penawaran/",
        manage.offer_list,
        name="portal-manage-offer-list",
    ),
    path(
        "kelola/penawaran/buat/",
        manage.offer_create,
        name="portal-manage-offer-create",
    ),
    path(
        "kelola/penawaran/<int:pk>/ubah/",
        manage.offer_update,
        name="portal-manage-offer-update",
    ),
    path(
        "kelola/penawaran/<int:pk>/terbitkan/",
        manage.offer_publish,
        name="portal-manage-offer-publish",
    ),
    path(
        "kelola/penawaran/<int:pk>/tutup/",
        manage.offer_close,
        name="portal-manage-offer-close",
    ),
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
