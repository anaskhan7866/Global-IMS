"""
Passwords, sign-in sessions and CSRF protection.

Passwords are stored as PBKDF2-SHA256 hashes (`pbkdf2_sha256$<iterations>$<salt>$<hash>`),
the same format Django uses, built on the standard library only.
"""

import base64
import hashlib
import hmac
import secrets

from starlette.requests import Request

PBKDF2_ITERATIONS = 600_000
SESSION_USER_KEY = 'user_id'
SESSION_AUTH_HASH_KEY = 'auth_hash'
SESSION_CSRF_KEY = 'csrf_token'
CSRF_FORM_FIELD = 'csrf_token'
CSRF_HEADER = 'x-csrf-token'
MIN_PASSWORD_LENGTH = 10


def hash_password(password: str, *, iterations: int | None = None, salt: str | None = None) -> str:
    iterations = iterations or PBKDF2_ITERATIONS
    salt = salt or secrets.token_urlsafe(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${base64.b64encode(digest).decode('ascii')}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, _digest = encoded.split('$', 3)
        iterations = int(iterations)
    except (ValueError, AttributeError):
        return False
    if algorithm != 'pbkdf2_sha256' or iterations < 1:
        return False
    candidate = hash_password(password, iterations=iterations, salt=salt)
    return hmac.compare_digest(candidate.encode('ascii'), encoded.encode('ascii'))


# Used to spend the same time on unknown usernames as on wrong passwords.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


def validate_new_password(password: str, username: str = '') -> list[str]:
    """Rules for new passwords (same spirit as the old Django validators)."""
    problems = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if password.isdigit():
        problems.append("Password cannot be entirely numeric.")
    if username and username.lower() in password.lower():
        problems.append("Password is too similar to the username.")
    if password.lower() in {'password123', 'password1234', 'qwertyuiop', '1234567890', 'adminadmin'}:
        problems.append("Password is too common.")
    return problems


def session_auth_hash(password_hash: str) -> str:
    """Fingerprint of the stored password: changing the password signs out every old session."""
    return hashlib.sha256(('session-auth:' + password_hash).encode('utf-8')).hexdigest()[:32]


def login_session(request: Request, user) -> None:
    """Start a fresh signed-in session (old session data is dropped to prevent fixation)."""
    request.session.clear()
    request.session[SESSION_USER_KEY] = user.id
    request.session[SESSION_AUTH_HASH_KEY] = session_auth_hash(user.password_hash)
    request.session[SESSION_CSRF_KEY] = secrets.token_urlsafe(32)


def logout_session(request: Request) -> None:
    request.session.clear()


def get_csrf_token(request: Request) -> str:
    token = request.session.get(SESSION_CSRF_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        request.session[SESSION_CSRF_KEY] = token
    return token


def csrf_token_is_valid(request: Request, submitted: str | None) -> bool:
    expected = request.session.get(SESSION_CSRF_KEY)
    if not expected or not submitted:
        return False
    return hmac.compare_digest(str(expected), str(submitted))
