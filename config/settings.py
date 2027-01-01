"""Konfigurasi Django Hifa berbasis environment (12-factor)."""
import os
from datetime import timedelta
from pathlib import Path

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from .env import env, env_bool, env_int, env_list, required_env

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(os.getenv("DJANGO_ENV_FILE", str(BASE_DIR / ".env")))

DEBUG_RAW = required_env("DJANGO_DEBUG")
if DEBUG_RAW not in {"0", "1"}:
    raise ImproperlyConfigured("DJANGO_DEBUG harus bernilai 0 atau 1.")
DEBUG = DEBUG_RAW == "1"

SECRET_KEY = required_env("DJANGO_SECRET_KEY")
if not DEBUG and (len(SECRET_KEY) < 50 or SECRET_KEY == "development-only-change-this"):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY produksi wajib minimal 50 karakter dan tidak memakai nilai contoh."
    )

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
if not DEBUG and not ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS wajib diatur saat DJANGO_DEBUG=0.")

# Hasher cepat hanya untuk suite tes. Flag yang nyasar di produksi ditolak.
if os.getenv("DJANGO_FAST_HASHER") == "1":
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_FAST_HASHER hanya boleh aktif saat DJANGO_DEBUG=1.")
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
else:
    PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.Argon2PasswordHasher",
        "django.contrib.auth.hashers.PBKDF2PasswordHasher",
        "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
        "django.contrib.auth.hashers.ScryptPasswordHasher",
    ]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.forms",
    "corsheaders",
    "django_htmx",
    "django_filters",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "tenancy",
    "inventory",
    "pricing",
    "production",
    "sales",
    "finance",
    "portal",
    "hr",
    "iot",
    "reporting",
    "api",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "tenancy.middleware.TenantContextMiddleware",
    "tenancy.middleware.AuditRequestMiddleware",
    "tenancy.security.SessionIdleTimeoutMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.context_processors.app_context",
                "tenancy.context_processors.shell_context",
            ],
        },
    },
]

# ===== Database =====
# PostgreSQL adalah target pengembangan dan produksi. SQLite hanya jalur
# cadangan eksplisit lewat DB_ENGINE=sqlite (mis. pengembangan tanpa Docker).
DB_ENGINE = env("DB_ENGINE", "postgresql").lower()
if DB_ENGINE in {"postgres", "postgresql"}:
    DB_PASSWORD = required_env("DB_PASSWORD") if not DEBUG else env("DB_PASSWORD", "")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("DB_NAME", "hifa"),
            "USER": env("DB_USER", "hifa"),
            "PASSWORD": DB_PASSWORD,
            "HOST": env("DB_HOST", "127.0.0.1"),
            "PORT": env("DB_PORT", "5432"),
            "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60),
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": {"connect_timeout": env_int("DB_CONNECT_TIMEOUT", 5)},
        }
    }
elif DB_ENGINE in {"sqlite", "sqlite3"}:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    raise ImproperlyConfigured(f"DB_ENGINE tidak dikenal: {DB_ENGINE!r}. Pakai postgresql atau sqlite.")

# ===== Cache =====
CACHE_URL = env("DJANGO_CACHE_URL", "")
if CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": CACHE_URL,
            "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
            "KEY_PREFIX": "hifa",
            "TIMEOUT": 300,
        }
    }
else:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_CACHE_URL wajib diatur saat DJANGO_DEBUG=0.")
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "hifa-locmem",
        }
    }

# ===== Autentikasi & internasionalisasi =====
AUTH_USER_MODEL = "tenancy.User"
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/workspace/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
LANGUAGE_CODE = "id"
TIME_ZONE = "Asia/Jakarta"
USE_I18N = True
USE_TZ = True

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ===== Statis & media =====
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STATIC_VERSION = f"{env('STATIC_VERSION', '0.1.31')}-command7" if DEBUG else ""
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Berkas unggahan pengguna tidak dilayani langsung oleh Django di produksi;
# nanti hanya lewat view terlindungi (bukti transfer portal).
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}

