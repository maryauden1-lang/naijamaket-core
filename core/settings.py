"""
Django settings for core project.
Configured for NaijaSale production with Coolify, SQLite (WAL High-Concurrency), and Backblaze B2.
"""

from pathlib import Path
import os

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Security settings
SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-naijasale-prod-hardened-key-x889210-change-in-coolify'
)

# DEBUG: Strictly False in production unless DJANGO_DEBUG=True is explicitly set.
DEBUG = os.environ.get('DJANGO_DEBUG', os.environ.get('DEBUG', 'False')).strip().lower() in ('true', '1', 'yes')

ALLOWED_HOSTS = [
    '127.0.0.1',
    'localhost',
    'naijasale.com',
    'www.naijasale.com',
    '.naijasale.com',
]

CSRF_TRUSTED_ORIGINS = [
    'https://naijasale.com',
    'https://www.naijasale.com',
    'http://127.0.0.1:8000',
    'http://localhost:8000',
]

# ==============================================================================
# PRODUCTION SSL, REVERSE PROXY & SECURITY HEADERS
# (Only enforced when DEBUG is strictly False in production)
# ==============================================================================
if not DEBUG:
    # Tell Django it sits behind Cloudflare and Coolify's Traefik reverse proxy
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = True

    # Cookie security (Transmit only over HTTPS)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

    # Browser defense headers
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'

    # HTTP Strict Transport Security (HSTS - 1 Year)
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sitemaps',
    'django.contrib.humanize',
    'django.contrib.sites',

    # Third-party apps
    'axes',
    'storages',  # Required for Backblaze B2 S3 storage
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',

    # Local applications
    'marketplace.apps.MarketplaceConfig',
    'premium.apps.PremiumConfig',
]

SITE_ID = 1

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'axes.middleware.AxesMiddleware',
    'marketplace.middleware.ActiveUserMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            BASE_DIR / 'marketplace' / 'templates' / 'marketplace',
            BASE_DIR / 'templates',
        ],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'marketplace.context_processors.unread_notifications',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

# ==============================================================================
# DATABASE CONFIGURATION (HIGH-CONCURRENCY SQLITE WAL MODE)
# Automatically uses /app/data/db.sqlite3 on the server if present,
# otherwise falls back to local db.sqlite3 on your laptop.
# ==============================================================================
DATA_DIR = BASE_DIR / 'data'
if (DATA_DIR / 'db.sqlite3').exists():
    DB_PATH = DATA_DIR / 'db.sqlite3'
else:
    DB_PATH = BASE_DIR / 'db.sqlite3'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': DB_PATH,
        'CONN_MAX_AGE': 60,
        'OPTIONS': {
            'timeout': 20,
            'init_command': (
                'PRAGMA journal_mode=WAL;'
                'PRAGMA synchronous=NORMAL;'
                'PRAGMA temp_store=MEMORY;'
                'PRAGMA cache_size=-32000;'
                'PRAGMA busy_timeout=5000;'
            ),
        },
    }
}

# Database cache for visitor tracking (tuned for high traffic)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
        'LOCATION': 'naijasale_cache_table',
        'TIMEOUT': 300,
        'OPTIONS': {
            'MAX_ENTRIES': 5000,
            'CULL_FREQUENCY': 4,
        },
    }
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Axes security + Django Allauth Google OAuth
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = None

# Localization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Lagos'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Icons)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
] if (BASE_DIR / 'static').exists() else []
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# ==============================================================================
# BACKBLAZE B2 STORAGE + CLOUDFLARE CDN CONFIGURATION
# Uploads go directly to Backblaze B2; public image URLs serve via Cloudflare CDN
# ==============================================================================
BUCKET_NAME = (
    os.environ.get('AWS_STORAGE_BUCKET_NAME')
    or os.environ.get('AWS_S3_BUCKET_NAME')
    or os.environ.get('BACKBLAZE_BUCKET_NAME')
)

ACCESS_KEY = (
    os.environ.get('AWS_ACCESS_KEY_ID')
    or os.environ.get('BACKBLAZE_KEY_ID')
)

SECRET_KEY_B2 = (
    os.environ.get('AWS_SECRET_ACCESS_KEY')
    or os.environ.get('BACKBLAZE_APPLICATION_KEY')
)

