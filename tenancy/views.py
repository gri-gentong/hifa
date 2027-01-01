"""View identitas, tenant, pengaturan, audit, dan administrasi platform Hifa."""

import json
from datetime import timedelta
from urllib.parse import urlencode

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordChangeDoneView,
    PasswordChangeView,
    PasswordResetConfirmView,
    PasswordResetView,
)
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework import status as http_status

from .auth_events import record_auth_event
from .forms import (
    AddonGrantForm,
    FeatureForm,
    MemberCreateForm,
    PlanForm,
    RegistrationForm,
    SubscriptionForm,
    TenantForm,
    TenantLoginForm,
    TenantPasswordChangeForm,
    TenantPasswordResetForm,
    TenantReviewForm,
    TenantSetPasswordForm,
)
from .models import (
    Feature,
    Membership,
    Plan,
    Subscription,
    Tenant,
    TenantAuditLog,
    TenantFeatureAddon,
)
from .security import hit_rate_limit, rate_limit_entries
from .services import (
    ADDON_STATUS_LABELS,
    OPEN_SUBSCRIPTION_STATUSES,
    addon_status,
    change_subscription,
    expire_due_subscriptions,
    feature_enabled,
    invalidate_tenant_nav_cache,
    models_q_addon_expiry,
)

VERIFICATION_SALT = "tenancy.email-verification"


class ThrottledPasswordResetView(PasswordResetView):
    """Kirim tautan reset dengan pembatas agar email tidak dibanjiri."""

    form_class = TenantPasswordResetForm
    template_name = "tenancy/auth/password_reset_form.html"
    email_template_name = "tenancy/auth/password_reset_email.txt"
    subject_template_name = "tenancy/auth/password_reset_subject.txt"
    success_url = reverse_lazy("password-reset-done")

    def post(self, request, *args, **kwargs):
        email = str(request.POST.get("email", "")).strip().lower()
        entries = rate_limit_entries(
            request,
            scope="password-reset",
            identifier=email,
            limit=settings.PASSWORD_RESET_RATE_MAX_ATTEMPTS,
            window=settings.PASSWORD_RESET_RATE_WINDOW_SECONDS,
        )
        if not hit_rate_limit(entries):
            return render(
                request,
                self.template_name,
                {"form": self.form_class(), "password_reset_throttled": True},
                status=http_status.HTTP_429_TOO_MANY_REQUESTS,
            )
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        record_auth_event(
            "password-reset-requested",
            request=self.request,
            email=form.cleaned_data.get("email", ""),
            detail="Permintaan reset kata sandi diterima.",
        )
        return response


class AuditedPasswordResetConfirmView(PasswordResetConfirmView):
    """Catat penyelesaian reset setelah kata sandi benar-benar tersimpan."""

    form_class = TenantSetPasswordForm
    template_name = "tenancy/auth/password_reset_confirm.html"
    success_url = reverse_lazy("password-reset-complete")

    def form_valid(self, form):
        user = getattr(form, "user", None)
        response = super().form_valid(form)
        record_auth_event(
            "password-reset-completed",
            request=self.request,
            user=user,
            email=getattr(user, "email", ""),
            detail="Kata sandi berhasil direset.",
        )
        return response


class HifaLoginView(LoginView):
    template_name = "tenancy/auth/login.html"
    authentication_form = TenantLoginForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Masuk"
        return context


class HifaLogoutView(LogoutView):
    next_page = reverse_lazy("login")


class HifaPasswordChangeView(PasswordChangeView):
    template_name = "tenancy/auth/password_change_form.html"
    form_class = TenantPasswordChangeForm
    success_url = reverse_lazy("password-change-done")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Ubah Kata Sandi"
        context["open_modal"] = True
        return context


class HifaPasswordChangeDoneView(PasswordChangeDoneView):
    template_name = "tenancy/auth/password_change_done.html"


def paginate(queryset, request, *, page_size=12, parameter="page"):
    return Paginator(queryset, page_size).get_page(request.GET.get(parameter))


