"""
Shared web plumbing: Jinja2 templates (with the Django-style filters the pages use),
flash messages, redirects, CSRF-checked form parsing and the sign-in guard.
"""

import datetime
import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy.orm import Session
from starlette.datastructures import FormData
from starlette.responses import RedirectResponse

from app.core import security
from app.core.config import APP_DIR
from app.core.database import get_db, localtime
from app.models import User

TEMPLATE_DIR = APP_DIR / 'templates'
STATIC_DIR = APP_DIR / 'static'

_app = None  # set by app.main so templates and handlers can build URLs from route names


def bind_app(app) -> None:
    global _app
    _app = app


def url_path(name: str, **params) -> str:
    """Path for a named route, e.g. url_path('employee-detail', pk=3, month=5)."""
    return str(_app.url_path_for(name, **{k: str(v) for k, v in params.items()}))


# ---------------------------------------------------------------------------
# Django-compatible template filters
# ---------------------------------------------------------------------------
_MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
           'September', 'October', 'November', 'December']
_MONTHS_AP = ['Jan.', 'Feb.', 'March', 'April', 'May', 'June', 'July', 'Aug.', 'Sept.', 'Oct.', 'Nov.', 'Dec.']
_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def _ordinal_suffix(day: int) -> str:
    if 10 <= day % 100 <= 20:
        return 'th'
    return {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')


def _date_char(value, ch: str) -> str:
    is_dt = isinstance(value, datetime.datetime)
    hour = value.hour if is_dt else 0
    minute = value.minute if is_dt else 0
    h12 = hour % 12 or 12
    table = {
        'd': lambda: f"{value.day:02d}",
        'j': lambda: str(value.day),
        'D': lambda: _DAYS[value.weekday()][:3],
        'l': lambda: _DAYS[value.weekday()],
        'S': lambda: _ordinal_suffix(value.day),
        'm': lambda: f"{value.month:02d}",
        'n': lambda: str(value.month),
        'M': lambda: _MONTHS[value.month - 1][:3],
        'b': lambda: _MONTHS[value.month - 1][:3].lower(),
        'F': lambda: _MONTHS[value.month - 1],
        'N': lambda: _MONTHS_AP[value.month - 1],
        'Y': lambda: f"{value.year:04d}",
        'y': lambda: f"{value.year % 100:02d}",
        'H': lambda: f"{hour:02d}",
        'G': lambda: str(hour),
        'h': lambda: f"{h12:02d}",
        'g': lambda: str(h12),
        'i': lambda: f"{minute:02d}",
        's': lambda: f"{value.second:02d}" if is_dt else '00',
        'A': lambda: 'AM' if hour < 12 else 'PM',
        'a': lambda: 'a.m.' if hour < 12 else 'p.m.',
        'P': lambda: ('midnight' if hour == 0 and minute == 0 else 'noon' if hour == 12 and minute == 0
                      else f"{h12}{':%02d' % minute if minute else ''} {'a.m.' if hour < 12 else 'p.m.'}"),
    }
    fn = table.get(ch)
    return fn() if fn else ch


def date_filter(value, fmt: str = 'N j, Y') -> str:
    """Django's |date filter (format characters: d j D l S m n M b F N Y y H G h g i s A a P)."""
    if value in (None, ''):
        return ''
    if isinstance(value, datetime.datetime):
        value = localtime(value)
    elif not isinstance(value, datetime.date):
        return ''
    out, escaped = [], False
    for ch in fmt:
        if escaped:
            out.append(ch)
            escaped = False
        elif ch == '\\':
            escaped = True
        else:
            out.append(_date_char(value, ch))
    return ''.join(out)


def floatformat(value, arg=-1) -> str:
    """Django's |floatformat: N decimals; negative N shows decimals only when needed."""
    try:
        number = Decimal(str(value))
        places = int(arg)
    except (InvalidOperation, ValueError, TypeError):
        return ''
    if not number.is_finite():
        return str(value)
    exp = Decimal(1).scaleb(-abs(places))
    rounded = number.quantize(exp, rounding=ROUND_HALF_UP)
    if places < 0 and rounded == rounded.to_integral_value():
        rounded = rounded.quantize(Decimal(1))
    text = format(rounded, 'f')
    return '0' if text in ('-0',) else text


_JS_ESCAPES = {
    ord('\\'): '\\u005C', ord("'"): '\\u0027', ord('"'): '\\u0022', ord('>'): '\\u003E',
    ord('<'): '\\u003C', ord('&'): '\\u0026', ord('='): '\\u003D', ord('-'): '\\u002D',
    ord(';'): '\\u003B', ord('`'): '\\u0060', ord(' '): '\\u2028', ord(' '): '\\u2029',
}
_JS_ESCAPES.update({c: f'\\u{c:04X}' for c in range(32)})


def escapejs(value) -> Markup:
    """Make text safe inside a JavaScript string literal (Django's |escapejs)."""
    if value is None:
        value = ''
    return Markup(str(value).translate(_JS_ESCAPES))


def _json_default(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serialisable")


def json_script(value, element_id: str) -> Markup:
    """Embed data as JSON in a <script type="application/json"> tag (Django's |json_script)."""
    data = json.dumps(value, default=_json_default)
    data = data.replace('<', '\\u003C').replace('>', '\\u003E').replace('&', '\\u0026')
    return Markup(f'<script id="{escape(element_id)}" type="application/json">{data}</script>')


def pluralize(value, suffix: str = 's') -> str:
    singular, plural = ('', suffix) if ',' not in suffix else suffix.split(',', 1)
    try:
        count = len(value) if hasattr(value, '__len__') and not isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return ''
    return singular if count == 1 else plural


def stringformat(value, fmt: str) -> str:
    try:
        return ('%' + fmt) % value
    except (TypeError, ValueError):
        return ''


def _finalize(value):
    """Render bare dates the way Django did ('Dec. 12, 2026')."""
    if isinstance(value, datetime.datetime):
        return date_filter(value, 'N j, Y, P')
    if isinstance(value, datetime.date):
        return date_filter(value, 'N j, Y')
    return value


@lru_cache(maxsize=256)
def _static_version(path: str) -> str:
    try:
        return hashlib.sha256((STATIC_DIR / path).read_bytes()).hexdigest()[:12]
    except OSError:
        return ''


def static(path: str) -> str:
    """URL of a static file with a content hash, so browsers can cache it for a year safely."""
    version = _static_version(path)
    return f"/static/{path}?v={version}" if version else f"/static/{path}"


templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
_env = templates.env
_env.finalize = _finalize
_env.trim_blocks = False
_env.filters.update({
    'date': date_filter,
    'floatformat': floatformat,
    'escapejs': escapejs,
    'json_script': json_script,
    'pluralize': pluralize,
    'stringformat': stringformat,
})
_env.globals.update({
    'url': lambda name, **params: url_path(name, **params),
    'static': static,
})


# ---------------------------------------------------------------------------
# Flash messages (shown once on the next page)
# ---------------------------------------------------------------------------
class Message:
    def __init__(self, level: str, text: str):
        self.tags = level
        self.message = text

    def __str__(self) -> str:
        return self.message


def flash(request: Request, level: str, text: str) -> None:
    queue = list(request.session.get('_messages', []))
    queue.append([level, text])
    request.session['_messages'] = queue


def success(request: Request, text: str) -> None:
    flash(request, 'success', text)


def error(request: Request, text: str) -> None:
    flash(request, 'error', text)


def info(request: Request, text: str) -> None:
    flash(request, 'info', text)


def warning(request: Request, text: str) -> None:
    flash(request, 'warning', text)


def pop_messages(request: Request) -> list[Message]:
    queue = request.session.pop('_messages', None) or []
    return [Message(level, text) for level, text in queue]


# ---------------------------------------------------------------------------
# Rendering and redirects
# ---------------------------------------------------------------------------
def render(request: Request, template: str, context: dict | None = None, status_code: int = 200):
    ctx = dict(context or {})
    token = security.get_csrf_token(request)
    ctx.setdefault('messages', pop_messages(request))
    ctx.setdefault('user', getattr(request.state, 'user', None))
    ctx['csrf_token'] = token
    ctx['csrf_input'] = lambda: Markup(f'<input type="hidden" name="{security.CSRF_FORM_FIELD}" value="{escape(token)}">')
    return templates.TemplateResponse(request, template, ctx, status_code=status_code)


def redirect_to(name: str, query: str = '', **params) -> RedirectResponse:
    url = url_path(name, **params)
    if query:
        url = f"{url}?{query}"
    return RedirectResponse(url, status_code=303)


def redirect_url(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# ---------------------------------------------------------------------------
# Dependencies: signed-in user, CSRF-checked form data
# ---------------------------------------------------------------------------
class LoginRequired(Exception):
    def __init__(self, next_path: str):
        self.next_path = next_path


def login_redirect(next_path: str) -> RedirectResponse:
    return RedirectResponse(f"{url_path('login')}?next={quote(next_path, safe='/')}", status_code=303)


def load_session_user(request: Request, db: Session) -> User | None:
    user_id = request.session.get(security.SESSION_USER_KEY)
    if not user_id:
        return None
    user = db.get(User, user_id)
    if not user or not user.is_active:
        return None
    if request.session.get(security.SESSION_AUTH_HASH_KEY) != security.session_auth_hash(user.password_hash):
        return None  # password changed since this session signed in
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = load_session_user(request, db)
    if user is None:
        path = request.url.path + (f"?{request.url.query}" if request.url.query else '')
        raise LoginRequired(path)
    request.state.user = user
    return user


async def checked_form(request: Request) -> FormData:
    """Parse the POSTed form and reject it unless it carries this session's CSRF token."""
    form = await request.form(max_files=5, max_fields=500)
    submitted = form.get(security.CSRF_FORM_FIELD) or request.headers.get(security.CSRF_HEADER)
    if not security.csrf_token_is_valid(request, submitted if isinstance(submitted, str) else None):
        raise HTTPException(status_code=403, detail="CSRF verification failed. Reload the page and try again.")
    return form
