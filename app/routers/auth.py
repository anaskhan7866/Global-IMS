"""Sign in and sign out."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from app.core import security
from app.core.database import get_db, utcnow
from app.models import User
from app.web import checked_form, load_session_user, redirect_url, render

router = APIRouter()


def safe_next(target: str | None) -> str:
    """Only allow redirects to paths on this site (blocks open redirects like //evil.com)."""
    if not target or not isinstance(target, str):
        return '/'
    target = target.strip()
    if not target.startswith('/') or target.startswith('//') or target.startswith('/\\'):
        return '/'
    return target


@router.get('/login/', name='login')
def login_page(request: Request, next: str = '/', db: Session = Depends(get_db)):
    user = load_session_user(request, db)
    if user is not None and next != '/admin/':
        return redirect_url(safe_next(next))
    notice = ''
    if user is not None:
        notice = f"You are signed in as {user.username}, which does not have permission for the admin panel. Sign in with another account below."
    return render(request, 'auth/login.html', {'next': safe_next(next), 'username': '', 'error': '', 'notice': notice})


@router.post('/login/')
def login_submit(request: Request, form: FormData = Depends(checked_form), db: Session = Depends(get_db)):
    username = (form.get('username') or '').strip() if isinstance(form.get('username'), str) else ''
    password = form.get('password') if isinstance(form.get('password'), str) else ''
    next_url = safe_next(form.get('next') if isinstance(form.get('next'), str) else '/')

    user = db.scalars(select(User).where(func.lower(User.username) == username.lower()).limit(1)).first() if username else None
    if user is None:
        security.burn_password_check(password or 'x')
    if user is None or not user.is_active or not password or not security.verify_password(password, user.password_hash):
        return render(request, 'auth/login.html', {
            'next': next_url,
            'username': username[:150],
            'error': "Please enter a correct username and password. Note that both fields may be case-sensitive.",
            'notice': '',
        }, status_code=400)

    user.last_login = utcnow()
    db.commit()
    security.login_session(request, user)
    return redirect_url(next_url)


@router.post('/logout/', name='logout')
def logout(request: Request, _form: FormData = Depends(checked_form)):
    security.logout_session(request)
    return redirect_url('/login/')
