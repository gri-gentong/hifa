"""Form identitas, tenant, katalog fitur, dan paket langganan Hifa."""

from datetime import date, datetime, time
from decimal import Decimal

from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from .auth_events import record_auth_event
from .models import (
    Feature,
    Membership,
    Plan,
    PlanFeature,
    Subscription,
    Tenant,
)
from .security import (
    LoginThrottleMixin,
    clear_failures,
    has_pending_email_verification,
    is_throttled,
    record_failure,
    retry_after_seconds,
    throttle_entries,
)
from .services import OPEN_SUBSCRIPTION_STATUSES
from .validators import validate_email_address


def style_fields(form):
    for field in form.fields.values():
        input_type = getattr(field.widget, "input_type", "")
        if input_type == "checkbox":
            field.widget.attrs["class"] = "h-4 w-4 accent-brand-600"
        elif input_type != "hidden":
            field.widget.attrs.setdefault("class", "form-field")


def _email_field(label="Email", **kwargs):
    """Field email yang menghormati ALLOW_FAKE_EMAILS saat development."""
    return forms.CharField(
        label=label,
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "nama@contoh.id"}),
        validators=[validate_email_address],
        **kwargs,
    )


def _local_day_start(value: date) -> datetime:
    return timezone.make_aware(datetime.combine(value, time.min), timezone.get_current_timezone())


def _local_day_end(value: date) -> datetime:
    return timezone.make_aware(datetime.combine(value, time(23, 59, 59)), timezone.get_current_timezone())


