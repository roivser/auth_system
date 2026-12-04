import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
from jose import jwt

from app.core.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:
        return False


def _make_token(data: dict, expires_delta: timedelta) -> str:
    payload = data.copy()
    payload["jti"] = str(uuid.uuid4())
    payload["exp"] = datetime.now(timezone.utc) + expires_delta
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def new_session() -> tuple[str, int]:
    expires = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    return str(uuid.uuid4()), int(expires.timestamp())


def create_access_token(user_id: int, sid: str | None = None, sexp: int | None = None) -> str:
    if sid is None or sexp is None:
        sid, sexp = new_session()
    remaining = datetime.fromtimestamp(sexp, tz=timezone.utc) - datetime.now(timezone.utc)
    return _make_token(
        {"sub": str(user_id), "type": "access", "sid": sid, "sexp": sexp},
        min(timedelta(minutes=settings.access_token_expire_minutes), remaining),
    )


def create_refresh_token(user_id: int, sid: str | None = None, sexp: int | None = None) -> str:
    if sid is None or sexp is None:
        sid, sexp = new_session()
    return _make_token(
        {"sub": str(user_id), "type": "refresh", "sid": sid, "sexp": sexp},
        datetime.fromtimestamp(sexp, tz=timezone.utc) - datetime.now(timezone.utc),
    )


def decode_token(token: str) -> dict:
    return jwt.decode(
        token, settings.secret_key, algorithms=[settings.algorithm],
        options={"require_exp": True, "require_sub": True, "require_jti": True},
    )


def token_expires_at(token: str) -> datetime:
    payload = decode_token(token)
    return datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