ENDPOINT_URL = (
    os.environ.get('AWS_S3_ENDPOINT_URL')
    or os.environ.get('BACKBLAZE_S3_ENDPOINT')
    or 'https://s3.us-east-005.backblazeb2.com'
)

if BUCKET_NAME and ACCESS_KEY and SECRET_KEY_B2:
    AWS_ACCESS_KEY_ID = ACCESS_KEY
    AWS_SECRET_ACCESS_KEY = SECRET_KEY_B2
    AWS_STORAGE_BUCKET_NAME = BUCKET_NAME
    AWS_S3_ENDPOINT_URL = ENDPOINT_URL

    AWS_S3_CUSTOM_DOMAIN = os.environ.get('AWS_S3_CUSTOM_DOMAIN', 'media.naijasale.com')
    AWS_DEFAULT_ACL = None
    AWS_S3_FILE_OVERWRITE = False
    AWS_QUERYSTRING_AUTH = False
    AWS_S3_OBJECT_PARAMETERS = {
        'CacheControl': 'public, max-age=31536000, immutable',
    }

    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
            "OPTIONS": {},
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    MEDIA_URL = f"https://{AWS_S3_CUSTOM_DOMAIN}/"
else:
    # Local fallback for development on laptop
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
    MEDIA_URL = '/media/'
    MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

SESSION_COOKIE_AGE = 86400 * 30
SESSION_SAVE_EVERY_REQUEST = False

# ==============================================================================
# MONETIZATION, AI & PAYMENT GATEWAYS
# ==============================================================================
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')

PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', 'sk_test_placeholder')
PAYSTACK_PUBLIC_KEY = os.environ.get('PAYSTACK_PUBLIC_KEY', 'pk_test_placeholder')

FLUTTERWAVE_SECRET_KEY = os.environ.get('FLUTTERWAVE_SECRET_KEY', 'FLWSECK_TEST-placeholder')
FLUTTERWAVE_PUBLIC_KEY = os.environ.get('FLUTTERWAVE_PUBLIC_KEY', 'FLWPUBK_TEST-placeholder')
FLUTTERWAVE_SECRET_HASH = os.environ.get('FLUTTERWAVE_SECRET_HASH', 'naijasale-flw-secret-hash')

NOWPAYMENTS_API_KEY = os.environ.get('NOWPAYMENTS_API_KEY', '')
NOWPAYMENTS_IPN_SECRET = os.environ.get('NOWPAYMENTS_IPN_SECRET', '')

# ==============================================================================
# BREVO TRANSACTIONAL SMTP EMAIL CONFIGURATION (OTP & PASSWORD RESET)
# ==============================================================================
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp-relay.brevo.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
EMAIL_USE_TLS = True
EMAIL_HOST_USER = (
    os.environ.get('EMAIL_HOST_USER')
    or os.environ.get('BREVO_SMTP_LOGIN')
    or ''
)
EMAIL_HOST_PASSWORD = (
    os.environ.get('EMAIL_HOST_PASSWORD')
    or os.environ.get('BREVO_SMTP_KEY')
    or ''
)
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Naijasale <support@naijasale.com>')

# ==============================================================================
# GOOGLE OAUTH / DJANGO-ALLAUTH CONFIGURATION
# ==============================================================================
SOCIALACCOUNT_LOGIN_ON_GET = True
SOCIALACCOUNT_AUTO_SIGNUP = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
ACCOUNT_EMAIL_VERIFICATION = 'none'
ACCOUNT_DEFAULT_HTTP_PROTOCOL = 'http' if DEBUG else 'https'

SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'SCOPE': [
            'profile',
            'email',
        ],
        'AUTH_PARAMS': {
            'access_type': 'online',
        },
        'OAUTH_PKCE_ENABLED': True,
        'FETCH_USERINFO': True,
        'APP': {
            'client_id': os.environ.get(
                'GOOGLE_CLIENT_ID',
                '369412127606-l7dv63lt3bauei5uggrg8kacuucfubhv.apps.googleusercontent.com'
            ),
            'secret': os.environ.get('GOOGLE_CLIENT_SECRET', ''),
            'key': '',
        },
    }
}

# ==============================================================================
# AUTHENTICATION & PORTAL REDIRECTS
# ==============================================================================
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'

# ==============================================================================
# MEDIA UPLOAD LIMITS (10MB PER IMAGE / 100MB BATCH)
# ==============================================================================
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 100 * 1024 * 1024