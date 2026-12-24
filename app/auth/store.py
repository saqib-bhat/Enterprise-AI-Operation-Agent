"""Storage for users and their sessions."""
from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, literal, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password, verify_password
from app.config import settings
from app.database.connection import get_session
from app.database.models import UsageCounter, User, UserSession

SESSION_HOURS = 12
# There is no demo admin, because anyone who can open the page can use a demo account.
DEMO_ROLES = ("viewer", "requester", "approver")
ROLES = (*DEMO_ROLES, "admin")
# Names that start with this belong to the shared demo accounts.
DEMO_PREFIX = "demo-"
USERNAME = r"^(?!demo-)[a-z0-9._-]{3,50}\Z"
SHORTEST_PASSWORD, LONGEST_PASSWORD = 12, 200


class WeakPassword(ValueError):
    """The text says what is wrong and may be shown to the user."""


def check_password(role: str, password: str) -> None:
    """Admins need a password, because they control every user. Everyone else signs in with a PIN of 4 digits."""
    if role == "admin":
        if not SHORTEST_PASSWORD <= len(password) <= LONGEST_PASSWORD:
            raise WeakPassword(f"An admin needs a password of {SHORTEST_PASSWORD} to {LONGEST_PASSWORD} characters")
    elif not re.fullmatch("[0-9]{4}", password):
        raise WeakPassword("Use a PIN of 4 digits")
    elif len(set(password)) == 1 or password in "0123456789" or password in "9876543210":
        raise WeakPassword("This PIN is too easy to guess")


@dataclass(frozen=True)
class CurrentUser:
    username: str
    role: str
    # Set for shared demo accounts: a name for this one visitor, to give each their own question limit.
    visitor: str | None = None


def _token_hash(token: str) -> str:
    # The database keeps only the hash, so a leaked table does not contain usable sessions.
    return hashlib.sha256(token.encode()).hexdigest()


def _forget_attempts(session: Session, username: str) -> None:
    # A new password or PIN also helps someone who used up the login attempts.
    session.execute(delete(UsageCounter).where(UsageCounter.name.in_([f"login:{username}", f"login-day:{username}"])))


def save_user(username: str, role: str, password: str | None = None) -> None:
    """Create a user, or change the role or password of an existing one. Open sessions of the user end."""
    with get_session() as session, session.begin():
        user = session.scalar(select(User).where(User.username == username))
        if user is None:
            user = User(username=username, created_at=datetime.now(timezone.utc))
            session.add(user)
        user.role = role
        user.is_active = True
        if password is not None:
            user.password_hash = hash_password(password)
            _forget_attempts(session, username)
        session.flush()
        session.execute(delete(UserSession).where(UserSession.user_id == user.id))


def disable_user(username: str) -> bool:
    """Block a user. Rows are never deleted, because approvals refer to the name."""
    with get_session() as session, session.begin():
        user = session.scalar(select(User).where(User.username == username))
        if user is None:
            return False
        user.is_active = False
        session.execute(delete(UserSession).where(UserSession.user_id == user.id))
        return True


def list_users() -> list[User]:
    """Return everyone who has a password. Demo accounts have none and cannot be managed."""
    with get_session() as session:
        return list(session.scalars(select(User).where(User.password_hash.is_not(None)).order_by(User.username)))


def create_user(username: str, role: str, password: str) -> bool:
    """Create a user. Return False if the name is taken, also by a blocked user."""
    check_password(role, password)
    statement = (
        insert(User)
        .values(username=username, role=role, password_hash=hash_password(password), is_active=True,
                created_at=datetime.now(timezone.utc))
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id))
    with get_session() as session, session.begin():
        return session.scalar(statement) is not None


def change_user(username: str, *, role: str | None = None, password: str | None = None,
                is_active: bool | None = None) -> bool:
    """Change only what is given and end the open sessions of the user. Return False if there is no such user."""
    with get_session() as session, session.begin():
        user = session.scalar(select(User).where(User.username == username, User.password_hash.is_not(None))
                              .with_for_update())
        if user is None:
            return False
        if password is not None:
            check_password(role or user.role, password)
            user.password_hash = hash_password(password)
            _forget_attempts(session, username)
        elif role == "admin" and user.role != "admin":
            raise WeakPassword("Set a new password too, because an admin cannot use a PIN")
        if role is not None:
            user.role = role
        if is_active is not None:
            user.is_active = is_active
        session.execute(delete(UserSession).where(UserSession.user_id == user.id))
        return True


def _start_session(user_id: int) -> str:
    token, now = secrets.token_urlsafe(32), datetime.now(timezone.utc)
    with get_session() as session, session.begin():
        session.execute(delete(UserSession).where(UserSession.expires_at <= now))
        session.execute(delete(UsageCounter).where(UsageCounter.window_start < now - timedelta(days=2)))
        session.add(UserSession(token_hash=_token_hash(token), user_id=user_id,
                                expires_at=now + timedelta(hours=SESSION_HOURS)))
    return token


def log_in(username: str, password: str) -> str | None:
    """Return a new session token, or None if the name or password is wrong.

    `login_without_password` can make the username enough. Demo accounts have their own way in."""
    with get_session() as session:
        user = session.scalar(select(User).where(User.username == username, User.is_active))
    mode = settings.login_without_password
    if user and user.password_hash and (mode == "everyone" or mode == "users" and user.role != "admin"):
        return _start_session(user.id)
    if not verify_password(password, user.password_hash if user else None) or user is None:
        return None
    return _start_session(user.id)


def log_in_demo(role: str) -> str:
    """Open a session for the shared demo account of a role. It has no password."""
    name = f"{DEMO_PREFIX}{role}"
    with get_session() as session, session.begin():
        session.execute(
            insert(User)
            .values(username=name, role=role, is_active=True, created_at=datetime.now(timezone.utc))
            .on_conflict_do_nothing(index_elements=[User.username]))
        user_id = session.scalar(select(User.id).where(User.username == name))
    assert user_id is not None
    return _start_session(user_id)


def find_user(token: str) -> CurrentUser | None:
    query = (
        select(User.username, User.role, User.password_hash.is_(None).label("is_demo"))
        .join(UserSession, UserSession.user_id == User.id)
        .where(UserSession.token_hash == _token_hash(token), User.is_active,
               UserSession.expires_at > datetime.now(timezone.utc),
               # Turning demo accounts off also ends their open sessions.
               or_(User.password_hash.is_not(None), literal(settings.demo_login))))
    with get_session() as session:
        row = session.execute(query).first()
    if row is None:
        return None
    return CurrentUser(row.username, row.role, _token_hash(token)[:16] if row.is_demo else None)


def log_out(token: str) -> None:
    with get_session() as session, session.begin():
        session.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))