def _send_registration_verification(request, tenant, owner):
    token = signing.TimestampSigner(salt=VERIFICATION_SALT).sign_object(
        {"user_id": owner.pk, "tenant_id": tenant.pk, "email": owner.email}
    )
    verify_url = request.build_absolute_uri(f"/register/verify/?{urlencode({'token': token})}")
    jam = settings.REGISTRATION_EMAIL_VERIFICATION_MAX_AGE // 3600
    send_mail(
        subject="Verifikasi email akun Hifa",
        message=(
            f"Halo {owner.email},\n\n"
            f"Buka tautan ini untuk memverifikasi email akun Hifa Anda. Tautan berlaku {jam} jam:\n\n"
            f"{verify_url}\n\n"
            "Jika Anda tidak mendaftar, abaikan pesan ini."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[owner.email],
        fail_silently=False,
    )


def register_tenant(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    if request.method == "POST":
        entries = rate_limit_entries(
            request,
            scope="registration",
            identifier="register",
            limit=settings.REGISTRATION_RATE_MAX_ATTEMPTS,
            window=settings.REGISTRATION_RATE_WINDOW_SECONDS,
        )
        if not hit_rate_limit(entries):
            record_auth_event(
                "registration-locked",
                request=request,
                detail="Batas percobaan registrasi tercapai.",
            )
            return render(
                request,
                "tenancy/auth/register.html",
                {
                    "form": RegistrationForm(request.POST),
                    "page_title": "Daftar Tenant",
                    "registration_throttled": True,
                },
                status=429,
            )
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        slug = form.cleaned_data["tenant_slug"]
        try:
            owner, tenant = form.save()
        except IntegrityError:
            User = get_user_model()
            if User.objects.filter(email__iexact=email).exists():
                form.add_error(
                    "email",
                    "Email ini baru saja terdaftar. Silakan masuk atau gunakan email lain.",
                )
            if Tenant.objects.filter(slug=slug).exists():
                form.add_error(
                    "tenant_slug", "Alamat tenant ini baru saja dipakai. Pilih alamat lain."
                )
            if not form.errors:
                form.add_error(
                    None,
                    "Registrasi tidak dapat diselesaikan karena data berubah bersamaan. Coba lagi.",
                )
            record_auth_event(
                "registration-failed",
                request=request,
                email=email,
                detail="Bentrok data saat pendaftaran.",
            )
        else:
            if settings.REGISTRATION_EMAIL_VERIFICATION_REQUIRED:
                try:
                    _send_registration_verification(request, tenant, owner)
                    messages.success(
                        request,
                        "Registrasi diterima. Periksa email pemilik untuk verifikasi sebelum "
                        "proses persetujuan admin.",
                    )
                except Exception:
                    messages.error(
                        request,
                        "Registrasi tersimpan, tetapi email verifikasi gagal dikirim. "
                        "Gunakan tombol kirim ulang di halaman status.",
                    )
            else:
                messages.success(
                    request, "Registrasi diterima dan menunggu tinjauan Admin Platform."
                )
            record_auth_event(
                "tenant-registered",
                request=request,
                user=owner,
                email=email,
                tenant=tenant,
                detail="Tenant baru mendaftar dan menunggu tinjauan.",
            )
            login(request, owner, backend="django.contrib.auth.backends.ModelBackend")
            return redirect("registration-status")
    return render(
        request, "tenancy/auth/register.html", {"form": form, "page_title": "Daftar Tenant"}
    )


def verify_registration_email(request):
    token = request.GET.get("token", "")
    User = get_user_model()
    try:
        payload = signing.TimestampSigner(salt=VERIFICATION_SALT).unsign_object(
            token, max_age=settings.REGISTRATION_EMAIL_VERIFICATION_MAX_AGE
        )
        tenant = Tenant.objects.get(
            pk=payload["tenant_id"],
            status=Tenant.Status.PENDING,
            email_verified_at__isnull=True,
        )
        owner = User.objects.get(pk=payload["user_id"], email__iexact=payload["email"])
        if not Membership.objects.filter(
            user=owner, tenant=tenant, role=Membership.Role.OWNER, is_active=True
        ).exists():
            raise signing.BadSignature("Membership pemilik tidak aktif.")
        claimed = Tenant.objects.filter(pk=tenant.pk, email_verified_at__isnull=True).update(
            email_verified_at=timezone.now(), updated_at=timezone.now()
        )
        if not claimed:
            raise signing.BadSignature("Email sudah diverifikasi.")
        record_auth_event(
            "email-verified",
            request=request,
            user=owner,
            email=owner.email,
            tenant=tenant,
            detail="Email pemilik berhasil diverifikasi.",
        )
        messages.success(
            request, "Email berhasil diverifikasi. Registrasi menunggu tinjauan Admin Platform."
        )
        if request.user.is_authenticated and request.user.pk == owner.pk:
            return redirect("registration-status")
        return redirect(f"{settings.LOGIN_URL}?{urlencode({'next': '/registration/status/'})}")
    except (
        signing.BadSignature,
        signing.SignatureExpired,
        Tenant.DoesNotExist,
        User.DoesNotExist,
        KeyError,
        TypeError,
    ):
        return render(
            request,
            "tenancy/auth/verify_error.html",
            {"page_title": "Verifikasi Email"},
            status=400,
        )


@login_required
@require_POST
def resend_registration_verification(request):
    membership = (
        Membership.objects.filter(
            user=request.user, role=Membership.Role.OWNER, tenant__status=Tenant.Status.PENDING
        )
        .select_related("tenant")
        .order_by("-joined_at")
        .first()
    )
    if not membership:
        return redirect("registration-status")
    if membership.tenant.email_verified_at:
        messages.info(request, "Email pemilik sudah diverifikasi.")
    else:
        entries = rate_limit_entries(
            request,
            scope="verification-resend",
            identifier=request.user.pk,
            limit=settings.VERIFICATION_RESEND_MAX_ATTEMPTS,
            window=settings.VERIFICATION_RESEND_WINDOW_SECONDS,
        )
        if not hit_rate_limit(entries):
            record_auth_event(
                "verification-resend-locked",
                request=request,
                user=request.user,
                email=request.user.email,
                tenant=membership.tenant,
                detail="Batas kirim ulang verifikasi tercapai.",
            )
            messages.error(
                request,
                "Terlalu banyak permintaan verifikasi. Coba lagi beberapa menit lagi.",
            )
            return redirect("registration-status")
        try:
            _send_registration_verification(request, membership.tenant, request.user)
            record_auth_event(
                "verification-resend",
                request=request,
                user=request.user,
                email=request.user.email,
                tenant=membership.tenant,
                detail="Tautan verifikasi dikirim ulang.",
            )
            messages.success(
                request, "Tautan verifikasi dikirim ulang. Periksa email Anda."
            )
        except Exception:
            messages.error(request, "Email verifikasi belum dapat dikirim. Coba lagi nanti.")
    return redirect("registration-status")


@login_required
def registration_status(request):
    membership = (
        Membership.objects.filter(user=request.user, role=Membership.Role.OWNER)
        .select_related("tenant")
        .order_by("-joined_at")
        .first()
    )
    if not membership:
        return redirect("dashboard")
    return render(
        request,
        "tenancy/auth/registration_status.html",
        {
            "page_title": "Status Registrasi",
            "tenant": membership.tenant,
            "email_verification_required": settings.REGISTRATION_EMAIL_VERIFICATION_REQUIRED,
        },
    )


def landing(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(
        request,
        "home.html",
        {
            "brand": "Hifa",
            "plans": Plan.objects.filter(is_active=True)
            .prefetch_related("features")
            .order_by("sort_order", "monthly_price"),
            "features": Feature.objects.filter(is_active=True, parent__isnull=True)
            .prefetch_related("children")
            .order_by("sort_order", "name"),
        },
    )


@login_required
def dashboard(request):
    if not request.tenant:
        if request.user.is_staff:
            return redirect("tenant-admin")
        if Membership.objects.filter(
            user=request.user,
            role=Membership.Role.OWNER,
            tenant__status__in=[
                Tenant.Status.PENDING,
                Tenant.Status.SUSPENDED,
                Tenant.Status.REJECTED,
                Tenant.Status.ARCHIVED,
            ],
        ).exists():
            return redirect("registration-status")
        return render(request, "tenancy/auth/no_tenant.html", status=403)
    tenant = request.tenant
    if not feature_enabled(tenant, "dashboard"):
        return HttpResponseForbidden("Fitur Dashboard belum aktif untuk tenant ini.")
    membership = (
        Membership.objects.filter(user=request.user, tenant=tenant, is_active=True)
        .select_related("user")
        .first()
    )
    active_members = Membership.objects.filter(tenant=tenant, is_active=True).count()
    audit_total = TenantAuditLog.objects.filter(tenant_key=tenant.pk).count()
    inventory_available = feature_enabled(tenant, "stock-material")
    production_available = feature_enabled(tenant, "production-baglog")
    finance_available = feature_enabled(tenant, "finance")
    kumbung_cards_available = bool(
        production_available and feature_enabled(tenant, "reporting")
    )
    if kumbung_cards_available:
        from reporting.kumbung import build_kumbung_cards

        kumbung_cards = build_kumbung_cards(tenant)
    else:
        kumbung_cards = []
    audit_trail_available = bool(
        feature_enabled(tenant, "audit-trail")
        and (
            request.user.is_superuser
            or (
                membership is not None
                and membership.role
                in (
                    Membership.Role.OWNER,
                    Membership.Role.ADMIN,
                    Membership.Role.MANAGER,
                )
            )
        )
    )
    role_key = membership.role if membership is not None else (
        "platform" if request.user.is_staff or request.user.is_superuser else "viewer"
    )
    role_label = (
        membership.get_role_display()
        if membership is not None
        else ("Admin platform" if request.user.is_staff or request.user.is_superuser else "Pembaca")
    )
    can_approve = bool(
        request.user.is_superuser
        or (
            membership is not None
            and membership.role
            in (
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )
        )
    )
    can_manage = can_approve
    can_admin = bool(
        request.user.is_superuser
        or (
            membership is not None
            and membership.role
            in (Membership.Role.OWNER, Membership.Role.ADMIN)
        )
    )

    signals = []
    attention_items = []
    approval_items = []
    production_flow = []
    draft_journals = 0
    draft_purchases = 0

    if inventory_available:
        from inventory.models import MaterialPurchase
        from inventory.services import material_metrics

        low_stock = material_metrics(tenant)["low_stock"]
        signals.append(
            {
                "label": "Stok kritis",
                "value": low_stock,
                "unit": "material",
                "detail": (
                    "Pada atau di bawah stok minimum."
                    if low_stock
                    else "Semua stok aktif di atas minimum."
                ),
                "href": (
                    f"{reverse('material-list')}?stock=low"
                    if low_stock
                    else reverse("material-list")
                ),
                "action": "Lihat stok" if low_stock else "Buka persediaan",
                "tone": "attention" if low_stock else "ok",
                "icon": "alert" if low_stock else "check",
                "status_label": "Perlu tindakan" if low_stock else "Aman",
            }
        )
        if low_stock:
            attention_items.append(
                {
                    "label": "Stok bahan di bawah minimum",
                    "detail": f"{low_stock} material perlu segera dibeli atau diproduksi.",
                    "href": f"{reverse('material-list')}?stock=low",
                    "action": "Lihat stok kritis",
                    "icon": "alert",
                    "status_label": "Perlu tindakan",
                    "tone": "danger",
                }
            )
        draft_purchases = MaterialPurchase.objects.filter(
            tenant=tenant, status=MaterialPurchase.Status.DRAFT
        ).count()
        if draft_purchases:
            attention_items.append(
                {
                    "label": "Pembelian draft belum diterima",
                    "detail": f"{draft_purchases} dokumen pembelian menunggu penerimaan barang.",
                    "href": reverse("material-purchases"),
                    "action": "Buka pembelian",
                    "icon": "cart",
                    "status_label": "Menunggu",
                    "tone": "warning",
                }
            )

    if production_available:
        from production.models import MixingBatch
        from production.services import production_metrics

        metrics = production_metrics(tenant)
        logging_remaining = metrics["logging_remaining"]
        sterilization_remaining = metrics["sterilization_remaining"]
        ready_mixing = (
            MixingBatch.objects.filter(tenant=tenant)
            .annotate(logged_count=Sum("logging_records__baglog_count"))
            .filter(
                Q(logged_count__isnull=True)
                | Q(logged_count__lt=F("estimated_baglog_count"))
            )
            .count()
        )
        stage_enabled = {
            stage: feature_enabled(tenant, stage)
            for stage in ("mixing", "logging", "sterilization", "inoculation")
        }
        if stage_enabled["mixing"]:
            if ready_mixing:
                status = f"{ready_mixing} batch menunggu Logging"
            elif metrics["mixing_count"]:
                status = "Semua batch sudah masuk Logging"
            else:
                status = "Belum ada batch"
            production_flow.append(
                {
                    "key": "mixing",
                    "label": "Mixing",
                    "status": status,
                    "queue_value": ready_mixing,
                    "queue_label": "Siap Logging",
                    "attention": ready_mixing > 0,
                    "href": reverse("production-mixing"),
                    "action": "Buka Mixing",
                }
            )
            if ready_mixing:
                attention_items.append(
                    {
                        "label": "Batch Mixing siap masuk Logging",
                        "detail": f"{ready_mixing} batch sudah dicampur dan menunggu Logging.",
                        "href": reverse("production-logging")
                        if stage_enabled["logging"]
                        else reverse("production-mixing"),
                        "action": "Buka Logging" if stage_enabled["logging"] else "Buka Mixing",
                        "icon": "boxes",
                        "status_label": "Antrean",
                        "tone": "warning",
                    }
                )
        if stage_enabled["logging"]:
            if logging_remaining:
                status = f"{logging_remaining} baglog menunggu Sterilisasi"
            elif metrics["logging_count"]:
                status = "Semua lot Logging sudah dimuat"
            else:
                status = "Belum ada lot Logging"
            production_flow.append(
                {
                    "key": "logging",
                    "label": "Logging",
                    "status": status,
                    "queue_value": logging_remaining,
                    "queue_label": "Siap Sterilisasi",
                    "attention": logging_remaining > 0,
                    "href": reverse("production-logging"),
                    "action": "Buka Logging",
                }
            )
            if logging_remaining:
                attention_items.append(
                    {
                        "label": "Lot Logging siap disterilisasi",
                        "detail": f"{logging_remaining} baglog menunggu dimuat ke run sterilisasi.",
                        "href": reverse("production-sterilization")
                        if stage_enabled["sterilization"]
                        else reverse("production-logging"),
                        "action": "Buka Sterilisasi"
                        if stage_enabled["sterilization"]
                        else "Buka Logging",
                        "icon": "package",
                        "status_label": "Antrean",
                        "tone": "warning",
                    }
                )
        if stage_enabled["sterilization"]:
            if sterilization_remaining:
                status = f"{sterilization_remaining} baglog menunggu Inokulasi"
            elif metrics["sterilization_count"]:
                status = "Semua hasil Sterilisasi sudah dialokasikan"
            else:
                status = "Belum ada run Sterilisasi"
            production_flow.append(
                {
                    "key": "sterilization",
                    "label": "Sterilisasi",
                    "status": status,
                    "queue_value": sterilization_remaining,
                    "queue_label": "Siap Inokulasi",
                    "attention": sterilization_remaining > 0,
                    "href": reverse("production-sterilization"),
                    "action": "Buka Sterilisasi",
                }
            )
            if sterilization_remaining:
                attention_items.append(
                    {
                        "label": "Baglog baik siap diinokulasi",
                        "detail": f"{sterilization_remaining} baglog menunggu alokasi inokulasi.",
                        "href": reverse("production-inoculation")
                        if stage_enabled["inoculation"]
                        else reverse("production-sterilization"),
                        "action": "Buka Inokulasi"
                        if stage_enabled["inoculation"]
                        else "Buka Sterilisasi",
                        "icon": "clock",
                        "status_label": "Antrean",
                        "tone": "warning",
                    }
                )
        if stage_enabled["inoculation"]:
            good = metrics["good_baglog_total"]
            production_flow.append(
                {
                    "key": "inoculation",
                    "label": "Inokulasi",
                    "status": (
                        f"{good} baglog baik tercatat"
                        if metrics["inoculation_count"]
                        else "Belum ada run Inokulasi"
                    ),
                    "queue_value": good,
                    "queue_label": "Baglog baik",
                    "attention": False,
                    "href": reverse("production-inoculation"),
                    "action": "Buka Inokulasi",
                }
            )
        signals.append(
            {
                "label": "Siap sterilisasi",
                "value": logging_remaining,
                "unit": "baglog",
                "detail": "Lot Logging menunggu dimuat ke run sterilisasi.",
                "href": (
                    reverse("production-sterilization")
                    if stage_enabled["sterilization"]
                    else reverse("production-dashboard")
                ),
                "action": (
                    "Buka sterilisasi" if stage_enabled["sterilization"] else "Buka produksi"
                ),
                "tone": "attention" if logging_remaining else "neutral",
                "icon": "clock",
                "status_label": "Antrean" if logging_remaining else "Kosong",
            }
        )
        signals.append(
            {
                "label": "Siap inokulasi",
                "value": sterilization_remaining,
                "unit": "baglog",
                "detail": "Baglog baik dari sterilisasi siap dialokasikan.",
                "href": (
                    reverse("production-inoculation")
                    if stage_enabled["inoculation"]
                    else reverse("production-dashboard")
                ),
                "action": (
                    "Buka inokulasi" if stage_enabled["inoculation"] else "Buka produksi"
                ),
                "tone": "attention" if sterilization_remaining else "neutral",
                "icon": "mushroom",
                "status_label": "Antrean" if sterilization_remaining else "Kosong",
            }
        )

    if finance_available:
        from finance.models import JournalEntry, OpeningBalanceBatch

        draft_journals = JournalEntry.objects.filter(
            tenant=tenant, status=JournalEntry.Status.DRAFT
        ).count()
        signals.append(
            {
                "label": "Jurnal draft",
                "value": draft_journals,
                "unit": "jurnal",
                "detail": "Draft menunggu peninjauan dan posting.",
                "href": (
                    f"{reverse('finance-journals')}?status=draft"
                    if draft_journals
                    else reverse("finance-journals")
                ),
                "action": "Lihat jurnal" if draft_journals else "Buka jurnal",
                "tone": "attention" if draft_journals else "ok",
                "icon": "receipt" if draft_journals else "check",
                "status_label": "Perlu tindakan" if draft_journals else "Bersih",
            }
        )
        if draft_journals and can_approve:
            attention_items.append(
                {
                    "label": "Jurnal draft menunggu posting",
                    "detail": f"{draft_journals} jurnal draft perlu ditinjau sebelum diposting.",
                    "href": f"{reverse('finance-journals')}?status=draft",
                    "action": "Tinjau jurnal",
                    "icon": "receipt",
                    "status_label": "Draft",
                    "tone": "warning",
                }
            )
            approval_items.append(
                {
                    "label": "Posting jurnal draft",
                    "detail": f"{draft_journals} jurnal menunggu persetujuan posting.",
                    "href": f"{reverse('finance-journals')}?status=draft",
                    "action": "Tinjau jurnal",
                    "icon": "receipt",
                    "status_label": "Menunggu",
                }
            )
        if can_approve:
            pending_openings = OpeningBalanceBatch.objects.filter(
                tenant=tenant,
                status__in=(
                    OpeningBalanceBatch.Status.DRAFT,
                    OpeningBalanceBatch.Status.APPROVED,
                ),
            ).count()
            if pending_openings:
                approval_items.append(
                    {
                        "label": "Saldo awal menunggu tindakan",
                        "detail": f"{pending_openings} batch saldo awal belum diposting dan dikunci.",
                        "href": reverse("finance-opening"),
                        "action": "Buka saldo awal",
                        "icon": "coins",
                        "status_label": "Menunggu",
                    }
                )

    if feature_enabled(tenant, "iot"):
        from iot.alerts import open_alerts_queryset

        iot_alert_count = open_alerts_queryset(tenant).count()
        if iot_alert_count:
            attention_items.append(
                {
                    "label": "Alert Monitor IoT",
                    "detail": f"{iot_alert_count} alert Monitor IoT belum diakui.",
                    "href": reverse("iot-dashboard"),
                    "action": "Buka Monitor IoT",
                    "icon": "alert",
                    "status_label": "Perlu tindakan",
                    "tone": "danger",
                }
            )

    if len(signals) < 3:
        signals.append(
            {
                "label": "Anggota aktif",
                "value": active_members,
                "unit": "pengguna",
                "detail": "Akses aktif di workspace ini.",
                "href": reverse("member-list"),
                "action": "Kelola pengguna",
                "tone": "neutral",
                "icon": "users",
                "status_label": "Workspace",
            }
        )
    if len(signals) < 3 and audit_trail_available:
        signals.append(
            {
                "label": "Riwayat perubahan",
                "value": audit_total,
                "unit": "catatan",
                "detail": "Perubahan data tercatat di audit trail.",
                "href": reverse("audit-trail"),
                "action": "Lihat riwayat",
                "tone": "neutral",
                "icon": "receipt",
                "status_label": "Audit",
            }
        )

    quick_actions = []

    def add_quick(label, description, url_name, icon, enabled=True):
        if not enabled:
            return
        try:
            href = reverse(url_name)
        except Exception:
            return
        quick_actions.append(
            {
                "label": label,
                "description": description,
                "href": href,
                "icon": icon,
            }
        )

    add_quick(
        "Persediaan bahan",
        "Stok material, mutasi, pemasok, dan pembelian.",
        "material-list",
        "boxes",
        inventory_available,
    )
    add_quick(
        "Catat pembelian",
        "Buat draft pembelian baru atau terima barang.",
        "material-purchases",
        "cart",
        inventory_available and can_manage,
    )
    add_quick(
        "Produksi baglog",
        "Mixing, logging, sterilisasi, dan inokulasi.",
        "production-dashboard",
        "mushroom",
        production_available,
    )
    add_quick(
        "Mulai mixing",
        "Catat batch mixing baru.",
        "production-mixing-create",
        "plus",
        production_available and can_manage,
    )
    add_quick(
        "Keuangan",
        "Buku besar, jurnal, saldo awal, dan laporan.",
        "finance-dashboard",
        "coins",
        finance_available,
    )
    add_quick(
        "Jurnal baru",
        "Buat jurnal manual baru.",
        "finance-journal-create",
        "receipt",
        finance_available and can_manage,
    )
    add_quick(
        "Tambah pengguna",
        "Undang anggota baru ke workspace.",
        "member-create",
        "users",
        can_admin,
    )
    add_quick(
        "Pengguna tenant",
        "Kelola anggota dan hak akses workspace.",
        "member-list",
        "users",
        True,
    )
    add_quick(
        "Riwayat perubahan",
        "Telusuri catatan audit perubahan data.",
        "audit-trail",
        "receipt",
        audit_trail_available,
    )
    add_quick(
        "Ubah kata sandi",
        "Perbarui kredensial akun Anda.",
        "password-change",
        "settings",
        True,
    )

    return render(
        request,
        "tenancy/dashboard.html",
        {
            "page_title": "Hari ini",
            "membership": membership,
            "role_key": role_key,
            "role_label": role_label,
            "active_member_count": active_members,
            "audit_total": audit_total,
            "inventory_available": inventory_available,
            "production_available": production_available,
            "finance_available": finance_available,
            "kumbung_cards_available": kumbung_cards_available,
            "kumbung_cards": kumbung_cards,
            "audit_trail_available": audit_trail_available,
            "can_approve": can_approve,
            "signals": signals[:5],
            "attention_items": attention_items,
            "approval_items": approval_items,
            "production_flow": production_flow,
            "quick_actions": quick_actions,
        },
    )


@login_required
def global_search(request):
    """Cari record tenant-scoped sesuai feature flag untuk command palette."""
    from .context_processors import build_command_actions

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return JsonResponse({"results": [], "actions": []}, status=403)
    membership = (
        Membership.objects.filter(user=request.user, tenant=tenant, is_active=True)
        .first()
    )
    can_audit = bool(
        feature_enabled(tenant, "audit-trail")
        and (
            request.user.is_superuser
            or membership is None
            or membership.role
            in (
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
                Membership.Role.MANAGER,
            )
        )
    )
    actions = build_command_actions(
        tenant=tenant,
        user=request.user,
        membership=membership,
        can_audit=can_audit,
    )
    query = (request.GET.get("q") or "").strip()
    if len(query) < 2:
        return JsonResponse({"results": [], "actions": actions})

    results = []
    limit = 5

    def add_result(kind, label, meta, url, section):
        results.append(
            {
                "type": kind,
                "label": label,
                "meta": meta,
                "url": url,
                "section": section,
            }
        )

    if feature_enabled(tenant, "stock-material"):
        from inventory.models import Material, MaterialPurchase

        for material in (
            Material.objects.filter(tenant=tenant)
            .filter(Q(name__icontains=query) | Q(kind__icontains=query))
            .order_by("name", "id")[:limit]
        ):
            add_result(
                "material",
                material.name,
                f"Bahan · {material.get_kind_display()} · stok min {material.minimum_stock}",
                reverse("material-list") + "?" + urlencode({"q": material.name}),
                "Persediaan",
            )
        purchases = (
            MaterialPurchase.objects.filter(tenant=tenant)
            .select_related("supplier")
            .filter(
                Q(reference__icontains=query)
                | Q(note__icontains=query)
                | Q(supplier__name__icontains=query)
            )
            .order_by("-purchase_date", "-id")[:limit]
        )
        for purchase in purchases:
            label = purchase.reference or f"Pembelian #{purchase.pk}"
            add_result(
                "purchase",
                label,
                f"Pembelian · {purchase.get_status_display()} · {purchase.purchase_date:%d %b %Y}",
                reverse("material-purchase-detail", args=[purchase.pk]),
                "Pengadaan",
            )

    if feature_enabled(tenant, "production-baglog"):
        from production.models import (
            BaglogLogging,
            InoculationAllocation,
            InoculationRun,
            MixingBatch,
            SterilizationRun,
        )

        for batch in (
            MixingBatch.objects.filter(tenant=tenant)
            .filter(Q(batch_number__icontains=query) | Q(note__icontains=query))
            .order_by("-process_date", "-id")[:limit]
        ):
            add_result(
                "batch",
                batch.batch_number or f"Batch Mixing #{batch.pk}",
                f"Batch Mixing · {batch.process_date:%d %b %Y}",
                reverse("production-dashboard"),
                "Produksi",
            )
        for logging in (
            BaglogLogging.objects.filter(tenant=tenant)
            .filter(Q(log_number__icontains=query) | Q(note__icontains=query))
            .order_by("-process_date", "-id")[:limit]
        ):
            add_result(
                "logging",
                logging.log_number or f"Logging #{logging.pk}",
                f"Logging · {logging.baglog_count} baglog · {logging.process_date:%d %b %Y}",
                reverse("production-dashboard"),
                "Produksi",
            )
        for run in (
            SterilizationRun.objects.filter(tenant=tenant)
            .filter(Q(run_number__icontains=query) | Q(note__icontains=query))
            .order_by("-process_date", "-id")[:limit]
        ):
            add_result(
                "sterilization",
                run.run_number or f"Sterilisasi #{run.pk}",
                f"Sterilisasi · {run.good_count} baik · {run.process_date:%d %b %Y}",
                reverse("production-dashboard"),
                "Produksi",
            )
        for run in (
            InoculationRun.objects.filter(tenant=tenant)
            .filter(Q(run_number__icontains=query) | Q(note__icontains=query))
            .order_by("-process_date", "-id")[:limit]
        ):
            add_result(
                "inoculation",
                run.run_number or f"Inokulasi #{run.pk}",
                f"Inokulasi · {run.good_count} baik · {run.process_date:%d %b %Y}",
                reverse("production-dashboard"),
                "Produksi",
            )
        for allocation in (
            InoculationAllocation.objects.filter(run__tenant=tenant)
            .select_related("run", "variety")
            .filter(lot_number__icontains=query)
            .order_by("-id")[:limit]
        ):
            add_result(
                "lot",
                allocation.lot_number or f"Lot Inokulasi #{allocation.pk}",
                f"Lot · {allocation.variety.name} · {allocation.good_count} baglog baik",
                reverse("production-dashboard"),
                "Produksi",
            )

    if feature_enabled(tenant, "production-bibit"):
        from production.models import BibitBatch

        for batch in (
            BibitBatch.objects.filter(tenant=tenant)
            .filter(batch_number__icontains=query)
            .order_by("-id")[:limit]
        ):
            add_result(
                "bibit",
                batch.batch_number or f"Batch Bibit #{batch.pk}",
                "Batch bibit",
                reverse("production-bibit"),
                "Produksi",
            )

    if feature_enabled(tenant, "sales"):
        from sales.models import SalesInvoice, SalesOrder

        orders = (
            SalesOrder.objects.filter(tenant=tenant)
            .select_related("customer")
            .filter(
                Q(order_number__icontains=query)
                | Q(customer_name__icontains=query)
            )
            .order_by("-order_date", "-id")[:limit]
        )
        for order in orders:
            add_result(
                "order",
                order.order_number or f"Pesanan #{order.pk}",
                f"Pesanan · {order.customer_name} · {order.get_status_display()}",
                reverse("sales-order-detail", args=[order.pk]),
                "Penjualan",
            )
        invoices = (
            SalesInvoice.objects.filter(tenant=tenant)
            .select_related("customer", "order")
            .filter(
                Q(invoice_number__icontains=query)
                | Q(customer_name__icontains=query)
            )
            .order_by("-invoice_date", "-id")[:limit]
        )
        for invoice in invoices:
            add_result(
                "invoice",
                invoice.invoice_number or f"Tagihan #{invoice.pk}",
                f"Tagihan · {invoice.customer_name}",
                reverse("sales-invoice-detail", args=[invoice.pk]),
                "Penjualan",
            )

    if feature_enabled(tenant, "customer"):
        from sales.models import Customer

        customers = (
            Customer.objects.filter(tenant=tenant)
            .filter(
                Q(name__icontains=query)
                | Q(phone__icontains=query)
                | Q(email__icontains=query)
            )
            .order_by("name", "id")[:limit]
        )
        for customer in customers:
            contact = " · ".join(
                part for part in (customer.phone, customer.email) if part
            )
            add_result(
                "customer",
                customer.name,
                f"Pelanggan · {contact}" if contact else "Pelanggan",
                reverse("sales-customer-list")
                + "?"
                + urlencode({"q": customer.name}),
                "Penjualan",
            )

    if feature_enabled(tenant, "finance"):
        from finance.models import JournalEntry

        for journal in (
            JournalEntry.objects.filter(tenant=tenant)
            .filter(
                Q(number__icontains=query)
                | Q(description__icontains=query)
                | Q(party_name__icontains=query)
            )
            .order_by("-date", "-number")[:limit]
        ):
            add_result(
                "journal",
                journal.number,
                f"Jurnal · {journal.get_status_display()} · {journal.description}",
                reverse("finance-journal-detail", args=[journal.pk]),
                "Keuangan",
            )

    return JsonResponse({"results": results[:20], "actions": actions})


@login_required
@require_POST
def select_tenant(request):
    tenant_id = request.POST.get("tenant_id")
    membership = get_object_or_404(
        Membership,
        user=request.user,
        tenant_id=tenant_id,
        is_active=True,
        tenant__status=Tenant.Status.ACTIVE,
    )
    request.session["tenant_id"] = membership.tenant_id
    return redirect("dashboard")


# ===== Pengaturan tenant =====


def _tenant_membership(request):
    return Membership.objects.filter(
        user=request.user, tenant=request.tenant, is_active=True
    ).first()


def _tenant_access_required(request):
    if not getattr(request, "tenant", None):
        return render(request, "tenancy/auth/no_tenant.html", status=403)
    if request.user.is_superuser:
        return None
    membership = _tenant_membership(request)
    if membership is None:
        return HttpResponseForbidden()
    return None


def _role_required(request, *roles):
    denied = _tenant_access_required(request)
    if denied is not None:
        return denied
    if request.user.is_superuser:
        return None
    membership = _tenant_membership(request)
    if not membership or membership.role not in roles:
        return HttpResponseForbidden("Anda tidak memiliki hak untuk tindakan ini.")
    return None


@login_required
def member_list(request):
    denied = _tenant_access_required(request)
    if denied is not None:
        return denied
    members = (
        Membership.objects.filter(tenant=request.tenant)
        .select_related("user")
        .order_by("user__email")
    )
    page_obj = paginate(members, request, page_size=12)
    return render(
        request,
        "tenancy/settings/members.html",
        {
            "page_title": "Pengguna Tenant",
            "members": page_obj.object_list,
            "page_obj": page_obj,
            "metrics": {
                "total": members.count(),
                "active": members.filter(is_active=True).count(),
            },
            "role_choices": Membership.Role.choices,
            "can_manage": bool(
                request.user.is_superuser
                or (_tenant_membership(request) and _tenant_membership(request).role
                    in (Membership.Role.OWNER, Membership.Role.ADMIN))
            ),
        },
    )


@login_required
def member_create(request):
    denied = _role_required(request, Membership.Role.OWNER, Membership.Role.ADMIN)
    if denied is not None:
        return denied
    tenant = request.tenant
    subscription = tenant.current_subscription
    form = MemberCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        max_users = subscription.plan.max_users if subscription else 0
        active_count = tenant.memberships.filter(is_active=True).count()
        if max_users and active_count >= max_users:
            form.add_error(None, "Batas pengguna pada paket tenant telah tercapai.")
        else:
            with transaction.atomic():
                user = form.save()
                Membership.objects.create(
                    user=user,
                    tenant=tenant,
                    role=form.cleaned_data["role"],
                    invited_by=request.user,
                )
            messages.success(request, f"Akun {user.email} ditambahkan ke tenant.")
            return redirect("member-list")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Tambah Pengguna Tenant",
            "form": form,
            "submit_label": "Buat pengguna",
            "cancel_url": "member-list",
            "open_modal": True,
        },
    )


@login_required
@require_POST
def member_update(request, membership_id):
    denied = _role_required(request, Membership.Role.OWNER, Membership.Role.ADMIN)
    if denied is not None:
        return denied
    membership = get_object_or_404(Membership, pk=membership_id, tenant=request.tenant)
    role = request.POST.get("role")
    active = request.POST.get("is_active") == "1"
    if role not in Membership.Role.values:
        messages.error(request, "Hak akses tidak valid.")
    elif (
        membership.role == Membership.Role.OWNER
        and (role != Membership.Role.OWNER or not active)
        and not Membership.objects.filter(
            tenant=request.tenant, role=Membership.Role.OWNER, is_active=True
        )
        .exclude(pk=membership.pk)
        .exists()
    ):
        messages.error(request, "Tenant harus memiliki minimal satu pemilik aktif.")
    else:
        membership.role = role
        membership.is_active = active
        membership.save(update_fields=["role", "is_active"])
        messages.success(request, "Hak akses pengguna diperbarui.")
    return redirect("member-list")


@login_required
def theme_studio(request):
    return render(request, "tenancy/settings/theme.html", {"page_title": "Tema Tampilan"})


@login_required
def audit_trail(request):
    denied = _role_required(
        request, Membership.Role.OWNER, Membership.Role.ADMIN, Membership.Role.MANAGER
    )
    if denied is not None:
        return denied
    tenant = request.tenant
    if not feature_enabled(tenant, "audit-trail"):
        return HttpResponseForbidden("Modul Riwayat Perubahan tidak aktif.")
    logs = TenantAuditLog.objects.filter(tenant_key=tenant.pk)
    action_filter = request.GET.get("action", "")
    if action_filter in TenantAuditLog.Action.values:
        logs = logs.filter(action=action_filter)
    else:
        action_filter = ""
    search_query = request.GET.get("q", "").strip()
    if search_query:
        logs = logs.filter(
            Q(object_label__icontains=search_query)
            | Q(object_type__icontains=search_query)
            | Q(object_id__icontains=search_query)
            | Q(actor_label__icontains=search_query)
        )
    logs = logs.order_by("-created_at", "-id")
    page_obj = paginate(logs, request, page_size=25)
    entries = list(page_obj.object_list)
    for entry in entries:
        try:
            model = apps.get_model(entry.object_type)
            entry.object_type_display = (
                model._meta.verbose_name.title() if model else entry.object_type
            )
        except (LookupError, ValueError):
            entry.object_type_display = entry.object_type
        entry.before_pretty = (
            json.dumps(entry.before, ensure_ascii=False, indent=2) if entry.before else "—"
        )
        entry.after_pretty = (
            json.dumps(entry.after, ensure_ascii=False, indent=2) if entry.after else "—"
        )
    return render(
        request,
        "tenancy/audit/list.html",
        {
            "page_title": "Riwayat Perubahan",
            "audit_entries": entries,
            "page_obj": page_obj,
            "action_choices": TenantAuditLog.Action.choices,
            "action_filter": action_filter,
            "search_query": search_query,
            "total_count": TenantAuditLog.objects.filter(tenant_key=tenant.pk).count(),
        },
    )

# ===== Pengaturan Usaha =====


def _business_settings_required(request):
    return _role_required(request, Membership.Role.OWNER, Membership.Role.ADMIN)


def _business_variety_context(
    request,
    *,
    page_title,
    varieties=None,
    metrics=None,
    search="",
    status_filter="",
    page_obj=None,
):
    from production.models import Variety

    tenant = request.tenant
    if varieties is None:
        query = Variety.objects.filter(tenant=tenant)
        search = (request.GET.get("q") or "").strip()
        status_filter = request.GET.get("status", "")
        if search:
            query = query.filter(Q(name__icontains=search) | Q(code__icontains=search))
        if status_filter == "active":
            query = query.filter(is_active=True)
        elif status_filter == "inactive":
            query = query.filter(is_active=False)
        else:
            status_filter = ""
        page_obj = paginate(query, request, page_size=12)
        varieties = list(page_obj.object_list)
        if varieties:
            from django.contrib.contenttypes.models import ContentType

            from pricing.models import PriceSnapshot

            content_type = ContentType.objects.get_for_model(Variety)
            market_prices = {}
            for snapshot in (
                PriceSnapshot.objects.filter(
                    tenant=tenant,
                    content_type=content_type,
                    object_id__in=[variety.pk for variety in varieties],
                    price_role=PriceSnapshot.PriceRole.MARKET_PRICE,
                )
                .order_by("-effective_at", "-id")
                .values_list("object_id", "amount")
            ):
                market_prices.setdefault(snapshot[0], snapshot[1])
            for variety in varieties:
                variety.market_price = market_prices.get(variety.pk)
        all_varieties = Variety.objects.filter(tenant=tenant)
        metrics = {
            "total": all_varieties.count(),
            "active": all_varieties.filter(is_active=True).count(),
            "inactive": all_varieties.filter(is_active=False).count(),
        }
    return {
        "page_title": page_title,
        "varieties": varieties,
        "page_obj": page_obj,
        "search_query": search,
        "status_filter": status_filter,
        "metrics": metrics,
        "subscription": tenant.current_subscription,
        "can_manage": True,
    }


@login_required
def business_settings(request):
    denied = _business_settings_required(request)
    if denied is not None:
        return denied
    return render(
        request,
        "tenancy/settings/business.html",
        _business_variety_context(request, page_title="Pengaturan Usaha"),
    )


@login_required
def business_variety_create(request):
    denied = _business_settings_required(request)
    if denied is not None:
        return denied
    from production.forms import VarietyForm

    tenant = request.tenant
    form = VarietyForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        try:
            variety = form.save(commit=False)
            variety.tenant = tenant
            variety.save()
        except (ValueError, IntegrityError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, f"Jenis jamur {variety.name} ditambahkan.")
            return redirect("business-settings")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Tambah Jenis Jamur",
            "form": form,
            "submit_label": "Simpan jenis jamur",
            "cancel_url": "business-settings",
        },
    )


