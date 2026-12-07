import os
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


BASE_DIR = Path(__file__).resolve().parent.parent


def enabled(key, default=False):
    return os.environ.get(key, "1" if default else "0").lower() in {"1", "true", "yes"}


def values(key):
    return [value.strip() for value in os.environ.get(key, "").split(",") if value.strip()]


DEBUG = enabled("PULSO_DEBUG", default=True)
SECRET_KEY = os.environ.get("PULSO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Configura PULSO_SECRET_KEY antes de iniciar en producción.")
    SECRET_KEY = "django-insecure-pulso-solo-para-desarrollo-local"

SITE_URL = os.environ.get("SITE_URL", "http://localhost:3000").rstrip("/")
site = urlsplit(SITE_URL)
if not DEBUG and (site.scheme != "https" or not site.hostname or site.path or site.query or site.fragment):
    raise ImproperlyConfigured("SITE_URL debe ser el origen HTTPS público, sin ruta.")
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"] + values("PULSO_ALLOWED_HOSTS")
if site.hostname and site.hostname not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(site.hostname)
CSRF_TRUSTED_ORIGINS = [SITE_URL, *values("PULSO_CSRF_TRUSTED_ORIGINS")]

if enabled("PULSO_TRUST_PROXY"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if not DEBUG:
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "tickets",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "pulso.urls"
WSGI_APPLICATION = "pulso.wsgi.application"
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
                "pulso.context_processors.public_settings",
            ],
        },
    },
]

if os.environ.get("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "pulso"),
            "USER": os.environ.get("POSTGRES_USER", "pulso"),
            "PASSWORD": os.environ["POSTGRES_PASSWORD"],
            "HOST": os.environ["POSTGRES_HOST"],
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
        },
    }
else:
    if not DEBUG:
        raise ImproperlyConfigured("Configura PostgreSQL para el despliegue en producción.")
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get("PULSO_SQLITE_FILE", BASE_DIR / "db.sqlite3"),
            "OPTIONS": {"transaction_mode": "IMMEDIATE"},
        },
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
LANGUAGE_CODE = "es-es"
TIME_ZONE = os.environ.get("PULSO_TIME_ZONE", "Europe/Madrid")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = Path(os.environ.get("PULSO_STATIC_ROOT", BASE_DIR / "staticfiles"))
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SITE_NAME = os.environ.get("PULSO_SITE_NAME", "Pulso.").strip() or "Pulso."
SOURCE_URL = os.environ.get("PULSO_SOURCE_URL", "").strip()
if SOURCE_URL:
    source = urlsplit(SOURCE_URL)
    if source.scheme != "https" or not source.hostname:
        raise ImproperlyConfigured("PULSO_SOURCE_URL debe ser una URL HTTPS.")

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend",
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = enabled("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = enabled("EMAIL_USE_SSL")
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "Pulso <entradas@localhost>")