# ===== Keamanan sesi & transport =====
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", not DEBUG)
SECURE_HSTS_SECONDS = env_int("DJANGO_SECURE_HSTS_SECONDS", 0 if DEBUG else 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_CONTENT_TYPE_NOSNIFF = True
if env_bool("DJANGO_SECURE_PROXY_SSL_HEADER", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = env_int("DJANGO_SESSION_COOKIE_AGE", 28800)
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
CORS_ALLOWED_ORIGINS = env_list("DJANGO_CORS_ALLOWED_ORIGINS")

DJANGO_ADMIN_ENABLED = env_bool("DJANGO_ADMIN_ENABLED", DEBUG)

# ===== Email =====
# Django 6.1 memakai MAILERS (EMAIL_* sudah deprecated menuju Django 2028).
EMAIL_BACKEND_NAME = env(
    "DJANGO_EMAIL_BACKEND",
    (
        "django.core.mail.backends.console.EmailBackend"
        if DEBUG
        else "django.core.mail.backends.smtp.EmailBackend"
    ),
)
EMAIL_OPTIONS = {}
if EMAIL_BACKEND_NAME.endswith("smtp.EmailBackend"):
    EMAIL_HOST = env("DJANGO_EMAIL_HOST", "")
    if not DEBUG and not EMAIL_HOST:
        raise ImproperlyConfigured("DJANGO_EMAIL_HOST wajib diatur saat DEBUG=0 memakai SMTP.")
    EMAIL_OPTIONS = {
        "host": EMAIL_HOST or "localhost",
        "port": env_int("DJANGO_EMAIL_PORT", 587),
        "username": env("DJANGO_EMAIL_USER", ""),
        "password": env("DJANGO_EMAIL_PASSWORD", ""),
        "use_tls": env_bool("DJANGO_EMAIL_USE_TLS", True),
    }
elif EMAIL_BACKEND_NAME.endswith("filebased.EmailBackend"):
    EMAIL_OPTIONS = {
        "file_path": env("DJANGO_EMAIL_FILE_PATH", str(BASE_DIR / "logs" / "emails")),
    }
MAILERS = {
    "default": {
        "BACKEND": EMAIL_BACKEND_NAME,
        "OPTIONS": EMAIL_OPTIONS,
    }
}
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "noreply@hifa.local")

REGISTRATION_EMAIL_VERIFICATION_REQUIRED = env_bool(
    "REGISTRATION_EMAIL_VERIFICATION_REQUIRED", not DEBUG
)
REGISTRATION_EMAIL_VERIFICATION_MAX_AGE = env_int("REGISTRATION_EMAIL_VERIFICATION_MAX_AGE", 86400)
PASSWORD_RESET_TIMEOUT = env_int("PASSWORD_RESET_TIMEOUT", 3600)

# ===== Keamanan autentikasi (throttle & proxy) =====
TRUSTED_PROXY_COUNT = env_int("TRUSTED_PROXY_COUNT", 0)
LOGIN_MAX_ATTEMPTS = env_int("LOGIN_MAX_ATTEMPTS", 5)
LOGIN_USER_MAX_ATTEMPTS = env_int("LOGIN_USER_MAX_ATTEMPTS", 20)
LOGIN_IP_MAX_ATTEMPTS = env_int("LOGIN_IP_MAX_ATTEMPTS", 50)
LOGIN_LOCKOUT_SECONDS = env_int("LOGIN_LOCKOUT_SECONDS", 900)
AUTH_THROTTLE_WINDOW_SECONDS = env_int("AUTH_THROTTLE_WINDOW_SECONDS", 900)
REGISTRATION_RATE_MAX_ATTEMPTS = env_int("REGISTRATION_RATE_MAX_ATTEMPTS", 10)
REGISTRATION_RATE_WINDOW_SECONDS = env_int("REGISTRATION_RATE_WINDOW_SECONDS", 600)
PASSWORD_RESET_RATE_MAX_ATTEMPTS = env_int("PASSWORD_RESET_RATE_MAX_ATTEMPTS", 5)
PASSWORD_RESET_RATE_WINDOW_SECONDS = env_int("PASSWORD_RESET_RATE_WINDOW_SECONDS", 900)
VERIFICATION_RESEND_MAX_ATTEMPTS = env_int("VERIFICATION_RESEND_MAX_ATTEMPTS", 5)
VERIFICATION_RESEND_WINDOW_SECONDS = env_int("VERIFICATION_RESEND_WINDOW_SECONDS", 600)
SESSION_IDLE_TIMEOUT_SECONDS = env_int("SESSION_IDLE_TIMEOUT_SECONDS", 1800)
DJANGO_ADMIN_SESSION_IDLE_TIMEOUT_SECONDS = env_int("DJANGO_ADMIN_SESSION_IDLE_TIMEOUT_SECONDS", 900)
DJANGO_ADMIN_SESSION_EXPIRE_AT_BROWSER_CLOSE = env_bool(
    "DJANGO_ADMIN_SESSION_EXPIRE_AT_BROWSER_CLOSE", True
)

# Di development, alamat email bohongan (mis. budi@hifa atau budi@contoh.local)
# boleh dipakai. Dilarang keras aktif di produksi.
ALLOW_FAKE_EMAILS = env_bool("ALLOW_FAKE_EMAILS", DEBUG)
if ALLOW_FAKE_EMAILS and not DEBUG:
    raise ImproperlyConfigured("ALLOW_FAKE_EMAILS hanya boleh aktif saat DJANGO_DEBUG=1.")

# ===== Celery =====
CELERY_BROKER_URL = env("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", DEBUG)
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_TIMEZONE = TIME_ZONE
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_BEAT_SCHEDULE = {
    "iot-watchdog": {
        "task": "iot.tasks.run_watchdog",
        "schedule": 300.0,
    },
    "iot-cleanup-readings": {
        "task": "iot.tasks.cleanup_readings",
        "schedule": crontab(hour=3),
    },
}
IOT_READING_RETENTION_DAYS = env_int("IOT_READING_RETENTION_DAYS", 90)

# ===== REST API =====
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env_int("JWT_ACCESS_MINUTES", 30)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env_int("JWT_REFRESH_DAYS", 7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Hifa API",
    "DESCRIPTION": (
        "API REST Hifa untuk aplikasi Android native dan integrasi. "
        "Autentikasi memakai JWT Bearer; tenant dipilih eksplisit lewat header X-Tenant-ID."
    ),
    "VERSION": "v1",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": "/api/v1",
}

# ===== Logging =====
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {"format": "{levelname} {asctime} {name} {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
        "error_file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": LOG_DIR / "error.log",
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 5,
            "formatter": "verbose",
            "level": "WARNING",
        },
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {
            "handlers": ["console", "error_file"],
            "level": env("DJANGO_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console", "error_file"],
            "level": "ERROR",
            "propagate": False,
        },
    },
}
