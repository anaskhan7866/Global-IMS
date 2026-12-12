"""
Global-IMS FastAPI application.

Run locally:   uvicorn app.main:app --reload
Production:    uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"
"""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app import web
from app.admin import setup_admin
from app.core.config import settings
from app.routers import auth, daily_core_box, dashboard, employees, inventory, vendor_orders

SESSION_COOKIE = 'gims_session'


class CachedStaticFiles(StaticFiles):
    """Versioned URLs (?v=<hash>) never change content, so browsers may cache them for a year."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            versioned = b'v=' in scope.get('query_string', b'')
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable' if versioned else 'no-cache'
        return response


def _origin_allowed(origin: str, host: str) -> bool:
    if not origin or origin == 'null':
        return False
    scheme_host = origin.split('://', 1)[-1]
    if scheme_host == host:
        return True
    for trusted in settings.trusted_origins:
        if trusted == origin:
            return True
        if '*.' in trusted:
            scheme, _, pattern = trusted.partition('://*.')
            if origin.startswith(scheme + '://') and (origin.endswith('.' + pattern) or origin == f"{scheme}://{pattern}"):
                return True
    return False


class SecurityMiddleware:
    """
    HTTPS redirect (production), standard security headers, and rejection of cross-site
    form posts (Origin / Sec-Fetch-Site checks) for every unsafe request, admin included.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        headers = {k.decode('latin-1').lower(): v.decode('latin-1') for k, v in scope.get('headers', [])}
        if settings.is_production and settings.secure_ssl_redirect and scope.get('scheme') == 'http':
            host = headers.get('host', '')
            query = scope.get('query_string', b'').decode('latin-1')
            url = f"https://{host}{scope.get('path', '/')}" + (f"?{query}" if query else '')
            return await RedirectResponse(url, status_code=301)(scope, receive, send)

        if scope.get('method', 'GET') not in ('GET', 'HEAD', 'OPTIONS', 'TRACE'):
            origin = headers.get('origin')
            if headers.get('sec-fetch-site') == 'cross-site' or (origin and not _origin_allowed(origin, headers.get('host', ''))):
                return await PlainTextResponse('Forbidden (cross-site request blocked).', status_code=403)(scope, receive, send)

        async def send_with_headers(message):
            if message['type'] == 'http.response.start':
                existing = {k.lower() for k, _ in message.get('headers', [])}
                extra = [
                    (b'x-content-type-options', b'nosniff'),
                    (b'x-frame-options', b'DENY'),
                    (b'referrer-policy', b'same-origin'),
                    (b'cross-origin-opener-policy', b'same-origin'),
                ]
                if settings.is_production:
                    extra.append((b'strict-transport-security',
                                  f'max-age={settings.hsts_seconds}; includeSubDomains; preload'.encode()))
                message.setdefault('headers', [])
                message['headers'] = list(message['headers']) + [(k, v) for k, v in extra if k not in existing]
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app() -> FastAPI:
    app = FastAPI(title='Global-IMS', docs_url=None, redoc_url=None, openapi_url=None)
    web.bind_app(app)

    for router in (auth.router, inventory.router, employees.router, vendor_orders.router,
                   daily_core_box.router, dashboard.router):
        app.include_router(router)

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        return PlainTextResponse('ok')

    app.mount('/static', CachedStaticFiles(directory=str(web.STATIC_DIR)), name='static')
    setup_admin(app)

    @app.exception_handler(web.LoginRequired)
    async def _login_required(_request: Request, exc: web.LoginRequired):
        return web.login_redirect(exc.next_path)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        titles = {403: 'Forbidden', 404: 'Page not found', 405: 'Method not allowed'}
        title = titles.get(exc.status_code, 'Error')
        detail = exc.detail if isinstance(exc.detail, str) else title
        return web.templates.TemplateResponse(
            request, 'error.html', {'status_code': exc.status_code, 'title': title, 'detail': detail},
            status_code=exc.status_code, headers=getattr(exc, 'headers', None),
        )

    # Middleware: the last added runs first.
    if not settings.testing:  # gzip hides the template context the test client inspects
        app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        SessionMiddleware, secret_key=settings.secret_key, session_cookie=SESSION_COOKIE,
        max_age=settings.session_max_age, same_site='lax', https_only=settings.is_production,
    )
    app.add_middleware(SecurityMiddleware)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    return app


app = create_app()