class SubscriptionForm(forms.Form):
    plan = forms.ModelChoiceField(queryset=Plan.objects.none(), label="Paket")
    status = forms.ChoiceField(
        choices=Subscription.Status.choices, label="Status langganan"
    )
    expires_at = forms.DateField(
        required=False,
        label="Tanggal kedaluwarsa",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    auto_renew = forms.BooleanField(required=False, label="Perpanjangan otomatis")

    def __init__(self, *args, subscription=None, **kwargs):
        self.subscription = subscription
        self.open_subscription = None
        if subscription is not None:
            self.open_subscription = (
                Subscription.objects.filter(
                    tenant_id=subscription.tenant_id,
                    status__in=OPEN_SUBSCRIPTION_STATUSES,
                )
                .order_by("-started_at", "-id")
                .first()
            )
        effective = self.open_subscription or subscription
        initial = {
            "plan": effective.plan_id if effective else None,
            "status": effective.status if effective else Subscription.Status.ACTIVE,
            "expires_at": (
                timezone.localtime(effective.expires_at).date()
                if effective and effective.expires_at
                else None
            ),
            "auto_renew": effective.auto_renew if effective else False,
        }
        initial.update(kwargs.pop("initial", {}))
        kwargs["initial"] = initial
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = Plan.objects.filter(is_active=True)
        style_fields(self)

    def clean_expires_at(self):
        value = self.cleaned_data["expires_at"]
        return _local_day_end(value) if value else None

    def clean(self):
        cleaned = super().clean()
        expires_at = cleaned.get("expires_at")
        plan = cleaned.get("plan")
        status = cleaned.get("status")
        if expires_at is None or plan is None:
            return cleaned

        expires_date = timezone.localtime(expires_at).date()
        if self.open_subscription and self.open_subscription.plan_id == plan.pk:
            start_date = timezone.localtime(self.open_subscription.started_at).date()
        else:
            start_date = timezone.localdate()
        if expires_date < start_date:
            self.add_error(
                "expires_at",
                "Tanggal kedaluwarsa tidak boleh mendahului tanggal mulai langganan.",
            )
        if status in OPEN_SUBSCRIPTION_STATUSES and expires_date < timezone.localdate():
            self.add_error(
                "expires_at",
                "Langganan berstatus terbuka tidak boleh kedaluwarsa sebelum hari ini.",
            )
        return cleaned


class AddonGrantForm(forms.Form):
    is_enabled = forms.BooleanField(required=False, label="Aktif", initial=True)
    starts_at = forms.DateField(
        label="Tanggal mulai",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
        error_messages={"required": "Tanggal mulai wajib diisi."},
    )
    ends_at = forms.DateField(
        required=False,
        label="Tanggal berakhir",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )
    price = forms.DecimalField(
        label="Harga (Rp)", min_value=0, max_digits=15, decimal_places=2, initial=0
    )

    def __init__(self, *args, grant=None, **kwargs):
        self.grant = grant
        initial = {
            "is_enabled": grant.is_enabled if grant else True,
            "starts_at": (
                timezone.localtime(grant.starts_at).date()
                if grant
                else timezone.localdate()
            ),
            "ends_at": (
                timezone.localtime(grant.ends_at).date()
                if grant and grant.ends_at
                else None
            ),
            "price": grant.price if grant else Decimal("0"),
        }
        initial.update(kwargs.pop("initial", {}))
        kwargs["initial"] = initial
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_starts_at(self):
        return _local_day_start(self.cleaned_data["starts_at"])

    def clean_ends_at(self):
        value = self.cleaned_data["ends_at"]
        return _local_day_end(value) if value else None

    def clean(self):
        cleaned = super().clean()
        starts_at = cleaned.get("starts_at")
        ends_at = cleaned.get("ends_at")
        if starts_at and ends_at and ends_at < starts_at:
            self.add_error(
                "ends_at", "Tanggal berakhir tidak boleh mendahului tanggal mulai."
            )
        return cleaned


class RegistrationForm(forms.Form):
    field_spans = {
        "tenant_name": "half",
        "tenant_slug": "half",
        "email": "half",
        "phone": "half",
        "address": "full",
        "password1": "half",
        "password2": "half",
    }

    tenant_name = forms.CharField(max_length=120, label="Nama usaha / tenant")
    tenant_slug = forms.SlugField(
        max_length=50,
        required=False,
        label="Alamat tenant",
        help_text="Boleh dikosongkan; akan dibuat dari nama usaha.",
    )
    email = _email_field(label="Email pemilik", help_text="Login memakai alamat email ini.")
    phone = forms.CharField(max_length=30, required=False, label="Nomor telepon")
    address = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}), required=False, label="Alamat usaha"
    )
    password1 = forms.CharField(
        label="Kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Minimal 8 karakter dan tidak mudah ditebak.",
    )
    password2 = forms.CharField(
        label="Ulangi kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "Email ini sudah terdaftar. Silakan masuk atau gunakan email lain."
            )
        return email

    def clean_tenant_slug(self):
        slug = self.cleaned_data.get("tenant_slug") or slugify(self.cleaned_data.get("tenant_name", ""))
        if not slug:
            raise forms.ValidationError("Nama tenant tidak dapat digunakan sebagai alamat tenant.")
        if Tenant.objects.filter(slug=slug).exists():
            raise forms.ValidationError(
                "Alamat tenant sudah digunakan. Pilih nama atau alamat lain."
            )
        return slug

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Kedua kata sandi tidak sama.")
        if password1:
            candidate = get_user_model()(email=cleaned.get("email", ""))
            try:
                validate_password(password1, candidate)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned

    def save(self):
        User = get_user_model()
        with transaction.atomic():
            owner = User.objects.create_user(
                email=self.cleaned_data["email"],
                password=self.cleaned_data["password1"],
            )
            tenant = Tenant.objects.create(
                name=self.cleaned_data["tenant_name"].strip(),
                slug=self.cleaned_data["tenant_slug"],
                email=self.cleaned_data["email"],
                phone=self.cleaned_data.get("phone", "").strip(),
                address=self.cleaned_data.get("address", "").strip(),
                status=Tenant.Status.PENDING,
            )
            Membership.objects.create(
                user=owner, tenant=tenant, role=Membership.Role.OWNER
            )
        return owner, tenant


