"""
Application settings, read once from environment variables (and a local .env file).

Production (Render): set DEBUG=False, SECRET_KEY, DATABASE_URL, ALLOWED_HOSTS and
ADMIN_PASSWORD in the hosting environment.
"""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

APP_DIR = Path(__file__).resolve().parent.parent  # the app/ package
BASE_DIR = APP_DIR.parent  # project root: .env, alembic.ini, migrations/

# A local .env file (never committed) is loaded for development. Real environment
# variables always win over values in the file.
load_dotenv(BASE_DIR / '.env', override=False)

INSECURE_DEFAULT_KEY = 'insecure-dev-key-change-me'


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == '':
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == '':
        return list(default)
    return [part.strip() for part in raw.split(',') if part.strip()]


def _default_sqlite_path() -> Path:
    """
    Each machine keeps its own permanent database file OUTSIDE the project folder (which may
    be synced by OneDrive/iCloud, and cloud sync can corrupt a database being written):
      Windows: %LOCALAPPDATA%\\GlobalIMS\\global_ims_fastapi.sqlite3
      macOS:   ~/Library/Application Support/GlobalIMS/global_ims_fastapi.sqlite3
      Linux:   ~/.local/share/GlobalIMS/global_ims_fastapi.sqlite3
    """
    if sys.platform == 'win32':
        root = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    elif sys.platform == 'darwin':
        root = Path.home() / 'Library' / 'Application Support'
    else:
        root = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return root / 'GlobalIMS' / 'global_ims_fastapi.sqlite3'


def _database_url() -> str:
    url = (os.environ.get('DATABASE_URL') or '').strip()
    if url:
        # Hosted providers often hand out postgres:// URLs; SQLAlchemy needs the driver name.
        if url.startswith('postgres://'):
            url = 'postgresql+psycopg2://' + url[len('postgres://'):]
        elif url.startswith('postgresql://'):
            url = 'postgresql+psycopg2://' + url[len('postgresql://'):]
        return url
    path = Path(os.environ.get('SQLITE_PATH') or _default_sqlite_path()).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path.as_posix()}"


def _allowed_hosts(raw: list[str]) -> list[str]:
    """Django-style '.example.com' (domain and subdomains) becomes Starlette's two patterns."""
    hosts: list[str] = []
    for host in raw:
        if host.startswith('.'):
            hosts.extend([host[1:], '*' + host])
        else:
            hosts.append(host)
    return hosts


@dataclass(frozen=True)
class Settings:
    debug: bool
    secret_key: str
    database_url: str
    allowed_hosts: list[str]
    trusted_origins: list[str]
    time_zone: str
    session_max_age: int = 60 * 60 * 24 * 30  # 30 days: shop-floor operators stay signed in
    testing: bool = False
    secure_ssl_redirect: bool = True
    hsts_seconds: int = 31536000
    extra: dict = field(default_factory=dict)

    @property
    def is_production(self) -> bool:
        return not self.debug and not self.testing

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.time_zone)


def load_settings() -> Settings:
    debug = _env_bool('DEBUG', False)
    testing = _env_bool('TESTING', False) or 'pytest' in sys.modules
    secret_key = os.environ.get('SECRET_KEY') or INSECURE_DEFAULT_KEY
    if not debug and not testing and (secret_key == INSECURE_DEFAULT_KEY or len(secret_key) < 32):
        raise RuntimeError(
            "CRITICAL: In production (DEBUG=False), you must provide a secure, unique SECRET_KEY "
            "of at least 32 characters in the environment variables."
        )

    hosts = _allowed_hosts(_env_list('ALLOWED_HOSTS', ['localhost', '127.0.0.1', '[::1]', '.onrender.com']))
    if testing:
        hosts.append('testserver')

    return Settings(
        debug=debug,
        secret_key=secret_key,
        database_url=_database_url(),
        allowed_hosts=hosts,
        trusted_origins=_env_list('CSRF_TRUSTED_ORIGINS', [
            'https://global-ims.onrender.com',
            'https://*.onrender.com',
            'https://localhost',
            'http://localhost',
            'http://127.0.0.1',
        ]),
        time_zone=os.environ.get('TIME_ZONE') or 'Asia/Kolkata',
        testing=testing,
        secure_ssl_redirect=_env_bool('SECURE_SSL_REDIRECT', True),
        hsts_seconds=int(os.environ.get('SECURE_HSTS_SECONDS') or 31536000),
    )


settings = load_settings()
