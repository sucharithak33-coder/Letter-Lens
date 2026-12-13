"""
LetterLens settings.

Everything that differs between a laptop and a deployment is read from the environment (or a
`.env` file beside manage.py), so the same code runs on SQLite for development and PostgreSQL in
production without edits. See README.md for every variable.
"""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, True),
)
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY", default="dev-only-insecure-key-change-me")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "patients",
    "documents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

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
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# SQLite by default; set DATABASE_URL=postgres://user:pass@host:5432/letterlens for PostgreSQL.
DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'letterlens.sqlite3'}")}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Europe/London"
USE_I18N = True
USE_TZ = True
DATE_INPUT_FORMATS = ["%d/%m/%Y", "%Y-%m-%d"]

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "documents:workspace"
LOGOUT_REDIRECT_URL = "login"

# --- LetterLens ----------------------------------------------------------------------------

# Where letters come from. `folder` reads .eml/.pdf/.docx files dropped into INBOX_FOLDER; `imap`
# reads a real (test) mailbox, read-only. The Kaggle dataset is loaded with `import_dataset`.
INBOX_SOURCE = env("INBOX_SOURCE", default="folder")
INBOX_FOLDER = Path(env("INBOX_FOLDER", default=str(BASE_DIR / "data" / "inbox")))
INBOX_PROCESSED_FOLDER = Path(env("INBOX_PROCESSED_FOLDER", default=str(BASE_DIR / "data" / "processed")))
IMAP = {
    "HOST": env("IMAP_HOST", default=""),
    "PORT": env.int("IMAP_PORT", default=993),
    "USER": env("IMAP_USER", default=""),
    "PASSWORD": env("IMAP_PASSWORD", default=""),
    "MAILBOX": env("IMAP_MAILBOX", default="INBOX"),
}
MAX_ATTACHMENT_BYTES = env.int("MAX_ATTACHMENT_BYTES", default=20 * 1024 * 1024)

# Where the trained models are saved (by notebooks/02_training.ipynb).
MODELS_DIR = Path(env("MODELS_DIR", default=str(BASE_DIR / "trained_models")))

# Where the Kaggle dataset ("Synthetic UK GP Hospital Letters") is unzipped.
DATASET_DIR = Path(env("DATASET_DIR", default=str(BASE_DIR / "data" / "dataset")))

# How many candidate terms the SNOMED retriever hands the model to choose from.
SNOMED_CANDIDATES = env.int("SNOMED_CANDIDATES", default=3)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
