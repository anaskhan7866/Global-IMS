"""
Test setup: a throw-away SQLite database per test run, rebuilt for every test, and helpers
for signing in and posting forms with the CSRF token.
"""

import os
import re
import tempfile

os.environ['TESTING'] = '1'
os.environ.pop('DATABASE_URL', None)
os.environ['SQLITE_PATH'] = os.path.join(tempfile.mkdtemp(prefix='gims-tests-'), 'test.sqlite3')

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import security  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.database import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, User  # noqa: E402

security.PBKDF2_ITERATIONS = 1_000  # fast hashing in tests only
TEST_PASSWORD = 'SecretPassword123!'
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


@pytest.fixture(autouse=True)
def fresh_database():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


# Tests read and write through their own plain connection (deferred transactions). With the
# WAL journal a test's open read never blocks the app's writes; call db.rollback() to end the
# read snapshot and see what a request just changed (like Django's refresh_from_db()).
_test_engine = create_engine(str(engine.url), connect_args={'timeout': 20})


@event.listens_for(_test_engine, 'connect')
def _fk_on(dbapi_connection, _record):
    dbapi_connection.execute('PRAGMA foreign_keys=ON')


TestSession = sessionmaker(bind=_test_engine)


@pytest.fixture
def db():
    session = TestSession()
    yield session
    session.close()


class WebClient:
    """TestClient wrapper that adds the session's CSRF token to every form post."""

    def __init__(self, client: TestClient):
        self.client = client
        self._token = None

    def token(self) -> str:
        if self._token is None:
            page = self.client.get('/login/', params={'next': '/admin/'})
            match = CSRF_RE.search(page.text)
            assert match, 'no CSRF token found on the sign-in page'
            self._token = match.group(1)
        return self._token

    def get(self, url, **kwargs):
        return self.client.get(url, **kwargs)

    def post(self, url, data=None, files=None, follow=False, **kwargs):
        data = dict(data or {})
        data.setdefault('csrf_token', self.token())
        return self.client.post(url, data=data, files=files, follow_redirects=follow, **kwargs)

    def login(self, username: str, password: str = TEST_PASSWORD):
        response = self.post('/login/', {'username': username, 'password': password, 'next': '/'})
        self._token = None  # a new session gets a new token
        return response


def make_user(db, username='staff', superuser=False, password=TEST_PASSWORD, active=True) -> User:
    user = User(username=username, password_hash=security.hash_password(password),
                is_superuser=superuser, is_active=active)
    db.add(user)
    db.commit()
    return user


@pytest.fixture
def anon():
    with TestClient(app) as client:
        yield WebClient(client)


@pytest.fixture
def web(db):
    make_user(db, 'staff')
    with TestClient(app) as client:
        wc = WebClient(client)
        assert wc.login('staff').status_code == 303
        yield wc


@pytest.fixture
def admin_web(db):
    make_user(db, 'boss', superuser=True)
    with TestClient(app) as client:
        wc = WebClient(client)
        assert wc.login('boss').status_code == 303
        yield wc
