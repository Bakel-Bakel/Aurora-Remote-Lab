from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, status

from .config import settings

ALGORITHM = "HS256"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def issue_token(user: str) -> str:
    exp = _now() + timedelta(seconds=settings.jwt_ttl)
    return jwt.encode({"sub": user, "exp": exp, "typ": "access"}, settings.jwt_secret, algorithm=ALGORITHM)


def verify_token(token: str) -> str:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token") from exc
    if payload.get("typ") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token type")
    user = payload.get("sub")
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token")
    return user


def issue_ws_token(session_id: str, user: str) -> str:
    exp = _now() + timedelta(seconds=settings.ws_token_ttl)
    return jwt.encode(
        {"sub": user, "sid": session_id, "exp": exp, "typ": "ws"},
        settings.jwt_secret,
        algorithm=ALGORITHM,
    )


def verify_ws_token(token: str) -> str:
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing token")
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token") from exc
    if payload.get("typ") != "ws":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token type")
    user = payload.get("sub")
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token")
    return user


def verify_credentials(username: str, password: str) -> bool:
    users = settings.parse_users()
    stored = users.get(username)
    if stored is None:
        return False
    # TODO: move to bcrypt-hashed user store; plaintext-in-env is acceptable for v0.1.
    return stored == password
