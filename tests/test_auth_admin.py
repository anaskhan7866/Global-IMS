"""Sign-in, sign-out, CSRF and cross-site protection, and admin panel access."""

import pytest
from sqlalchemy import select

from app.models import Employee, User
from app.core.security import verify_password
from tests.conftest import TEST_PASSWORD, make_user

PAGES = ['/', '/inventory/', '/add-inventory/', '/employees/', '/vendor-orders/', '/daily-core-box/', '/dashboard/']


def test_login_page_uses_app_theme(anon):
    res = anon.get('/login/')
    assert res.status_code == 200
    for text in ('css/app.css', 'data-theme-toggle', 'u-card', 'id="login-form"', 'id="login-submit-btn"', 'name="csrf_token"'):
        assert text in res.text
    assert 'cdn.tailwindcss.com' not in res.text


@pytest.mark.parametrize('url', PAGES)
def test_pages_require_sign_in(anon, url):
    res = anon.get(url, follow_redirects=False)
    assert res.status_code == 303
    assert res.headers['location'].startswith('/login/?next=')


def test_bad_password_shows_error(anon, db):
    make_user(db, 'staff')
    res = anon.post('/login/', {'username': 'staff', 'password': 'wrong-password', 'next': '/employees/'})
    assert res.status_code == 400
    assert 'u-alert-error' in res.text and 'correct username and password' in res.text
    assert anon.get('/employees/', follow_redirects=False).status_code == 303


def test_unknown_and_inactive_users_cannot_sign_in(anon, db):
    make_user(db, 'gone', active=False)
    assert anon.post('/login/', {'username': 'gone', 'password': TEST_PASSWORD}).status_code == 400
    assert anon.post('/login/', {'username': 'nobody', 'password': TEST_PASSWORD}).status_code == 400


def test_good_login_redirects_to_next(anon, db):
    make_user(db, 'staff')
    res = anon.post('/login/', {'username': 'STAFF', 'password': TEST_PASSWORD, 'next': '/employees/'})
    assert res.status_code == 303 and res.headers['location'] == '/employees/'
    assert anon.get('/employees/').status_code == 200
    db.rollback()
    assert db.scalars(select(User).where(User.username == 'staff')).one().last_login is not None


@pytest.mark.parametrize('target', ['//evil.example/', 'https://evil.example/', '/\\evil.example', 'javascript:alert(1)'])
def test_login_blocks_open_redirects(anon, db, target):
    make_user(db, 'staff')
    res = anon.post('/login/', {'username': 'staff', 'password': TEST_PASSWORD, 'next': target})
    assert res.headers['location'] == '/'


def test_logout(web):
    page = web.get('/employees/').text
    assert 'action="/logout/"' in page and 'staff' in page
    assert web.post('/logout/').headers['location'] == '/login/'
    assert web.get('/employees/', follow_redirects=False).status_code == 303


def test_logout_requires_csrf(web):
    assert web.client.post('/logout/', follow_redirects=False).status_code == 403
    assert web.get('/employees/').status_code == 200


def test_password_change_signs_out_other_sessions(web, db):
    user = db.scalars(select(User).where(User.username == 'staff')).one()
    from app.core.security import hash_password
    user.password_hash = hash_password('AnotherPassword456!')
    db.commit()
    assert web.get('/employees/', follow_redirects=False).status_code == 303


def test_forms_reject_missing_or_wrong_csrf_token(web, db):
    for token in (None, 'not-the-token'):
        data = {'action': 'add_employee', 'first_name': 'Eve', 'last_name': 'X'}
        if token:
            data['csrf_token'] = token
        res = web.client.post('/employees/', data=data, follow_redirects=False)
        assert res.status_code == 403
    db.rollback()
    assert db.scalars(select(Employee)).first() is None


def test_cross_site_posts_are_blocked(web, db):
    data = {'action': 'add_employee', 'first_name': 'Eve', 'last_name': 'X'}
    assert web.post('/employees/', data, headers={'Origin': 'https://evil.example'}).status_code == 403
    assert web.post('/employees/', data, headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    db.rollback()
    assert db.scalars(select(Employee)).first() is None
    assert web.post('/employees/', data, headers={'Origin': 'http://testserver'}).status_code == 303


def test_security_headers(web):
    res = web.get('/employees/')
    assert res.headers['x-content-type-options'] == 'nosniff'
    assert res.headers['x-frame-options'] == 'DENY'
    assert res.headers['referrer-policy'] == 'same-origin'


def test_admin_link_only_for_superusers(web, admin_web):
    assert 'href="/admin/"' not in web.get('/employees/').text
    assert 'href="/admin/"' in admin_web.get('/employees/').text


def test_admin_access(anon, web, admin_web):
    assert admin_web.get('/admin/').status_code == 200
    assert admin_web.get('/admin/user/list').status_code == 200
    for client in (anon, web):
        res = client.get('/admin/user/list', follow_redirects=False)
        assert res.status_code in (302, 303)
        assert res.headers['location'].endswith('/login/?next=/admin/')
    notice = web.get('/login/', params={'next': '/admin/'}).text
    assert 'does not have permission for the admin panel' in notice


def test_admin_list_pages_render(admin_web):
    for identity in ('item', 'employee', 'production-log', 'company', 'daily-core-box-dispatch', 'contact',
                     'inventory-ledger', 'purchase-order', 'user'):
        assert admin_web.get(f'/admin/{identity}/list').status_code == 200, identity


def test_admin_creates_user_with_hashed_password(admin_web, anon, db):
    res = admin_web.client.post('/admin/user/create', data={
        'username': 'newbie', 'is_active': 'y', 'new_password': 'BrandNewPass99!', 'save': 'Save',
    }, follow_redirects=False)
    assert res.status_code in (302, 303), res.text[:500]
    db.rollback()
    user = db.scalars(select(User).where(User.username == 'newbie')).one()
    assert user.password_hash.startswith('pbkdf2_sha256$')
    assert verify_password('BrandNewPass99!', user.password_hash)
    assert anon.post('/login/', {'username': 'newbie', 'password': 'BrandNewPass99!'}).status_code == 303


def test_no_hardcoded_admin_user(db):
    assert db.scalars(select(User)).first() is None


def test_healthz_is_public(anon):
    assert anon.get('/healthz').status_code == 200
