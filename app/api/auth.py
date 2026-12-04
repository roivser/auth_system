from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.utils.auth import get_current_user
from app.models.token_blacklist import TokenBlacklist
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    TokenResponse,
)
from app.utils.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    new_session,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])
bearer_scheme = HTTPBearer()


@router.post("/login", response_model=TokenResponse)
async def login(data: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == data.email))
    if not user or not verify_password(data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is deactivated",
        )
    sid, sexp = new_session()
    return TokenResponse(
        access_token=create_access_token(user.id, sid, sexp),
        refresh_token=create_refresh_token(user.id, sid, sexp),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
        credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(get_current_user),
):
    payload = decode_token(credentials.credentials)
    sid = payload["sid"]
    expires = datetime.fromtimestamp(payload["sexp"], tz=timezone.utc).replace(tzinfo=None)
    # Serialize logout and refresh for this user on PostgreSQL.
    await db.execute(select(User.id).where(User.id == current_user.id).with_for_update())
    existing = await db.scalar(select(TokenBlacklist).where(TokenBlacklist.jti == sid))
    if not existing:
        db.add(TokenBlacklist(jti=sid, expires_at=expires))
        await db.commit()


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(data: RefreshRequest, db: AsyncSession = Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token",
    )
    try:
        payload = decode_token(data.refresh_token)
        if payload.get("type") != "refresh":
            raise credentials_exception
        user_id = int(payload["sub"])
        jti, sid, sexp = payload["jti"], payload["sid"], int(payload["sexp"])
        expires = datetime.fromtimestamp(sexp, tz=timezone.utc)
        if expires <= datetime.now(timezone.utc):
            raise credentials_exception
    except (JWTError, ValueError, KeyError, TypeError, OverflowError, OSError):
        raise credentials_exception

    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not user or not user.is_active:
        raise credentials_exception

    revoked = set((await db.scalars(
        select(TokenBlacklist.jti).where(TokenBlacklist.jti.in_([jti, sid]))
    )).all())
    if sid in revoked:
        raise credentials_exception
    if jti in revoked:
        # Reuse of an already rotated token invalidates its entire session.
        db.add(TokenBlacklist(jti=sid, expires_at=expires.replace(tzinfo=None)))
        await db.commit()
        raise credentials_exception

    db.add(TokenBlacklist(jti=jti, expires_at=expires.replace(tzinfo=None)))
    await db.commit()
    return TokenResponse(
        access_token=create_access_token(user_id, sid, sexp),
        refresh_token=create_refresh_token(user_id, sid, sexp),
    )
