from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    AuthEvent,
    Feature,
    Membership,
    Plan,
    PlanFeature,
    Subscription,
    Tenant,
    TenantAuditLog,
    TenantFeatureAddon,
    User,
)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "is_staff", "is_active", "is_superuser")
    search_fields = ("email",)
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (
            "Hak akses",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("Tanggal penting", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2", "is_staff", "is_superuser"),
            },
        ),
    )


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0


class SubscriptionInline(admin.TabularInline):
    model = Subscription
    extra = 0


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "status", "email", "email_verified_at", "created_at")
    list_filter = ("status",)
    search_fields = ("name", "slug", "email")
    inlines = [MembershipInline, SubscriptionInline]


@admin.register(Feature)
class FeatureAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "parent", "is_core", "is_addon", "is_active", "sort_order")
    list_filter = ("is_core", "is_addon", "is_active")
    search_fields = ("name", "code")


class PlanFeatureInline(admin.TabularInline):
    model = PlanFeature
    extra = 0


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "monthly_price", "yearly_price", "max_users", "is_active")
    inlines = [PlanFeatureInline]


@admin.register(PlanFeature)
class PlanFeatureAdmin(admin.ModelAdmin):
    list_display = ("plan", "feature")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("tenant", "plan", "status", "started_at", "expires_at")
    list_filter = ("status",)


@admin.register(TenantFeatureAddon)
class TenantFeatureAddonAdmin(admin.ModelAdmin):
    list_display = ("tenant", "feature", "is_enabled", "starts_at", "ends_at")
    list_filter = ("is_enabled",)


@admin.register(TenantAuditLog)
class TenantAuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "tenant_name", "actor_label", "action", "object_type", "object_id")
    list_filter = ("action", "source")
    search_fields = ("tenant_name", "object_label", "actor_label")
    readonly_fields = [field.name for field in TenantAuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuthEvent)
class AuthEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event", "email", "ip_address", "tenant")
    list_filter = ("event",)
    search_fields = ("email",)
    readonly_fields = [field.name for field in AuthEvent._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
