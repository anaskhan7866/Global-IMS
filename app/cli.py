"""
Command-line tasks.

    python -m app.cli init                      # apply migrations, then set up the admin account
    python -m app.cli createuser NAME [--superuser]
    python -m app.cli setpassword NAME

`init` creates or updates the 'admin' superuser ONLY from the ADMIN_PASSWORD environment
variable (ADMIN_USERNAME changes the name). There is no built-in default password, and the
password is never printed.
"""

import argparse
import getpass
import os
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select

from app.core.config import BASE_DIR
from app.core.database import SessionLocal
from app.models import User
from app.core.security import hash_password, validate_new_password


def migrate() -> None:
    cfg = Config(str(BASE_DIR / 'alembic.ini'))
    cfg.set_main_option('script_location', str(BASE_DIR / 'migrations'))
    command.upgrade(cfg, 'head')


def _find_user(db, username: str):
    return db.scalars(select(User).where(func.lower(User.username) == username.lower())).first()


def ensure_admin() -> None:
    password = os.environ.get('ADMIN_PASSWORD', '').strip()
    username = os.environ.get('ADMIN_USERNAME', '').strip() or 'admin'
    with SessionLocal() as db:
        if password:
            user = _find_user(db, username)
            created = user is None
            if created:
                user = User(username=username, password_hash='')
                db.add(user)
            user.password_hash = hash_password(password)
            user.is_active = True
            user.is_superuser = True
            db.commit()
            print(f"Superuser '{username}' {'created' if created else 'updated'} from ADMIN_PASSWORD.")
        elif not db.scalar(select(func.count(User.id)).where(User.is_superuser.is_(True), User.is_active.is_(True))):
            print("WARNING: no superuser exists and ADMIN_PASSWORD is not set. "
                  "Set it in the environment, or run: python -m app.cli createuser admin --superuser")
        else:
            print("Superuser configuration unchanged (ADMIN_PASSWORD not set).")


def _ask_password(username: str) -> str:
    while True:
        first = getpass.getpass('Password: ')
        if first != getpass.getpass('Password (again): '):
            print("Passwords do not match.")
            continue
        problems = validate_new_password(first, username)
        if problems:
            print('\n'.join(problems))
            continue
        return first


def create_user(username: str, superuser: bool) -> int:
    with SessionLocal() as db:
        if _find_user(db, username):
            print(f"User '{username}' already exists.")
            return 1
        db.add(User(username=username, password_hash=hash_password(_ask_password(username)),
                    is_active=True, is_superuser=superuser))
        db.commit()
    print(f"{'Superuser' if superuser else 'User'} '{username}' created.")
    return 0


def set_password(username: str) -> int:
    with SessionLocal() as db:
        user = _find_user(db, username)
        if not user:
            print(f"No user named '{username}'.")
            return 1
        user.password_hash = hash_password(_ask_password(user.username))
        db.commit()
    print(f"Password changed for '{username}'. Their other sessions are signed out.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='python -m app.cli')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('init', help='apply database migrations and set up the admin account')
    sub.add_parser('migrate', help='apply database migrations only')
    p_create = sub.add_parser('createuser', help='create a user (asks for the password)')
    p_create.add_argument('username')
    p_create.add_argument('--superuser', action='store_true', help='can also open the admin panel')
    p_pass = sub.add_parser('setpassword', help="change a user's password")
    p_pass.add_argument('username')
    args = parser.parse_args(argv)

    if args.cmd in ('init', 'migrate'):
        migrate()
        if args.cmd == 'init':
            ensure_admin()
        return 0
    if args.cmd == 'createuser':
        return create_user(args.username.strip(), args.superuser)
    return set_password(args.username.strip())


if __name__ == '__main__':
    sys.exit(main())
