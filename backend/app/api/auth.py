from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pwdlib import PasswordHash
from pwdlib.exceptions import HashVerificationError, UnknownHashError
from pydantic import BaseModel, SecretStr
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.auth import BEARER_CHALLENGE, auth_config, create_access_token, require_auth
from app.core.config import AuthConfig
from app.db.session import get_db
from app.models.tables import User

router = APIRouter(prefix="/auth", tags=["Authentication"])
DbSession = Annotated[Session, Depends(get_db)]
AuthSettings = Annotated[AuthConfig, Depends(auth_config)]
password_hasher = PasswordHash.recommended()


class Credentials(BaseModel):
    username: str
    password: SecretStr


class Registration(Credentials):
    registration_key: SecretStr
    email: str = ""


class EmailUpdate(BaseModel):
    email: str


@router.post("/register", status_code=201)
def register(body: Registration, config: AuthSettings, db: DbSession) -> dict[str, str]:
    if not compare_digest(body.registration_key.get_secret_value().encode(), config.registration_key.encode()):
        raise HTTPException(403, "Invalid registration key")

    username = body.username.strip()
    password = body.password.get_secret_value()
    if not 1 <= len(username) <= 64 or "\x00" in username:
        raise HTTPException(422, "Username must contain 1 to 64 valid characters")
    if len(password) < 8:
        raise HTTPException(422, "Password must have at least 8 characters")

    registration = (
        insert(User).values(username=username, password_hash=password_hasher.hash(password), email=body.email)
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id)
    )
    with db.begin():
        if db.scalar(registration) is None:
            raise HTTPException(409, "Username already exists")
    return {"username": username}


@router.post("/login")
def login(body: Credentials, config: AuthSettings, db: DbSession) -> dict[str, str]:
    invalid_credentials = HTTPException(401, "Invalid username or password", headers=BEARER_CHALLENGE)
    username = body.username.strip()
    if not 1 <= len(username) <= 64 or "\x00" in username:
        raise invalid_credentials
    user = db.scalar(select(User).where(User.username == username))
    if user is None:
        raise invalid_credentials

    try:
        verified = password_hasher.verify(body.password.get_secret_value(), user.password_hash)
    except (UnknownHashError, HashVerificationError):
        raise invalid_credentials from None
    if not verified:
        raise invalid_credentials
    return {"access_token": create_access_token(user.id, config.jwt_secret), "token_type": "bearer", "email": user.email}


@router.put("/email")
def update_email(body: EmailUpdate, user_id: Annotated[int, Depends(require_auth)], db: DbSession) -> EmailUpdate:
    with db.begin():
        email = db.scalar(update(User).where(User.id == user_id).values(email=body.email).returning(User.email))
        if email is None:
            raise HTTPException(401, "Account no longer exists", headers=BEARER_CHALLENGE)
    return EmailUpdate(email=email)
