"""Let an admin create users, change them and block them."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.access import allow
from app.auth import store

router = APIRouter(prefix="/admin/users", tags=["users"], dependencies=[Depends(allow("admin"))])

Role = Literal["viewer", "requester", "approver", "admin"]
# The store checks the rest, because it depends on the role.
Password = Annotated[str, Field(max_length=store.LONGEST_PASSWORD)]


class NewUser(BaseModel):
    # The default engine cannot check that a name does not start with demo-.
    model_config = ConfigDict(regex_engine="python-re")
    username: Annotated[str, Field(pattern=store.USERNAME)]
    role: Role
    password: Password


class UserChange(BaseModel):
    role: Role | None = None
    password: Password | None = None
    is_active: bool | None = None


@router.get("")
def list_users() -> dict[str, Any]:
    return {"items": [
        {"username": user.username, "role": user.role, "is_active": user.is_active, "created_at": user.created_at}
        for user in store.list_users()]}


@router.post("", status_code=201)
def create_user(request: NewUser) -> dict[str, str]:
    if not store.create_user(request.username, request.role, request.password):
        raise HTTPException(409, "This username is taken")
    return {"username": request.username}


@router.patch("/{username}")
def change_user(username: str, request: UserChange,
                admin: Annotated[store.CurrentUser, Depends(allow("admin"))]) -> dict[str, str]:
    # An admin cannot lock themselves out by mistake.
    if username == admin.username and (request.role or request.is_active is not None):
        raise HTTPException(409, "You cannot change your own role or block yourself")
    if not store.change_user(username, **request.model_dump()):
        raise HTTPException(404, "There is no such user")
    return {"username": username}
