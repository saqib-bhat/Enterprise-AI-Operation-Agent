"""Sign in, sign out and see who is signed in."""
from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.api.access import SESSION_COOKIE, limit, signed_in
from app.auth import store
from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter(tags=["login"])

LOGIN_ATTEMPTS, LOGIN_WINDOW = 10, 15 * 60
# There are only 10,000 PINs. This makes trying them all take more than a year.
LOGINS_PER_DAY = 20


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9._-]+$")
    password: str = Field(default="", max_length=200)


class DemoLogin(BaseModel):
    role: Literal["viewer", "requester", "approver"]


def _set_cookie(response: Response, token: str) -> dict[str, bool]:
    response.set_cookie(SESSION_COOKIE, token, max_age=store.SESSION_HOURS * 3600, httponly=True,
                        secure=settings.cookie_secure, samesite="strict")
    return {"signed_in": True}


@router.get("/login")
def login_options():
    """Tell the login page which demo accounts it can offer and who needs a password."""
    return {"demo_roles": store.DEMO_ROLES if settings.demo_login else (),
            "without_password": settings.login_without_password}


@router.post("/login")
def login(request: Login, response: Response):
    username = request.username.lower()
    # Every attempt counts, also for names that do not exist, so the reply does not reveal which names do.
    limit(f"login:{username}", LOGIN_ATTEMPTS, LOGIN_WINDOW)
    if request.password:
        limit(f"login-day:{username}", LOGINS_PER_DAY, 86_400)
    token = store.log_in(username, request.password)
    if token is None:
        logger.warning("login_failed")
        raise HTTPException(401, "The username or password is wrong")
    return _set_cookie(response, token)


@router.post("/login/demo")
def demo_login(request: DemoLogin, response: Response):
    if not settings.demo_login:
        raise HTTPException(404, "Demo accounts are turned off")
    limit("login-demo", 60, 60)
    return _set_cookie(response, store.log_in_demo(request.role))


@router.post("/logout")
def logout(response: Response, ops_session: Annotated[str | None, Cookie()] = None):
    if ops_session:
        store.log_out(ops_session)
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=settings.cookie_secure, samesite="strict")
    return {"signed_in": False}


@router.get("/me")
def me(user: Annotated[store.CurrentUser, Depends(signed_in)]):
    return {"username": user.username, "role": user.role}
