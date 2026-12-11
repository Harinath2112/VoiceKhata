"""FastAPI authentication, session validation, and CSRF Origin dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from typing import Optional
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import AuthSession, Shop, ShopMembership, User, utc_now

from .config import AuthConfig
from .security import TokenValidationError, decode_access_token


@dataclass(frozen=True)
class AuthContext:
    user_id: int
    session_id: int
    active_shop_id: Optional[int]


@dataclass(frozen=True)
class ShopContext:
    """Server-verified active shop context derived from persisted session & membership."""

    user_id: int
    session_id: int
    shop_id: int
    shop_name: str
    shop_location: str
    default_language: str
    timezone: str
    role: str
    shop_context_version: int


def is_user_credential_active(user: Optional[User]) -> bool:
    """Return True if user is ACTIVE and holds either a verified phone or a password credential."""
    if user is None or user.status != "ACTIVE":
        return False
    return bool(user.phone_verified or user.is_verified or user.password_hash)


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
            if not is_user_credential_active(user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account is disabled or unverified.",
                )
            if auth_sess.credential_version != user.credential_version:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Session invalidated by credential change.",
                )
            return AuthContext(
                user_id=user_id,
                session_id=session_id,
                active_shop_id=auth_sess.active_shop_id,
            )
        finally:
            session.close()

    return _get_current_auth


def make_current_shop_dependency(
    *,
    config: AuthConfig,
    session_factory: sessionmaker[Session],
    require_context_headers: bool = False,
):
    """Derive active shop solely from server-side session state, membership, and shop status."""

    def _get_current_shop(
        authorization: Optional[str] = Header(default=None),
        x_shop_id: Optional[str] = Header(default=None, alias="X-Shop-Id"),
        x_shop_context_version: Optional[str] = Header(
            default=None, alias="X-Shop-Context-Version"
        ),
    ) -> ShopContext:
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
            if not is_user_credential_active(user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account is disabled or unverified.",
                )
            if auth_sess.credential_version != user.credential_version:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Session invalidated by credential change.",
                )
            shop_id = auth_sess.active_shop_id
            if shop_id is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="No active shop selected for this session.",
                )
            shop = session.get(Shop, shop_id)
            if shop is None or shop.status != "ACTIVE":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Active shop is inactive or unavailable.",
                )
            membership = session.scalar(
                select(ShopMembership).where(
                    ShopMembership.user_id == user_id,
                    ShopMembership.shop_id == shop_id,
                    ShopMembership.status == "ACTIVE",
                )
            )
            if membership is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not have active access to this shop.",
                )
            current_scv = auth_sess.shop_context_version or 1
            if require_context_headers and (x_shop_id is None or x_shop_context_version is None):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="X-Shop-Id and X-Shop-Context-Version headers are required for mutations.",
                )
            if x_shop_id is not None:
                try:
                    expected_shop = int(x_shop_id)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid X-Shop-Id header.",
                    ) from exc
                if expected_shop != shop.id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Stale shop context: active shop has changed. Please refresh.",
                    )
            if x_shop_context_version is not None:
                try:
                    expected_scv = int(x_shop_context_version)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Invalid X-Shop-Context-Version header.",
                    ) from exc
                if expected_scv != current_scv:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Stale shop context version: please refresh.",
                    )
            return ShopContext(
                user_id=user_id,
                session_id=session_id,
                shop_id=shop.id,
                shop_name=shop.name,
                shop_location=shop.location,
                default_language=shop.default_language,
                timezone=shop.timezone,
                role=membership.role,
                shop_context_version=current_scv,
            )
        finally:
            session.close()

    return _get_current_shop
