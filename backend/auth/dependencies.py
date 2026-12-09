"""FastAPI authentication, session validation, and CSRF Origin dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from typing import Optional
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import AuthSession, User, utc_now

from .config import AuthConfig
from .security import TokenValidationError, decode_access_token


@dataclass(frozen=True)
class AuthContext:
    user_id: int
    session_id: int
    active_shop_id: Optional[int]


def _extract_origin(request: Request) -> Optional[str]:
    origin = request.headers.get("origin")
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("referer")
    if referer:
        parts = urlsplit(referer)
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return None


def make_origin_csrf_dependency(config: AuthConfig):
    """Enforce strict Origin/Referer validation on cookie-authenticated endpoints."""

    def _verify_origin(request: Request) -> None:
        origin = _extract_origin(request)
        if origin is None:
            # Allow non-browser / test client calls only in dev/test when no Origin header is sent
            if config.env == "production":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Origin header required for cookie-authenticated request.",
                )
            return
        allowed = {o.rstrip("/") for o in config.allowed_origins}
        if origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin request rejected by CSRF policy.",
            )

    return _verify_origin


def make_current_auth_dependency(
    *,
    config: AuthConfig,
    session_factory: sessionmaker[Session],
):
    """Build reusable dependency that validates JWT, session revocation, and user status."""

    def _get_current_auth(
        authorization: Optional[str] = Header(default=None),
    ) -> AuthContext:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
        token = authorization[7:].strip()
        try:
            payload = decode_access_token(
                token=token,
                secret=config.auth_secret,
                issuer=config.jwt_issuer,
                audience=config.jwt_audience,
            )
        except TokenValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from exc

        user_id = int(payload["sub"])
        session_id = int(payload["sid"])
        active_shop_id = payload.get("shop_id")

        session = session_factory()
        try:
            auth_sess = session.get(AuthSession, session_id)
            now = utc_now()
            if (
                auth_sess is None
                or auth_sess.user_id != user_id
                or auth_sess.revoked_at is not None
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Session is invalid or has been revoked.",
                )
            exp = auth_sess.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp <= now:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Session has expired.",
                )
            user = session.get(User, user_id)
            if user is None or user.status != "ACTIVE" or not user.is_verified:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account is disabled or unverified.",
                )
            return AuthContext(
                user_id=user_id,
                session_id=session_id,
                active_shop_id=int(active_shop_id) if active_shop_id is not None else None,
            )
        finally:
            session.close()

    return _get_current_auth