@login_required
def business_variety_edit(request, variety_id):
    denied = _business_settings_required(request)
    if denied is not None:
        return denied
    from production.forms import VarietyForm
    from production.models import Variety

    tenant = request.tenant
    variety = get_object_or_404(Variety, pk=variety_id, tenant=tenant)
    form = VarietyForm(request.POST or None, instance=variety, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        try:
            variety = form.save()
        except (ValueError, IntegrityError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, f"Jenis jamur {variety.name} diperbarui.")
            return redirect("business-settings")
    return render(
        request,
        "tenancy/form_page.html",
        {
            "page_title": "Ubah Jenis Jamur",
            "form": form,
            "submit_label": "Simpan perubahan",
            "cancel_url": "business-settings",
        },
    )


# ===== Administrasi platform =====


def _staff_required(view_func):
    return login_required(user_passes_test(lambda user: user.is_staff)(view_func))


def _active_addons(queryset):
    now = timezone.now()
    return queryset.filter(is_enabled=True, starts_at__lte=now).filter(
        models_q_addon_expiry(now)
    )


def _tenant_admin_context(
    request, *, edit_forms=None, review_forms=None, open_modal="", edit_tenant_id=None,
    review_tenant_id=None, subscription_forms=None, subscription_tenant_id=None,
):
    expire_due_subscriptions()
    edit_forms = edit_forms or {}
    review_forms = review_forms or {}
    subscription_forms = subscription_forms or {}
    queryset = Tenant.objects.annotate(member_count=Count("memberships", distinct=True))
    status_filter = request.GET.get("status", "")
    search = request.GET.get("q", "").strip()
    if status_filter:
        queryset = queryset.filter(status=status_filter)
    if search:
        queryset = queryset.filter(Q(name__icontains=search) | Q(slug__icontains=search))
    queryset = queryset.prefetch_related(
        "subscriptions__plan", "feature_addons", "memberships__user"
    ).order_by("name")
    page_obj = paginate(queryset, request, page_size=12)
    focus_tenant_id = subscription_tenant_id or review_tenant_id or edit_tenant_id
    if focus_tenant_id and not any(
        tenant.pk == focus_tenant_id for tenant in page_obj.object_list
    ):
        ordered_ids = list(queryset.values_list("pk", flat=True))
        if focus_tenant_id in ordered_ids:
            page_obj = Paginator(queryset, 12).get_page(
                ordered_ids.index(focus_tenant_id) // 12 + 1
            )
    tenants = list(page_obj.object_list)
    for tenant in tenants:
        latest = tenant.latest_subscription
        subscription = next(
            (item for item in tenant.subscriptions.all() if item.status in OPEN_SUBSCRIPTION_STATUSES),
            None,
        )
        tenant.active_subscription = subscription
        tenant.current_plan = subscription.plan if subscription else (latest.plan if latest else None)
        tenant.owner_membership = next(
            (m for m in tenant.memberships.all() if m.role == Membership.Role.OWNER), None
        )
        tenant.edit_form = edit_forms.get(tenant.pk) or TenantForm(
            instance=tenant, auto_id=f"id_tenant_{tenant.pk}_%s"
        )
        initial_status = (
            tenant.status if tenant.status != Tenant.Status.PENDING else Tenant.Status.ACTIVE
        )
        tenant.review_form = review_forms.get(tenant.pk) or TenantReviewForm(
            auto_id=f"id_review_{tenant.pk}_%s",
            initial={
                "status": initial_status,
                "plan": tenant.current_plan.pk if tenant.current_plan else None,
                "review_note": tenant.review_note,
            },
        )
        tenant.subscription_form = subscription_forms.get(tenant.pk) or SubscriptionForm(
            subscription=latest, auto_id=f"id_subscription_{tenant.pk}_%s"
        )
    now = timezone.now()
    return {
        "page_title": "Admin Tenant",
        "tenants": tenants,
        "page_obj": page_obj,
        "metrics": {
            "total": Tenant.objects.count(),
            "active": Tenant.objects.filter(status=Tenant.Status.ACTIVE).count(),
            "pending": Tenant.objects.filter(status=Tenant.Status.PENDING).count(),
            "addons": _active_addons(TenantFeatureAddon.objects.all()).count(),
            "expiring": Tenant.objects.filter(
                status=Tenant.Status.ACTIVE,
                subscriptions__status__in=OPEN_SUBSCRIPTION_STATUSES,
                subscriptions__expires_at__gt=now,
                subscriptions__expires_at__lte=now + timedelta(days=30),
            ).distinct().count(),
        },
        "status_choices": Tenant.Status.choices,
        "selected_status": status_filter,
        "search_query": search,
        "plans": Plan.objects.filter(is_active=True),
        "subscription_status_choices": Subscription.Status.choices,
        "open_modal": open_modal,
        "edit_tenant_id": edit_tenant_id,
        "review_tenant_id": review_tenant_id,
        "subscription_tenant_id": subscription_tenant_id,
    }


@_staff_required
def tenant_admin(request):
    return render(request, "tenancy/platform/tenants.html", _tenant_admin_context(request))


@_staff_required
@require_POST
def tenant_review(request, tenant_id):
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    form = TenantReviewForm(request.POST, auto_id=f"id_review_{tenant.pk}_%s")
    if not form.is_valid():
        messages.error(
            request, "Keputusan tidak valid. Periksa kembali status dan paket yang dipilih."
        )
        return render(
            request,
            "tenancy/platform/tenants.html",
            _tenant_admin_context(
                request,
                review_forms={tenant.pk: form},
                open_modal="review",
                review_tenant_id=tenant.pk,
            ),
        )
    decision = form.cleaned_data["status"]
    if (
        decision == Tenant.Status.ACTIVE
        and settings.REGISTRATION_EMAIL_VERIFICATION_REQUIRED
        and not tenant.email_verified_at
    ):
        form.add_error("status", "Email pemilik belum diverifikasi. Tenant tidak dapat disetujui.")
        messages.error(request, "Email pemilik belum diverifikasi. Tenant tidak dapat disetujui.")
        return render(
            request,
            "tenancy/platform/tenants.html",
            _tenant_admin_context(
                request,
                review_forms={tenant.pk: form},
                open_modal="review",
                review_tenant_id=tenant.pk,
            ),
        )
    with transaction.atomic():
        tenant.status = decision
        tenant.review_note = form.cleaned_data["review_note"]
        tenant.reviewed_at = timezone.now()
        tenant.reviewed_by = request.user
        tenant.save(
            update_fields=["status", "review_note", "reviewed_at", "reviewed_by", "updated_at"]
        )
        if decision == Tenant.Status.ACTIVE:
            plan = form.cleaned_data["plan"]
            subscription = tenant.subscriptions.filter(
                status__in=OPEN_SUBSCRIPTION_STATUSES
            ).order_by("-started_at", "-id").first()
            if subscription is None:
                change_subscription(
                    tenant,
                    plan=plan,
                    status=Subscription.Status.TRIALING,
                    expires_at=None,
                    auto_renew=False,
                )
            elif subscription.plan_id != plan.pk:
                change_subscription(
                    tenant,
                    plan=plan,
                    status=subscription.status,
                    expires_at=subscription.expires_at,
                    auto_renew=subscription.auto_renew,
                )
    invalidate_tenant_nav_cache(tenant)
    messages.success(
        request, f"Keputusan tenant {tenant.name} diperbarui: {tenant.get_status_display()}."
    )
    return redirect("tenant-admin")


@_staff_required
@require_POST
def tenant_edit(request, tenant_id):
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    form = TenantForm(
        request.POST, instance=tenant, auto_id=f"id_tenant_{tenant.pk}_%s"
    )
    if form.is_valid():
        saved = form.save()
        messages.success(request, f"Perubahan tenant {saved.name} disimpan.")
        return redirect("tenant-admin")
    return render(
        request,
        "tenancy/platform/tenants.html",
        _tenant_admin_context(
            request,
            edit_forms={tenant.pk: form},
            open_modal="edit-tenant",
            edit_tenant_id=tenant.pk,
        ),
    )


@_staff_required
@require_POST
def subscription_update(request, tenant_id):
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    if tenant.status != Tenant.Status.ACTIVE:
        messages.error(request, "Langganan hanya dapat diperbarui untuk tenant aktif.")
        return redirect("tenant-admin")
    latest = tenant.latest_subscription
    form = SubscriptionForm(
        request.POST,
        subscription=latest,
        auto_id=f"id_subscription_{tenant.pk}_%s",
    )
    if form.is_valid():
        subscription = change_subscription(
            tenant,
            plan=form.cleaned_data["plan"],
            status=form.cleaned_data["status"],
            expires_at=form.cleaned_data["expires_at"],
            auto_renew=form.cleaned_data["auto_renew"],
        )
        messages.success(
            request,
            f"Langganan {tenant.name} diperbarui: {subscription.plan.name} "
            f"({subscription.get_status_display()}).",
        )
        return redirect("tenant-admin")

    messages.error(
        request,
        "Langganan tidak valid. Periksa kembali paket, status, dan tanggal kedaluwarsa.",
    )
    return render(
        request,
        "tenancy/platform/tenants.html",
        _tenant_admin_context(
            request,
            subscription_forms={tenant.pk: form},
            open_modal="subscription",
            subscription_tenant_id=tenant.pk,
        ),
    )


def _tenant_features_context(
    request, tenant, *, addon_forms=None, open_modal="", addon_feature_id=None
):
    addon_forms = addon_forms or {}
    subscription = tenant.current_subscription
    plan_feature_ids = (
        set(subscription.plan.features.values_list("id", flat=True)) if subscription else set()
    )
    grants = {grant.feature_id: grant for grant in TenantFeatureAddon.objects.filter(tenant=tenant)}
    feature_query = Feature.objects.filter(is_active=True, is_addon=True).select_related("parent")
    search = request.GET.get("q", "").strip()
    if search:
        feature_query = feature_query.filter(name__icontains=search)
    catalog = [
        {
            "feature": feature,
            "included": feature.id in plan_feature_ids,
            "grant": grants.get(feature.id),
        }
        for feature in feature_query
    ]
    page_obj = paginate(catalog, request, page_size=10)
    if addon_feature_id and not any(
        row["feature"].pk == addon_feature_id for row in page_obj.object_list
    ):
        feature_ids = [row["feature"].pk for row in catalog]
        if addon_feature_id in feature_ids:
            page_obj = Paginator(catalog, 10).get_page(
                feature_ids.index(addon_feature_id) // 10 + 1
            )
    now = timezone.now()
    for row in page_obj.object_list:
        status = addon_status(row["grant"], now)
        row["grant_status"] = status
        row["grant_status_label"] = ADDON_STATUS_LABELS[status]
        row["form"] = addon_forms.get(row["feature"].pk) or AddonGrantForm(
            grant=row["grant"], auto_id=f"id_addon_{row['feature'].pk}_%s"
        )
    return {
        "tenant_item": tenant,
        "page_title": "Add-on Tenant",
        "catalog": page_obj.object_list,
        "page_obj": page_obj,
        "search_query": search,
        "open_modal": open_modal,
        "addon_feature_id": addon_feature_id,
        "metrics": {
            "total": Feature.objects.filter(is_active=True, is_addon=True).count(),
            "active": sum(1 for grant in grants.values() if addon_status(grant, now) == "active"),
        },
    }


@_staff_required
def tenant_features(request, tenant_id):
    expire_due_subscriptions()
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    if request.method == "POST":
        feature = get_object_or_404(
            Feature, pk=request.POST.get("feature_id"), is_addon=True, is_active=True
        )
        grant = TenantFeatureAddon.objects.filter(tenant=tenant, feature=feature).first()
        form = AddonGrantForm(
            request.POST, grant=grant, auto_id=f"id_addon_{feature.pk}_%s"
        )
        if form.is_valid():
            grant, _ = TenantFeatureAddon.objects.update_or_create(
                tenant=tenant,
                feature=feature,
                defaults=form.cleaned_data,
            )
            invalidate_tenant_nav_cache(tenant)
            messages.success(request, f"Add-on {feature.name} diperbarui untuk {tenant.name}.")
            return redirect("tenant-features", tenant_id=tenant.id)
        messages.error(request, "Add-on tidak valid. Periksa kembali tanggal dan harga.")
        return render(
            request,
            "tenancy/platform/tenant_features.html",
            _tenant_features_context(
                request,
                tenant,
                addon_forms={feature.pk: form},
                open_modal="addon",
                addon_feature_id=feature.pk,
            ),
        )
    return render(
        request,
        "tenancy/platform/tenant_features.html",
        _tenant_features_context(request, tenant),
    )


@_staff_required
def tenant_detail(request, tenant_id):
    tenant = get_object_or_404(Tenant, pk=tenant_id)
    expire_due_subscriptions(tenant=tenant)
    tenant = (
        Tenant.objects.select_related("reviewed_by")
        .prefetch_related(
            "subscriptions__plan",
            "feature_addons__feature__parent",
            "memberships__user",
        )
        .get(pk=tenant.pk)
    )
    subscriptions = list(tenant.subscriptions.all())
    latest_subscription = tenant.latest_subscription
    now = timezone.now()
    addons = []
    for grant in tenant.feature_addons.all():
        status = addon_status(grant, now)
        addons.append(
            {
                "grant": grant,
                "feature": grant.feature,
                "status": status,
                "status_label": ADDON_STATUS_LABELS[status],
            }
        )
    audit_entries = list(
        TenantAuditLog.objects.filter(tenant_key=tenant.pk).order_by("-created_at", "-id")[:10]
    )
    for entry in audit_entries:
        try:
            model = apps.get_model(entry.object_type)
            entry.object_type_display = model._meta.verbose_name.title() if model else entry.object_type
        except (LookupError, ValueError):
            entry.object_type_display = entry.object_type
    owner_membership = next(
        (membership for membership in tenant.memberships.all() if membership.role == Membership.Role.OWNER),
        None,
    )
    active_addon_count = sum(1 for row in addons if row["status"] == "active")
    return render(
        request,
        "tenancy/platform/tenant_detail.html",
        {
            "page_title": "Detail Tenant",
            "tenant_item": tenant,
            "subscriptions": subscriptions,
            "latest_subscription": latest_subscription,
            "addons": addons,
            "owner_membership": owner_membership,
            "audit_entries": audit_entries,
            "active_addon_count": active_addon_count,
        },
    )


def _feature_list_context(
    request, *, add_form=None, edit_forms=None, open_modal="", edit_feature_id=None
):
    edit_forms = edit_forms or {}
    features_qs = (
        Feature.objects.select_related("parent")
        .prefetch_related("plans")
        .order_by("sort_order", "name")
    )
    search = request.GET.get("q", "").strip()
    if search:
        features_qs = features_qs.filter(name__icontains=search)
    page_obj = paginate(features_qs, request, page_size=15)
    features = list(page_obj.object_list)
    for feature in features:
        feature.edit_form = edit_forms.get(feature.pk) or FeatureForm(
            instance=feature, auto_id=f"id_feature_{feature.pk}_%s"
        )
    all_features = Feature.objects.all()
    return {
        "page_title": "Katalog Fitur",
        "features": features,
        "page_obj": page_obj,
        "search_query": search,
        "metrics": {
            "total": all_features.count(),
            "modules": all_features.filter(parent__isnull=True).count(),
            "subfeatures": all_features.filter(parent__isnull=False).count(),
            "addons": all_features.filter(is_addon=True).count(),
        },
        "add_form": add_form or FeatureForm(),
        "open_modal": open_modal,
        "edit_feature_id": edit_feature_id,
    }


@_staff_required
def feature_list(request):
    return render(request, "tenancy/platform/features.html", _feature_list_context(request))


@_staff_required
@require_POST
def feature_create(request):
    form = FeatureForm(request.POST)
    if form.is_valid():
        feature = form.save()
        messages.success(request, f"Fitur {feature.name} ditambahkan ke katalog.")
        return redirect("feature-list")
    return render(
        request,
        "tenancy/platform/features.html",
        _feature_list_context(request, add_form=form, open_modal="create"),
    )


@_staff_required
@require_POST
def feature_edit(request, feature_id):
    feature = get_object_or_404(Feature, pk=feature_id)
    form = FeatureForm(
        request.POST, instance=feature, auto_id=f"id_feature_{feature.pk}_%s"
    )
    if form.is_valid():
        saved = form.save()
        messages.success(request, f"Fitur {saved.name} diperbarui.")
        return redirect("feature-list")
    return render(
        request,
        "tenancy/platform/features.html",
        _feature_list_context(
            request, edit_forms={feature.pk: form}, open_modal="edit", edit_feature_id=feature.pk
        ),
    )


def _plan_list_context(
    request, *, add_form=None, edit_forms=None, open_modal="", edit_plan_id=None
):
    edit_forms = edit_forms or {}
    all_plans = Plan.objects.order_by("sort_order", "monthly_price")
    search = request.GET.get("q", "").strip()
    plans = all_plans
    if search:
        plans = plans.filter(name__icontains=search)
    page_obj = paginate(plans.prefetch_related("features"), request, page_size=10)
    plan_rows = list(page_obj.object_list)
    for plan in plan_rows:
        plan.edit_form = edit_forms.get(plan.pk) or PlanForm(
            instance=plan, auto_id=f"id_plan_{plan.pk}_%s"
        )
    return {
        "page_title": "Paket Langganan",
        "plans": plan_rows,
        "page_obj": page_obj,
        "search_query": search,
        "metrics": {
            "total": all_plans.count(),
            "active": all_plans.filter(is_active=True).count(),
            "features": Feature.objects.filter(is_active=True).count(),
        },
        "add_form": add_form or PlanForm(),
        "open_modal": open_modal,
        "edit_plan_id": edit_plan_id,
    }


@_staff_required
def plan_list(request):
    return render(request, "tenancy/platform/plans.html", _plan_list_context(request))


@_staff_required
@require_POST
def plan_create(request):
    form = PlanForm(request.POST)
    if form.is_valid():
        plan = form.save()
        messages.success(request, f"Paket {plan.name} berhasil dibuat.")
        return redirect("plan-list")
    return render(
        request,
        "tenancy/platform/plans.html",
        _plan_list_context(request, add_form=form, open_modal="create"),
    )


@_staff_required
@require_POST
def plan_edit(request, plan_id):
    plan = get_object_or_404(Plan, pk=plan_id)
    form = PlanForm(
        request.POST, instance=plan, auto_id=f"id_plan_{plan.pk}_%s"
    )
    if form.is_valid():
        saved = form.save()
        messages.success(request, f"Paket {saved.name} diperbarui.")
        for tenant in Tenant.objects.filter(
            subscriptions__plan=saved,
            subscriptions__status__in=[Subscription.Status.ACTIVE, Subscription.Status.TRIALING],
        ).distinct():
            invalidate_tenant_nav_cache(tenant)
        return redirect("plan-list")
    return render(
        request,
        "tenancy/platform/plans.html",
        _plan_list_context(
            request, edit_forms={plan.pk: form}, open_modal="edit", edit_plan_id=plan.pk
        ),
    )
