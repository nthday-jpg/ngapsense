from typing import Annotated

from fastapi import APIRouter, Body, HTTPException
from pwdlib import PasswordHash
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core import config
from app.db.session import DbSession
from app.models.tables import User

router = APIRouter(prefix="/auth")
password_hasher = PasswordHash.recommended()


class Credentials(BaseModel):
    username: str
    password: str


@router.post("/register", status_code=201)
def register(
    db: DbSession,
    username: Annotated[str, Body()],
    password: Annotated[str, Body()],
    registration_key: Annotated[str, Body()],
    email: Annotated[str, Body()] = "",
) -> dict[str, str]:
    if not config.REGISTRATION_KEY or registration_key != config.REGISTRATION_KEY:
        raise HTTPException(403, "Invalid registration key")

    db.add(User(username=username, password_hash=password_hasher.hash(password), email=email))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Username already exists") from None
    return {"username": username}


@router.post("/login")
def login(body: Credentials, db: DbSession) -> dict[str, int | str]:
    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not password_hasher.verify(body.password, user.password_hash):
        raise HTTPException(401, "Invalid username or password")
    return {"user_id": user.id, "username": user.username, "email": user.email}


@router.put("/email")
def update_email(db: DbSession, user_id: Annotated[int, Body()], email: Annotated[str, Body()]) -> dict[str, str]:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Account not found")
    user.email = email
    db.commit()
    return {"email": email}
