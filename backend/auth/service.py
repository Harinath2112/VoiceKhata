"""Authentication, OTP challenge lifecycle, shop registration, and session rotation service."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import (
    AuditEvent,
    AuthRateLimitEvent,
    AuthRefreshInflight,
    AuthSession,
    EmployeeInvitation,
    OtpChallenge,
    Shop,
    ShopMembership,
    User,
    utc_now,
)

from .config import AuthConfig
from .otp_provider import OtpDeliveryProvider
from .schemas import (
    AuthSessionOut,
    JoinRequestOtpIn,
    JoinVerifyOtpIn,
    LoginRequestOtpIn,
    LoginVerifyOtpIn,
    OtpRequestOut,
    RegisterRequestOtpIn,
    RegisterVerifyOtpIn,
    ShopSummaryOut,
    UserOut,
)
from .security import (
    compute_otp_digest,
    compute_token_digest,
    create_access_token,
    generate_otp_code,
    generate_refresh_token,
    mask_indian_mobile,
    verify_otp_digest,
)


class AuthServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400, clear_cookie: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.clear_cookie = clear_cookie


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class AuthService:
    """Core authentication and shop-registration service."""

    def __init__(
        self,
        *,
        config: AuthConfig,
        session_factory: sessionmaker[Session],
        otp_provider: OtpDeliveryProvider,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self.config = config
        self.session_factory = session_factory
        self.otp_provider = otp_provider
        self._now = now_fn
        self._worker_id = uuid.uuid4().hex[:16]
        self._refresh_lock = threading.Lock()
        self._inflight_refreshes: set[str] = set()

    def _begin_auth_write_tx(
        self, session: Session, lock_key: str | tuple[str, ...] = ""
    ) -> None:
        dialect_name = session.get_bind().dialect.name
        if dialect_name == "sqlite":
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        elif dialect_name == "postgresql" and lock_key:
            keys = sorted(lock_key) if isinstance(lock_key, tuple) else [lock_key]
            for k in keys:
                if k:
                    session.execute(
                        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
                        {"k": k},
                    )

    def _record_rate_limit_event(
        self,
        session: Session,
        *,
        phone: str,
        client_ip: str,
        event_kind: str,
        now: datetime,
    ) -> None:
        session.add_all(
            [
                AuthRateLimitEvent(
                    scope_type="IP",
                    scope_key=client_ip,
                    event_kind=event_kind,
                    created_at=now,
                ),
                AuthRateLimitEvent(
                    scope_type="PHONE",
                    scope_key=phone,
                    event_kind=event_kind,
                    created_at=now,
                ),
            ]
        )

    def _check_otp_quotas(self, session: Session, *, phone: str, client_ip: str) -> None:
        now = self._now()
        cutoff = now - timedelta(seconds=self.config.otp_rate_limit_window_seconds)
        session.execute(
            delete(AuthRateLimitEvent).where(AuthRateLimitEvent.created_at < cutoff)
        )

        ip_total_cnt = session.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "IP",
                AuthRateLimitEvent.scope_key == client_ip,
                AuthRateLimitEvent.created_at >= cutoff,
            )
        ) or 0
        if ip_total_cnt >= self.config.otp_rate_limit_ip_count * 2:
            raise AuthServiceError(
                "Too many OTP requests from this network. Please try again later.",
                status_code=429,
            )

        ip_issued_cnt = session.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "IP",
                AuthRateLimitEvent.scope_key == client_ip,
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                AuthRateLimitEvent.created_at >= cutoff,
            )
        ) or 0
        if ip_issued_cnt >= self.config.otp_rate_limit_ip_count:
            raise AuthServiceError(
                "Too many OTP requests from this network. Please try again later.",
                status_code=429,
            )

        ph_issued_cnt = session.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == phone,
                AuthRateLimitEvent.event_kind == "OTP_ISSUED",
                AuthRateLimitEvent.created_at >= cutoff,
            )
        ) or 0
        if ph_issued_cnt >= self.config.otp_rate_limit_phone_count:
            raise AuthServiceError(
                "Too many OTP requests for this mobile number. Please wait before retrying.",
                status_code=429,
            )

    def _enforce_resend_cooldown(
        self, session: Session, *, phone: str, purpose: str, client_ip: str = "127.0.0.1"
    ) -> None:
        latest = session.scalar(
            select(OtpChallenge)
            .where(OtpChallenge.phone == phone, OtpChallenge.purpose == purpose)
            .order_by(OtpChallenge.created_at.desc(), OtpChallenge.id.desc())
            .limit(1)
        )
        if latest is not None and latest.used_at is None:
            now = self._now()
            age = (now - _ensure_utc(latest.created_at)).total_seconds()
            if age < self.config.otp_resend_cooldown_seconds:
                self._record_rate_limit_event(
                    session,
                    phone=phone,
                    client_ip=client_ip,
                    event_kind="OTP_COOLDOWN_REJECTED",
                    now=now,
                )
                session.commit()
                wait_s = int(self.config.otp_resend_cooldown_seconds - age) + 1
                raise AuthServiceError(
                    f"Please wait {wait_s} seconds before requesting a new OTP.",
                    status_code=429,
                )

    def _invalidate_previous_challenges(self, session: Session, *, phone: str, purpose: str) -> None:
        now = self._now()
        session.execute(
            update(OtpChallenge)
            .where(
                OtpChallenge.phone == phone,
                OtpChallenge.purpose == purpose,
                OtpChallenge.used_at.is_(None),
            )
            .values(used_at=now)
        )

    def _log_audit(
        self,
        session: Session,
        *,
        action: str,
        entity_type: str,
        entity_id: str,
        shop_id: Optional[int] = None,
        actor_user_id: Optional[int] = None,
        metadata: Optional[dict[str, object]] = None,
    ) -> None:
        session.add(
            AuditEvent(
                shop_id=shop_id,
                actor_user_id=actor_user_id,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                metadata_json=json.dumps(metadata or {}),
            )
        )

    def _build_user_out(self, user: User) -> UserOut:
        return UserOut(
            id=user.id,
            phone=user.phone,
            masked_phone=mask_indian_mobile(user.phone),
            display_name=user.display_name,
            preferred_language=user.preferred_language,
            is_verified=user.is_verified,
            status=user.status,
        )

    def _get_user_shops(self, session: Session, user_id: int) -> list[ShopSummaryOut]:
        rows = session.execute(
            select(Shop, ShopMembership.role)
            .join(ShopMembership, ShopMembership.shop_id == Shop.id)
            .where(
                ShopMembership.user_id == user_id,
                ShopMembership.status == "ACTIVE",
                Shop.status == "ACTIVE",
            )
            .order_by(Shop.id.asc())
        ).all()
        return [
            ShopSummaryOut(
                id=shop.id,
                name=shop.name,
                location=shop.location,
                default_language=shop.default_language,
                timezone=shop.timezone,
                role=role,
                status=shop.status,
            )
            for shop, role in rows
        ]

    def _issue_session(
        self,
        session: Session,
        *,
        user: User,
        active_shop_id: Optional[int],
        family_id: Optional[str] = None,
        parent_session_id: Optional[int] = None,
    ) -> tuple[AuthSessionOut, str]:
        refresh_token = generate_refresh_token()
        refresh_digest = compute_token_digest(secret=self.config.refresh_secret, token=refresh_token)
        now = self._now()
        resolved_family = family_id or uuid.uuid4().hex
        auth_sess = AuthSession(
            user_id=user.id,
            refresh_token_digest=refresh_digest,
            family_id=resolved_family,
            parent_session_id=parent_session_id,
            active_shop_id=active_shop_id,
            shop_context_version=1,
            expires_at=now + timedelta(seconds=self.config.refresh_token_ttl_seconds),
            created_at=now,
            last_used_at=now,
        )
        session.add(auth_sess)
        session.flush()

        access_token = create_access_token(
            secret=self.config.auth_secret,
            user_id=user.id,
            session_id=auth_sess.id,
            active_shop_id=active_shop_id,
            ttl_seconds=self.config.access_token_ttl_seconds,
            issuer=self.config.jwt_issuer,
            audience=self.config.jwt_audience,
            now_ts=int(now.timestamp()),
        )
        shops = self._get_user_shops(session, user.id)
        out = AuthSessionOut(
            access_token=access_token,
            expires_in_seconds=self.config.access_token_ttl_seconds,
            user=self._build_user_out(user),
            shops=shops,
            active_shop_id=active_shop_id,
            shop_context_version=auth_sess.shop_context_version,
        )
        return out, refresh_token

    def request_registration_otp(
        self, payload: RegisterRequestOtpIn, *, client_ip: str = "127.0.0.1"
    ) -> OtpRequestOut:
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_otp_quotas(session, phone=payload.phone, client_ip=client_ip)
            existing_user = session.scalar(select(User).where(User.phone == payload.phone))
            if existing_user is not None:
                self._record_rate_limit_event(
                    session,
                    phone=payload.phone,
                    client_ip=client_ip,
                    event_kind="OTP_COOLDOWN_REJECTED",
                    now=self._now(),
                )
                session.commit()
                raise AuthServiceError(
                    "An account with this mobile number already exists. Please log in instead.",
                    status_code=409,
                )

            self._enforce_resend_cooldown(
                session, phone=payload.phone, purpose="REGISTER", client_ip=client_ip
            )
            self._invalidate_previous_challenges(session, phone=payload.phone, purpose="REGISTER")

            otp = generate_otp_code()
            digest = compute_otp_digest(
                secret=self.config.otp_secret,
                phone=payload.phone,
                purpose="REGISTER",
                otp=otp,
            )
            bound_payload = json.dumps(
                {
                    "shop_name": payload.shop_name,
                    "location": payload.location,
                    "preferred_language": payload.preferred_language,
                    "terms_accepted": payload.terms_accepted,
                }
            )
            now = self._now()
            self._record_rate_limit_event(
                session,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="OTP_ISSUED",
                now=now,
            )
            challenge = OtpChallenge(
                phone=payload.phone,
                otp_digest=digest,
                purpose="REGISTER",
                payload_json=bound_payload,
                expires_at=now + timedelta(seconds=self.config.otp_ttl_seconds),
                failed_attempts=0,
                created_at=now,
            )
            session.add(challenge)
            session.flush()
            challenge_id = challenge.id
            session.commit()

            delivery = self._deliver_otp_safely(
                phone=payload.phone, otp=otp, purpose="REGISTER"
            )

            return OtpRequestOut(
                challenge_id=challenge_id,
                masked_phone=mask_indian_mobile(payload.phone),
                expires_in_seconds=self.config.otp_ttl_seconds,
                resend_cooldown_seconds=self.config.otp_resend_cooldown_seconds,
                is_simulated=delivery.is_simulated,
                message=(
                    "Development mode: simulated OTP generated."
                    if delivery.is_simulated
                    else "OTP sent to your mobile number."
                ),
                dev_otp=None,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _verify_challenge(
        self,
        *,
        challenge_id: int,
        phone: str,
        otp: str,
        purpose: str,
    ) -> OtpChallenge:
        """Verify and atomically consume an OTP challenge, persisting failed attempts."""
        now = self._now()
        session = self.session_factory()
        try:
            challenge = session.get(OtpChallenge, challenge_id)
            if (
                challenge is None
                or challenge.phone != phone
                or challenge.purpose != purpose
            ):
                self._log_audit(
                    session,
                    action="AUTH_FAILURE",
                    entity_type="otp_challenge",
                    entity_id=str(challenge_id),
                    metadata={"purpose": purpose, "reason": "invalid_challenge"},
                )
                session.commit()
                raise AuthServiceError("Invalid or expired OTP challenge.", status_code=400)

            if challenge.used_at is not None:
                raise AuthServiceError("This OTP has already been used. Request a new OTP.", status_code=400)

            if _ensure_utc(challenge.expires_at) <= now:
                raise AuthServiceError("OTP has expired. Please request a new OTP.", status_code=400)

            if challenge.failed_attempts >= self.config.otp_max_attempts:
                raise AuthServiceError(
                    "Maximum OTP attempts exceeded. Please request a new OTP.",
                    status_code=429,
                )

            if not verify_otp_digest(
                secret=self.config.otp_secret,
                phone=phone,
                purpose=purpose,
                otp=otp,
                expected_digest=challenge.otp_digest,
            ):
                challenge.failed_attempts += 1
                self._log_audit(
                    session,
                    action="AUTH_FAILURE",
                    entity_type="otp_challenge",
                    entity_id=str(challenge.id),
                    metadata={"purpose": purpose, "reason": "wrong_otp", "attempts": challenge.failed_attempts},
                )
                session.commit()
                remaining = max(0, self.config.otp_max_attempts - challenge.failed_attempts)
                raise AuthServiceError(
                    f"Incorrect OTP. {remaining} attempt(s) remaining.",
                    status_code=400,
                )

            # Atomic single-use consumption
            res = session.execute(
                update(OtpChallenge)
                .where(
                    OtpChallenge.id == challenge.id,
                    OtpChallenge.used_at.is_(None),
                    OtpChallenge.failed_attempts < self.config.otp_max_attempts,
                )
                .values(used_at=now)
            )
            if res.rowcount != 1:
                session.rollback()
                raise AuthServiceError("OTP already consumed.", status_code=409)

            session.commit()
            session.refresh(challenge)
            return challenge
        finally:
            session.close()

    def verify_registration_otp(
        self, payload: RegisterVerifyOtpIn
    ) -> tuple[AuthSessionOut, str]:
        challenge = self._verify_challenge(
            challenge_id=payload.challenge_id,
            phone=payload.phone,
            otp=payload.otp,
            purpose="REGISTER",
        )
        if not challenge.payload_json:
            raise AuthServiceError("Registration data missing from challenge.", status_code=400)

        reg_data = json.loads(challenge.payload_json)
        if not reg_data.get("terms_accepted"):
            raise AuthServiceError("Terms acknowledgement is required.", status_code=400)

        now = utc_now()
        session = self.session_factory()
        try:
            user = User(
                phone=payload.phone,
                display_name=reg_data["shop_name"],
                preferred_language=reg_data["preferred_language"],
                is_verified=True,
                status="ACTIVE",
                terms_accepted_at=now,
            )
            session.add(user)
            try:
                session.flush()
            except IntegrityError as exc:
                session.rollback()
                raise AuthServiceError(
                    "An account with this mobile number already exists.",
                    status_code=409,
                ) from exc

            shop = Shop(
                name=reg_data["shop_name"],
                location=reg_data["location"],
                default_language=reg_data["preferred_language"],
                timezone="Asia/Kolkata",
                status="ACTIVE",
            )
            session.add(shop)
            session.flush()

            membership = ShopMembership(
                shop_id=shop.id,
                user_id=user.id,
                role="OWNER",
                status="ACTIVE",
            )
            session.add(membership)
            session.flush()

            out, refresh_token = self._issue_session(
                session, user=user, active_shop_id=shop.id
            )
            self._log_audit(
                session,
                action="REGISTRATION_SUCCESS",
                entity_type="shop",
                entity_id=str(shop.id),
                shop_id=shop.id,
                actor_user_id=user.id,
                metadata={"role": "OWNER", "language": shop.default_language},
            )
            session.commit()
            return out, refresh_token
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def request_login_otp(
        self, payload: LoginRequestOtpIn, *, client_ip: str = "127.0.0.1"
    ) -> OtpRequestOut:
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_otp_quotas(session, phone=payload.phone, client_ip=client_ip)
            now = self._now()
            user = session.scalar(select(User).where(User.phone == payload.phone))
            # Prevent public account enumeration: return uniform shape if user doesn't exist
            if user is None or user.status != "ACTIVE":
                self._record_rate_limit_event(
                    session,
                    phone=payload.phone,
                    client_ip=client_ip,
                    event_kind="OTP_ISSUED",
                    now=now,
                )
                session.commit()
                return OtpRequestOut(
                    challenge_id=0,
                    masked_phone=mask_indian_mobile(payload.phone),
                    expires_in_seconds=self.config.otp_ttl_seconds,
                    resend_cooldown_seconds=self.config.otp_resend_cooldown_seconds,
                    is_simulated=self.config.allow_simulated_otp,
                    message="If an active account exists for this number, an OTP has been sent.",
                    dev_otp=None,
                )

            self._enforce_resend_cooldown(
                session, phone=payload.phone, purpose="LOGIN", client_ip=client_ip
            )
            self._invalidate_previous_challenges(session, phone=payload.phone, purpose="LOGIN")

            otp = generate_otp_code()
            digest = compute_otp_digest(
                secret=self.config.otp_secret,
                phone=payload.phone,
                purpose="LOGIN",
                otp=otp,
            )
            self._record_rate_limit_event(
                session,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="OTP_ISSUED",
                now=now,
            )
            challenge = OtpChallenge(
                phone=payload.phone,
                otp_digest=digest,
                purpose="LOGIN",
                expires_at=now + timedelta(seconds=self.config.otp_ttl_seconds),
                failed_attempts=0,
                created_at=now,
            )
            session.add(challenge)
            session.flush()
            challenge_id = challenge.id
            session.commit()

            delivery = self._deliver_otp_safely(phone=payload.phone, otp=otp, purpose="LOGIN")

            return OtpRequestOut(
                challenge_id=challenge_id,
                masked_phone=mask_indian_mobile(payload.phone),
                expires_in_seconds=self.config.otp_ttl_seconds,
                resend_cooldown_seconds=self.config.otp_resend_cooldown_seconds,
                is_simulated=delivery.is_simulated,
                message="If an active account exists for this number, an OTP has been sent.",
                dev_otp=None,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def verify_login_otp(self, payload: LoginVerifyOtpIn) -> tuple[AuthSessionOut, str]:
        if payload.challenge_id == 0:
            raise AuthServiceError("Invalid or expired OTP challenge.", status_code=400)

        self._verify_challenge(
            challenge_id=payload.challenge_id,
            phone=payload.phone,
            otp=payload.otp,
            purpose="LOGIN",
        )

        session = self.session_factory()
        try:
            user = session.scalar(select(User).where(User.phone == payload.phone))
            if user is None or user.status != "ACTIVE" or not user.is_verified:
                raise AuthServiceError("Account is unavailable or disabled.", status_code=403)

            shops = self._get_user_shops(session, user.id)
            active_shop_id = shops[0].id if len(shops) == 1 else None
            out, refresh_token = self._issue_session(
                session, user=user, active_shop_id=active_shop_id
            )
            self._log_audit(
                session,
                action="LOGIN_SUCCESS",
                entity_type="user",
                entity_id=str(user.id),
                shop_id=active_shop_id,
                actor_user_id=user.id,
            )
            session.commit()
            return out, refresh_token
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def request_join_otp(
        self, payload: JoinRequestOtpIn, *, client_ip: str = "127.0.0.1"
    ) -> OtpRequestOut:
        now = self._now()
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_otp_quotas(session, phone=payload.phone, client_ip=client_ip)
            pending_inv = session.scalar(
                select(EmployeeInvitation)
                .where(
                    EmployeeInvitation.invited_phone == payload.phone,
                    EmployeeInvitation.status == "PENDING",
                    EmployeeInvitation.expires_at > now,
                )
                .order_by(EmployeeInvitation.created_at.desc(), EmployeeInvitation.id.desc())
                .limit(1)
            )
            if pending_inv is None:
                self._record_rate_limit_event(
                    session,
                    phone=payload.phone,
                    client_ip=client_ip,
                    event_kind="OTP_COOLDOWN_REJECTED",
                    now=now,
                )
                session.commit()
                raise AuthServiceError(
                    "No active shop invitation found for this mobile number.",
                    status_code=404,
                )

            self._enforce_resend_cooldown(
                session, phone=payload.phone, purpose="JOIN_INVITE", client_ip=client_ip
            )
            self._invalidate_previous_challenges(session, phone=payload.phone, purpose="JOIN_INVITE")

            otp = generate_otp_code()
            digest = compute_otp_digest(
                secret=self.config.otp_secret,
                phone=payload.phone,
                purpose="JOIN_INVITE",
                otp=otp,
            )
            self._record_rate_limit_event(
                session,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="OTP_ISSUED",
                now=now,
            )
            challenge = OtpChallenge(
                phone=payload.phone,
                otp_digest=digest,
                purpose="JOIN_INVITE",
                payload_json=None,
                expires_at=now + timedelta(seconds=self.config.otp_ttl_seconds),
                failed_attempts=0,
                created_at=now,
            )
            session.add(challenge)
            session.flush()
            challenge_id = challenge.id
            session.commit()

            delivery = self._deliver_otp_safely(
                phone=payload.phone, otp=otp, purpose="JOIN_INVITE"
            )

            return OtpRequestOut(
                challenge_id=challenge_id,
                masked_phone=mask_indian_mobile(payload.phone),
                expires_in_seconds=self.config.otp_ttl_seconds,
                resend_cooldown_seconds=self.config.otp_resend_cooldown_seconds,
                is_simulated=delivery.is_simulated,
                message=(
                    "Development mode: simulated OTP generated."
                    if delivery.is_simulated
                    else "OTP sent to your mobile number."
                ),
                dev_otp=None,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def verify_join_otp(self, payload: JoinVerifyOtpIn) -> tuple[AuthSessionOut, str]:
        self._verify_challenge(
            challenge_id=payload.challenge_id,
            phone=payload.phone,
            otp=payload.otp,
            purpose="JOIN_INVITE",
        )
        now = self._now()
        session = self.session_factory()
        try:
            pending_inv = session.scalar(
                select(EmployeeInvitation)
                .where(
                    EmployeeInvitation.invited_phone == payload.phone,
                    EmployeeInvitation.status == "PENDING",
                    EmployeeInvitation.expires_at > now,
                )
                .order_by(EmployeeInvitation.created_at.desc(), EmployeeInvitation.id.desc())
                .limit(1)
            )
            if pending_inv is None:
                raise AuthServiceError(
                    "No active shop invitation found for this mobile number.",
                    status_code=404,
                )

            user = session.scalar(select(User).where(User.phone == payload.phone))
            if user is None:
                user = User(
                    phone=payload.phone,
                    display_name=pending_inv.employee_name,
                    preferred_language="en-IN",
                    is_verified=True,
                    status="ACTIVE",
                    created_at=now,
                    updated_at=now,
                )
                session.add(user)
                try:
                    session.flush()
                except IntegrityError:
                    session.rollback()
                    user = session.scalar(select(User).where(User.phone == payload.phone))
                    if user is None:
                        raise
            elif user.status != "ACTIVE":
                raise AuthServiceError("Account is disabled.", status_code=403)
            elif not user.is_verified:
                user.is_verified = True
                user.updated_at = now

            shops = self._get_user_shops(session, user.id)
            active_shop_id = shops[0].id if len(shops) == 1 else None
            out, refresh_token = self._issue_session(
                session, user=user, active_shop_id=active_shop_id
            )
            self._log_audit(
                session,
                action="JOIN_OTP_VERIFIED",
                entity_type="user",
                entity_id=str(user.id),
                shop_id=active_shop_id,
                actor_user_id=user.id,
            )
            session.commit()
            return out, refresh_token
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _deliver_otp_safely(self, *, phone: str, otp: str, purpose: str):
        try:
            delivery = self.otp_provider.send_otp(phone=phone, otp=otp, purpose=purpose)
        except Exception as exc:
            raise AuthServiceError(
                "Unable to deliver OTP right now. Please try again shortly.",
                status_code=503,
            ) from exc
        if not getattr(delivery, "delivered", False):
            raise AuthServiceError(
                "Unable to confirm OTP delivery right now. Please try again shortly.",
                status_code=503,
            )
        return delivery

    def _acquire_refresh_inflight(self, digest: str, now: datetime) -> str:
        lease_owner = f"{self._worker_id}:{uuid.uuid4().hex[:8]}"
        lock_sess = self.session_factory()
        try:
            existing_ro = lock_sess.get(AuthRefreshInflight, digest)
            if existing_ro is not None and _ensure_utc(existing_ro.expires_at) > now:
                raise AuthServiceError(
                    "Concurrent session refresh rejected.",
                    status_code=409,
                    clear_cookie=False,
                )
            self._begin_auth_write_tx(lock_sess, f"refresh:{digest}")
            lock_sess.execute(
                delete(AuthRefreshInflight)
                .where(AuthRefreshInflight.expires_at <= now)
                .execution_options(synchronize_session=False)
            )
            lock_sess.expunge_all()
            existing = lock_sess.get(AuthRefreshInflight, digest)
            if existing is not None:
                lock_sess.rollback()
                raise AuthServiceError(
                    "Concurrent session refresh rejected.",
                    status_code=409,
                    clear_cookie=False,
                )
            lock_sess.add(
                AuthRefreshInflight(
                    token_digest=digest,
                    worker_id=lease_owner,
                    expires_at=now + timedelta(seconds=15),
                )
            )
            lock_sess.commit()
            return lease_owner
        except IntegrityError as exc:
            lock_sess.rollback()
            raise AuthServiceError(
                "Concurrent session refresh rejected.",
                status_code=409,
                clear_cookie=False,
            ) from exc
        finally:
            lock_sess.close()

    def _release_refresh_inflight(self, digest: str, lease_owner: str) -> None:
        lock_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(lock_sess, f"refresh:{digest}")
            lock_sess.execute(
                delete(AuthRefreshInflight).where(
                    AuthRefreshInflight.token_digest == digest,
                    AuthRefreshInflight.worker_id == lease_owner,
                )
            )
            lock_sess.commit()
        except Exception:
            lock_sess.rollback()
        finally:
            lock_sess.close()

    def refresh_session(self, raw_refresh_token: str) -> tuple[AuthSessionOut, str]:
        if not raw_refresh_token:
            raise AuthServiceError("Missing refresh session.", status_code=401)

        digest = compute_token_digest(secret=self.config.refresh_secret, token=raw_refresh_token)
        now = self._now()
        lease_owner = ""
        with self._refresh_lock:
            if digest in self._inflight_refreshes:
                raise AuthServiceError(
                    "Concurrent session refresh rejected.",
                    status_code=409,
                    clear_cookie=False,
                )
            lease_owner = self._acquire_refresh_inflight(digest, now)
            self._inflight_refreshes.add(digest)
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            stmt = select(AuthSession).where(AuthSession.refresh_token_digest == digest)
            if dialect_name == "postgresql":
                stmt = stmt.with_for_update()
            inflight_stmt = select(AuthRefreshInflight).where(AuthRefreshInflight.token_digest == digest)
            if dialect_name == "postgresql":
                inflight_stmt = inflight_stmt.with_for_update()
            inflight = session.scalar(inflight_stmt)
            if inflight is None or inflight.worker_id != lease_owner:
                raise AuthServiceError(
                    "Concurrent session refresh rejected.",
                    status_code=409,
                    clear_cookie=False,
                )
            auth_sess = session.scalar(stmt)
            if auth_sess is None:
                raise AuthServiceError("Invalid refresh session.", status_code=401, clear_cookie=True)

            if auth_sess.revoked_at is not None:
                # Scoped replay detection: revoke ONLY this session family (preserving other devices)
                session.execute(
                    update(AuthSession)
                    .where(
                        AuthSession.family_id == auth_sess.family_id,
                        AuthSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                self._log_audit(
                    session,
                    action="SESSION_REPLAY_DETECTED",
                    entity_type="auth_session",
                    entity_id=str(auth_sess.id),
                    actor_user_id=auth_sess.user_id,
                    metadata={"family_id": auth_sess.family_id},
                )
                session.commit()
                raise AuthServiceError(
                    "Session family invalidated due to token reuse.",
                    status_code=401,
                    clear_cookie=True,
                )

            if _ensure_utc(auth_sess.expires_at) <= now:
                raise AuthServiceError("Session expired. Please log in again.", status_code=401, clear_cookie=True)

            user = session.get(User, auth_sess.user_id)
            if user is None or user.status != "ACTIVE":
                raise AuthServiceError("Account is disabled.", status_code=403, clear_cookie=True)

            # Atomic compare-and-swap rotation
            res = session.execute(
                update(AuthSession)
                .where(AuthSession.id == auth_sess.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now, last_used_at=now)
            )
            if res.rowcount != 1:
                session.rollback()
                # Do NOT clear_cookie here so the winning concurrent request's cookie stays intact
                raise AuthServiceError(
                    "Concurrent session refresh rejected.",
                    status_code=409,
                    clear_cookie=False,
                )

            shops = self._get_user_shops(session, user.id)
            valid_shop_ids = {s.id for s in shops}
            active_shop_id = (
                auth_sess.active_shop_id
                if auth_sess.active_shop_id in valid_shop_ids
                else (shops[0].id if len(shops) == 1 else None)
            )
            out, new_refresh = self._issue_session(
                session,
                user=user,
                active_shop_id=active_shop_id,
                family_id=auth_sess.family_id,
                parent_session_id=auth_sess.id,
            )
            self._log_audit(
                session,
                action="SESSION_REFRESH",
                entity_type="auth_session",
                entity_id=str(auth_sess.id),
                shop_id=active_shop_id,
                actor_user_id=user.id,
            )
            session.commit()
            return out, new_refresh
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
            if lease_owner:
                self._release_refresh_inflight(digest, lease_owner)
            with self._refresh_lock:
                self._inflight_refreshes.discard(digest)

    def logout(self, raw_refresh_token: Optional[str]) -> None:
        if not raw_refresh_token:
            return
        digest = compute_token_digest(secret=self.config.refresh_secret, token=raw_refresh_token)
        now = self._now()
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            stmt = select(AuthSession).where(AuthSession.refresh_token_digest == digest)
            if dialect_name == "postgresql":
                stmt = stmt.with_for_update()
            auth_sess = session.scalar(stmt)
            if auth_sess is not None:
                res = session.execute(
                    update(AuthSession)
                    .where(
                        AuthSession.family_id == auth_sess.family_id,
                        AuthSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                if res.rowcount > 0:
                    self._log_audit(
                        session,
                        action="LOGOUT",
                        entity_type="auth_session",
                        entity_id=str(auth_sess.id),
                        shop_id=auth_sess.active_shop_id,
                        actor_user_id=auth_sess.user_id,
                    )
                    session.commit()
        finally:
            session.close()

    def get_me(self, *, user_id: int) -> tuple[UserOut, list[ShopSummaryOut]]:
        session = self.session_factory()
        try:
            user = session.get(User, user_id)
            if user is None or user.status != "ACTIVE":
                raise AuthServiceError("User not found or disabled.", status_code=401)
            return self._build_user_out(user), self._get_user_shops(session, user.id)
        finally:
            session.close()

    def select_shop(
        self, *, user_id: int, session_id: int, shop_id: int
    ) -> AuthSessionOut:
        session = self.session_factory()
        try:
            dialect_name = session.get_bind().dialect.name
            if dialect_name == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")

            sess_stmt = select(AuthSession).where(AuthSession.id == session_id)
            if dialect_name == "postgresql":
                sess_stmt = sess_stmt.with_for_update()
            auth_sess = session.scalar(sess_stmt)
            if auth_sess is None or auth_sess.revoked_at is not None or auth_sess.user_id != user_id:
                raise AuthServiceError("Session has been revoked.", status_code=401)

            user = session.get(User, user_id)
            if user is None or user.status != "ACTIVE":
                raise AuthServiceError("User not found or disabled.", status_code=401)

            membership = session.scalar(
                select(ShopMembership).where(
                    ShopMembership.user_id == user_id,
                    ShopMembership.shop_id == shop_id,
                    ShopMembership.status == "ACTIVE",
                )
            )
            if membership is None:
                raise AuthServiceError("You do not have active access to this shop.", status_code=403)

            shop = session.get(Shop, shop_id)
            if shop is None or shop.status != "ACTIVE":
                raise AuthServiceError("Shop is inactive or unavailable.", status_code=403)

            auth_sess.active_shop_id = shop_id
            auth_sess.shop_context_version = (auth_sess.shop_context_version or 1) + 1
            auth_sess.last_used_at = utc_now()

            access_token = create_access_token(
                secret=self.config.auth_secret,
                user_id=user.id,
                session_id=auth_sess.id,
                active_shop_id=shop_id,
                ttl_seconds=self.config.access_token_ttl_seconds,
                issuer=self.config.jwt_issuer,
                audience=self.config.jwt_audience,
            )
            shops = self._get_user_shops(session, user.id)
            self._log_audit(
                session,
                action="SHOP_SELECTED",
                entity_type="shop",
                entity_id=str(shop_id),
                shop_id=shop_id,
                actor_user_id=user.id,
            )
            session.commit()
            return AuthSessionOut(
                access_token=access_token,
                expires_in_seconds=self.config.access_token_ttl_seconds,
                user=self._build_user_out(user),
                shops=shops,
                active_shop_id=shop_id,
                shop_context_version=auth_sess.shop_context_version,
            )
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