class TenantLoginForm(LoginThrottleMixin, forms.Form):
    """Login berbasis email dengan throttle dan pemeriksaan verifikasi."""

    throttle_scope = "login"
    identity_field = "email"

    email = forms.CharField(
        label="Email",
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}),
    )
    password = forms.CharField(
        label="Kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean(self):
        identity = str(self.data.get("email", "")).strip().lower()
        entries = throttle_entries(self.request, identity, scope=self.throttle_scope)
        if is_throttled(entries):
            record_auth_event(
                "login-locked",
                request=self.request,
                email=identity,
                detail="Throttle login aktif.",
            )
            minutes = max(1, retry_after_seconds(entries) // 60)
            raise forms.ValidationError(
                f"Terlalu banyak percobaan masuk. Coba lagi dalam {minutes} menit.",
                code="login-throttled",
            )
        cleaned = super(LoginThrottleMixin, self).clean()
        try:
            validate_email_address(identity)
        except ValidationError as error:
            record_failure(entries)
            raise forms.ValidationError(error.messages, code="invalid-login") from error
        password = cleaned.get("password") or ""
        user = authenticate(self.request, username=identity, password=password)
        if user is None or not user.is_active:
            record_failure(entries)
            record_auth_event(
                "login-failed",
                request=self.request,
                email=identity,
                detail="Kredensial ditolak.",
            )
            raise forms.ValidationError(
                "Email atau kata sandi salah. Periksa kembali lalu coba lagi.",
                code="invalid-login",
            )
        if has_pending_email_verification(user):
            record_auth_event(
                "login-failed",
                request=self.request,
                user=user,
                email=identity,
                detail="Email pemilik belum diverifikasi.",
            )
            raise forms.ValidationError(
                "Verifikasi email pemilik terlebih dahulu sebelum masuk ke workspace.",
                code="pending-verification",
            )
        clear_failures(entries)
        self.user_cache = user
        cleaned["email"] = identity
        return cleaned

    def get_user(self):
        return self.user_cache


class TenantPasswordChangeForm(PasswordChangeForm):
    field_spans = {
        "old_password": "full",
        "new_password1": "half",
        "new_password2": "half",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class TenantSetPasswordForm(SetPasswordForm):
    field_spans = {
        "new_password1": "half",
        "new_password2": "half",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)


class TenantPasswordResetForm(forms.Form):
    email = _email_field(label="Email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def get_users(self, email):
        User = get_user_model()
        active_users = User.objects.filter(email__iexact=email, is_active=True)
        return (user for user in active_users if user.has_usable_password())

    def save(
        self,
        domain_override=None,
        subject_template_name="registration/password_reset_subject.txt",
        email_template_name="registration/password_reset_email.html",
        use_https=False,
        token_generator=None,
        from_email=None,
        request=None,
        html_email_template_name=None,
        extra_email_context=None,
    ):
        """Kirim tautan reset ke email apa pun yang lolos validasi Hifa."""
        from django.conf import settings
        from django.contrib.auth.tokens import default_token_generator
        from django.template.loader import render_to_string
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        token_generator = token_generator or default_token_generator
        email = self.cleaned_data["email"]
        sent = 0
        for user in self.get_users(email):
            context = {
                "email": user.email,
                "domain": domain_override or (request.get_host() if request else "localhost"),
                "site_name": "Hifa",
                "uid": urlsafe_base64_encode(force_bytes(user.pk)),
                "user": user,
                "token": token_generator.make_token(user),
                "protocol": "https" if use_https else "http",
            }
            if extra_email_context:
                context.update(extra_email_context)
            subject = "".join(
                render_to_string(subject_template_name, context).strip().splitlines()
            )
            message = render_to_string(email_template_name, context)
            reset_message = _ResetEmailMessage(
                subject, message, from_email or settings.DEFAULT_FROM_EMAIL, [user.email]
            )
            reset_message.send()
            sent += 1
        return sent


class _ResetEmailMessage(EmailMessage):
    def _add_bodies(self, message):
        body = self.body or ""
        if body.isascii():
            message.set_content(
                body,
                subtype=self.content_subtype,
                charset="us-ascii",
                cte="7bit",
            )
            return
        super()._add_bodies(message)


class MemberCreateForm(forms.Form):
    field_spans = {
        "email": "half",
        "role": "half",
        "password1": "half",
        "password2": "half",
    }

    email = _email_field(label="Email")
    role = forms.ChoiceField(choices=Membership.Role.choices, label="Hak akses")
    password1 = forms.CharField(
        label="Kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Minimal 8 karakter dan tidak mudah ditebak.",
    )
    password2 = forms.CharField(
        label="Ulangi kata sandi",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Email ini sudah terdaftar sebagai pengguna.")
        return email

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Kedua kata sandi tidak sama.")
        if password1:
            candidate = get_user_model()(email=cleaned.get("email", ""))
            try:
                validate_password(password1, candidate)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned

    def save(self):
        User = get_user_model()
        return User.objects.create_user(
            email=self.cleaned_data["email"], password=self.cleaned_data["password1"]
        )


class TenantForm(forms.ModelForm):
    field_spans = {
        "name": "half",
        "slug": "half",
        "email": "half",
        "phone": "half",
        "address": "full",
    }

    class Meta:
        model = Tenant
        fields = ["name", "slug", "email", "phone", "address"]
        widgets = {"address": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Email model memakai EmailValidator bawaan; ganti agar konsisten dengan Hifa.
        self.fields["email"] = _email_field(label="Email usaha", required=False)
        self.fields["email"].initial = self.instance.email if self.instance.pk else ""
        style_fields(self)


class TenantReviewForm(forms.Form):
    field_spans = {
        "status": "half",
        "plan": "half",
        "review_note": "full",
    }

    status = forms.ChoiceField(
        choices=[
            (Tenant.Status.ACTIVE, "Setujui dan aktifkan"),
            (Tenant.Status.SUSPENDED, "Tangguhkan"),
            (Tenant.Status.REJECTED, "Tolak registrasi"),
            (Tenant.Status.ARCHIVED, "Arsipkan"),
        ],
        label="Keputusan",
    )
    plan = forms.ModelChoiceField(queryset=Plan.objects.none(), required=False, label="Paket langganan")
    review_note = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 2}), required=False, label="Catatan untuk pendaftar"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.fields["plan"].queryset = Plan.objects.filter(is_active=True)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("status") == Tenant.Status.ACTIVE and not cleaned.get("plan"):
            self.add_error("plan", "Pilih paket saat menyetujui tenant.")
        return cleaned


class FeatureForm(forms.ModelForm):
    field_spans = {
        "code": "half",
        "name": "half",
        "description": "full",
        "parent": "half",
        "is_core": "half",
        "is_addon": "half",
        "is_active": "half",
        "sort_order": "half",
    }

    sort_order = forms.IntegerField(label="Urutan", min_value=0, initial=0)

    class Meta:
        model = Feature
        fields = ["code", "name", "description", "parent", "is_core", "is_addon", "is_active", "sort_order"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        if self.instance.pk:
            self.fields["parent"].queryset = Feature.objects.exclude(pk=self.instance.pk)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_core") and cleaned.get("is_addon"):
            raise forms.ValidationError("Fitur inti tidak dapat sekaligus dijual sebagai add-on.")
        parent = cleaned.get("parent")
        ancestor = parent
        seen = set()
        while ancestor is not None and ancestor.pk not in seen:
            if self.instance.pk and ancestor.pk == self.instance.pk:
                self.add_error("parent", "Relasi induk tidak boleh membentuk siklus.")
                break
            seen.add(ancestor.pk)
            ancestor = ancestor.parent
        return cleaned


class PlanForm(forms.ModelForm):
    field_spans = {
        "code": "half",
        "name": "half",
        "description": "full",
        "monthly_price": "half",
        "yearly_price": "half",
        "max_users": "half",
        "is_active": "half",
        "sort_order": "half",
        "features": "full",
    }

    max_users = forms.IntegerField(
        label="Batas pengguna", min_value=0, initial=5, help_text="Isi 0 untuk tanpa batas."
    )
    sort_order = forms.IntegerField(label="Urutan", min_value=0, initial=0)
    monthly_price = forms.DecimalField(
        label="Harga bulanan (Rp)", min_value=0, max_digits=15, decimal_places=2, initial=0
    )
    yearly_price = forms.DecimalField(
        label="Harga tahunan (Rp)", min_value=0, max_digits=15, decimal_places=2, initial=0
    )
    features = forms.ModelMultipleChoiceField(
        queryset=Feature.objects.none(),
        required=False,
        label="Modul dan subfitur",
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = Plan
        fields = [
            "code", "name", "description", "monthly_price", "yearly_price",
            "max_users", "is_active", "sort_order",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        style_fields(self)
        self.fields["features"].queryset = Feature.objects.filter(is_active=True)
        if self.instance.pk:
            self.fields["features"].initial = self.instance.features.all()

    def grouped_features(self):
        widgets = {str(widget.data["value"]): widget for widget in self["features"]}
        features = list(
            self.fields["features"].queryset.select_related("parent").order_by("sort_order", "name")
        )
        by_id = {str(feature.pk): feature for feature in features}
        children = {}
        modules = []
        for feature in features:
            if feature.parent_id and str(feature.parent_id) in by_id:
                children.setdefault(str(feature.parent_id), []).append(feature)
            else:
                modules.append(feature)
        return [
            {
                "module": module,
                "features": [
                    {"feature": item, "widget": widgets[str(item.pk)]}
                    for item in [module, *children.get(str(module.pk), [])]
                ],
            }
            for module in modules
        ]

    def save(self, commit=True):
        plan = super().save(commit=commit)
        if commit:
            self.save_features(plan)
        return plan

    def save_features(self, plan):
        selected = self.cleaned_data["features"]
        plan.planfeature_set.exclude(feature__in=selected).delete()
        for feature in selected:
            PlanFeature.objects.get_or_create(plan=plan, feature=feature)
