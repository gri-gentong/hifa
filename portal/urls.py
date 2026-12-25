from django.urls import path

from .views import invitations

urlpatterns = [
    path(
        "undangan/<uuid:token>/",
        invitations.invitation_detail,
        name="portal-invitation",
    ),
]
