from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import AuthConfig, get_auth_config

ALGORITHM = "HS256"
TOKEN_LIFETIME = timedelta(minutes=60)
BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}
bearer = HTTPBearer(auto_error=False)


def auth_config() -> AuthConfig:
    try:
        return get_auth_config()
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from None


def create_access_token(user_id: int, secret: str) -> str:
    return jwt.encode({"sub": str(user_id), "exp": datetime.now(UTC) + TOKEN_LIFETIME}, secret, algorithm=ALGORITHM)


def require_auth(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
    if credentials is None:
        raise HTTPException(401, "Bearer token required", headers=BEARER_CHALLENGE)

    secret = auth_config().jwt_secret
    try:
        claims = jwt.decode(credentials.credentials, secret, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid or expired token", headers=BEARER_CHALLENGE) from None

    subject = claims["sub"]
    if not (subject.isascii() and subject.isdecimal()) or subject.startswith("0"):
        raise HTTPException(401, "Invalid or expired token", headers=BEARER_CHALLENGE)
