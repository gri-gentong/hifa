from django.urls import path

from . import views

urlpatterns = [
    path("register/", views.register_tenant, name="register-tenant"),
    path("register/verify/", views.verify_registration_email, name="verify-registration-email"),
    path(
        "register/resend-verification/",
        views.resend_registration_verification,
        name="resend-registration-verification",
    ),
    path("registration/status/", views.registration_status, name="registration-status"),
    path("workspace/", views.dashboard, name="dashboard"),
    path("search/", views.global_search, name="global-search"),
    path("tenant/select/", views.select_tenant, name="select-tenant"),
    path("settings/users/", views.member_list, name="member-list"),
    path("settings/users/new/", views.member_create, name="member-create"),
    path("settings/users/<int:membership_id>/", views.member_update, name="member-update"),
    path("settings/business/", views.business_settings, name="business-settings"),
    path(
        "settings/business/jenis-jamur/baru/",
        views.business_variety_create,
        name="business-variety-create",
    ),
    path(
        "settings/business/jenis-jamur/<int:variety_id>/ubah/",
        views.business_variety_edit,
        name="business-variety-edit",
    ),
    path("settings/theme/", views.theme_studio, name="theme-studio"),
    path("settings/audit/", views.audit_trail, name="audit-trail"),
    path("platform/tenants/", views.tenant_admin, name="tenant-admin"),
    path("platform/tenants/<int:tenant_id>/", views.tenant_detail, name="tenant-detail"),
    path("platform/tenants/<int:tenant_id>/review/", views.tenant_review, name="tenant-review"),
    path("platform/tenants/<int:tenant_id>/edit/", views.tenant_edit, name="tenant-edit"),
    path("platform/tenants/<int:tenant_id>/features/", views.tenant_features, name="tenant-features"),
    path(
        "platform/tenants/<int:tenant_id>/subscription/",
        views.subscription_update,
        name="subscription-update",
    ),
    path("platform/features/", views.feature_list, name="feature-list"),
    path("platform/features/new/", views.feature_create, name="feature-create"),
    path("platform/features/<int:feature_id>/edit/", views.feature_edit, name="feature-edit"),
    path("platform/plans/", views.plan_list, name="plan-list"),
    path("platform/plans/new/", views.plan_create, name="plan-create"),
    path("platform/plans/<int:plan_id>/edit/", views.plan_edit, name="plan-edit"),
]
