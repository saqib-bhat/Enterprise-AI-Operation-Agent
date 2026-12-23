"""Who may call a route, and how often."""
from __future__ import annotations

from math import ceil
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Cookie, Depends, HTTPException, Request

from app.auth.limits import consume, seconds_left
from app.auth.store import CurrentUser, find_user
from app.config import settings
from app.monitoring import current

SESSION_COOKIE = "ops_session"


def is_cross_site(request: Request) -> bool:
    """Tell whether a browser sent this change from another website."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return False
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site:
        return fetch_site not in {"same-origin", "none"}
    origin = request.headers.get("origin")
    # Programs that are not browsers send neither header. They hold no cookie that another site could use.
    return bool(origin) and urlsplit(origin).netloc != request.headers.get("host")


def limit(name: str, uses: int, window_seconds: int) -> None:
    if not consume(name, uses, window_seconds):
        wait = seconds_left(window_seconds)
        time = f"{wait} seconds" if wait < 120 else f"{ceil(wait / 60)} minutes"
        raise HTTPException(429, f"Too many requests. Try again in {time}.", {"Retry-After": str(wait)})


def signed_in(ops_session: Annotated[str | None, Cookie()] = None) -> CurrentUser:
    user = find_user(ops_session) if ops_session else None
    if user is None:
        raise HTTPException(401, "Sign in first")
    current().role = user.role
    return user


def allow(*roles: str):
    """Make a dependency that lets only these roles in."""
    def check(user: Annotated[CurrentUser, Depends(signed_in)]) -> CurrentUser:
        if user.role not in roles:
            raise HTTPException(403, "Your role does not allow this")
        return user
    return check


def may_chat(user: Annotated[CurrentUser, Depends(signed_in)]) -> CurrentUser:
    if user.visitor:
        # Visitors share the demo account, so each session has its own limit. A second limit covers all of them,
        # because anyone can open more sessions.
        limit(f"chat:{user.visitor}", settings.chat_requests_per_minute, 60)
        limit("chat:demo", settings.demo_chat_requests_per_minute, 60)
    else:
        limit(f"chat:{user.username}", settings.chat_requests_per_minute, 60)
    return user
