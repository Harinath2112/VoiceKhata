"""Authentication, OTP challenge lifecycle, shop registration, and session rotation service."""

from __future__ import annotations

import hmac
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
    AuthRecoveryCode,
    AuthRefreshInflight,
    AuthRegistrationGrant,
    AuthSession,
    EmployeeInvitation,
    OtpChallenge,
    Shop,
    ShopMembership,
    User,
    utc_now,
)

from .config import AuthConfig
from .dependencies import AuthContext, is_user_credential_active
from .otp_provider import OtpDeliveryProvider
from .passwords import (
    PasswordBusyError,
    PasswordPolicyError,
    compute_invite_secret_digest,
    compute_recovery_code_digest,
    compute_registration_grant_digest,
    generate_high_entropy_secret,
    generate_recovery_codes,
    hash_password,
    verify_dummy_password,
    verify_password,
)
from .schemas import (
    AuthSessionOut,
    JoinRequestOtpIn,
    JoinVerifyOtpIn,
    LoginRequestOtpIn,
    LoginVerifyOtpIn,
    OtpRequestOut,
    PasswordChangeIn,
    PasswordEnrollIn,
    PasswordJoinIn,
    PasswordLoginIn,
    PasswordRecoverIn,
    PasswordRegisterIn,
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
            phone_verified=user.phone_verified,
            has_password=bool(user.password_hash),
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
            credential_version=user.credential_version,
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
                phone_verified=True,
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
                    phone_verified=True,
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
            elif not user.is_verified or not user.phone_verified:
                user.is_verified = True
                user.phone_verified = True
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
            if not is_user_credential_active(user):
                raise AuthServiceError("Account is disabled.", status_code=403, clear_cookie=True)
            if auth_sess.credential_version != user.credential_version:
                raise AuthServiceError("Session invalidated by credential change.", status_code=401, clear_cookie=True)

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

    def _check_password_rate_limit(
        self,
        session: Session,
        *,
        phone: str,
        client_ip: str,
        event_kind: str,
        now: datetime,
    ) -> None:
        prune_before = now - timedelta(hours=24)
        session.execute(
            delete(AuthRateLimitEvent).where(AuthRateLimitEvent.created_at < prune_before)
        )
        cutoff = now - timedelta(seconds=self.config.password_login_rate_limit_window_seconds)
        ip_cnt = session.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "IP",
                AuthRateLimitEvent.scope_key == client_ip,
                AuthRateLimitEvent.event_kind == event_kind,
                AuthRateLimitEvent.created_at >= cutoff,
            )
        ) or 0
        if ip_cnt >= self.config.password_login_rate_limit_ip_count:
            raise AuthServiceError(
                "Too many authentication attempts from this network. Please wait before retrying.",
                status_code=429,
            )
        ph_cnt = session.scalar(
            select(func.count(AuthRateLimitEvent.id)).where(
                AuthRateLimitEvent.scope_type == "PHONE",
                AuthRateLimitEvent.scope_key == phone,
                AuthRateLimitEvent.event_kind == event_kind,
                AuthRateLimitEvent.created_at >= cutoff,
            )
        ) or 0
        if ph_cnt >= self.config.password_login_rate_limit_account_count:
            raise AuthServiceError(
                "Too many authentication attempts for this account. Please wait before retrying.",
                status_code=429,
            )
        self._record_rate_limit_event(
            session, phone=phone, client_ip=client_ip, event_kind=event_kind, now=now
        )

    def _run_password_hash(self, password: str) -> str:
        try:
            return hash_password(
                password,
                n=self.config.password_scrypt_n,
                r=self.config.password_scrypt_r,
                p=self.config.password_scrypt_p,
            )
        except PasswordBusyError as exc:
            raise AuthServiceError(str(exc), status_code=503) from exc

    def _run_password_verify(self, password: str, encoded_hash: Optional[str]) -> bool:
        try:
            if encoded_hash:
                return verify_password(
                    password,
                    encoded_hash,
                    min_n=self.config.password_scrypt_n,
                    min_r=self.config.password_scrypt_r,
                    min_p=self.config.password_scrypt_p,
                )
            verify_dummy_password(
                password,
                n=self.config.password_scrypt_n,
                r=self.config.password_scrypt_r,
                p=self.config.password_scrypt_p,
            )
            return False
        except PasswordBusyError as exc:
            raise AuthServiceError(str(exc), status_code=503) from exc

    def issue_registration_grant(
        self,
        *,
        phone: str,
        ttl_hours: int = 24,
        issued_by: str = "operator-cli",
    ) -> tuple[str, datetime]:
        """Issue a single-use, expiring, phone-bound registration grant (operator-only)."""
        from .security import normalize_indian_mobile

        norm_phone = normalize_indian_mobile(phone)
        now = self._now()
        expires_at = now + timedelta(hours=ttl_hours)
        raw_code = generate_high_entropy_secret()
        digest = compute_registration_grant_digest(
            secret=self.config.auth_secret, phone=norm_phone, grant_code=raw_code
        )
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"phone:{norm_phone}",))
            session.add(
                AuthRegistrationGrant(
                    bound_phone=norm_phone,
                    grant_digest=digest,
                    issued_by=issued_by,
                    expires_at=expires_at,
                    created_at=now,
                )
            )
            self._log_audit(
                session,
                action="REGISTRATION_GRANT_ISSUED",
                entity_type="auth_registration_grant",
                entity_id=mask_indian_mobile(norm_phone),
                metadata={"issued_by": issued_by},
            )
            session.commit()
            return raw_code, expires_at
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def revoke_registration_grants(self, *, phone: str) -> int:
        from .security import normalize_indian_mobile

        norm_phone = normalize_indian_mobile(phone)
        now = self._now()
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"phone:{norm_phone}",))
            res = session.execute(
                update(AuthRegistrationGrant)
                .where(
                    AuthRegistrationGrant.bound_phone == norm_phone,
                    AuthRegistrationGrant.consumed_at.is_(None),
                    AuthRegistrationGrant.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            session.commit()
            return int(res.rowcount or 0)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def register_with_password(
        self, payload: PasswordRegisterIn, *, client_ip: str = "127.0.0.1"
    ) -> tuple[AuthSessionOut, str]:
        if self.config.auth_mode not in {"password", "password_and_otp"}:
            raise AuthServiceError("Password registration is disabled.", status_code=403)
        from .passwords import validate_password_policy

        try:
            norm_pw = validate_password_policy(
                payload.password,
                payload.confirm_password,
                phone=payload.phone,
                shop_name=payload.shop_name,
            )
        except PasswordPolicyError as exc:
            raise AuthServiceError(f"{exc.code}: {exc.message}", status_code=400) from exc

        now = self._now()
        # Step 1: Durable rate limit & non-consuming pre-validation BEFORE expensive scrypt hashing
        pre_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(pre_sess, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_password_rate_limit(
                pre_sess,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="PASSWORD_REGISTER_ATTEMPT",
                now=now,
            )
            pre_sess.commit()
        except Exception:
            pre_sess.rollback()
            raise
        finally:
            pre_sess.close()

        ro_sess = self.session_factory()
        try:
            existing_ro = ro_sess.scalar(select(User).where(User.phone == payload.phone))
            if existing_ro is not None:
                raise AuthServiceError(
                    "An account with this mobile number already exists. Please log in instead.",
                    status_code=409,
                )
            if self.config.restricted_registration:
                grant_digest = compute_registration_grant_digest(
                    secret=self.config.auth_secret,
                    phone=payload.phone,
                    grant_code=payload.registration_code,
                )
                grant_ro = ro_sess.scalar(
                    select(AuthRegistrationGrant).where(
                        AuthRegistrationGrant.grant_digest == grant_digest,
                        AuthRegistrationGrant.bound_phone == payload.phone,
                    )
                )
                if (
                    grant_ro is None
                    or grant_ro.revoked_at is not None
                    or grant_ro.consumed_at is not None
                    or _ensure_utc(grant_ro.expires_at) <= now
                ):
                    raise AuthServiceError(
                        "Invalid, expired, or already-used registration code.",
                        status_code=403,
                    )
        finally:
            ro_sess.close()

        # Step 2: Bounded scrypt hashing outside database write locks
        pw_hash = self._run_password_hash(norm_pw)

        # Step 3: Reacquire lock & revalidate all state with a fresh timestamp before atomic commit
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"phone:{payload.phone}",))
            now_commit = self._now()
            existing = session.scalar(select(User).where(User.phone == payload.phone))
            if existing is not None:
                session.rollback()
                raise AuthServiceError(
                    "An account with this mobile number already exists. Please log in instead.",
                    status_code=409,
                )

            if self.config.restricted_registration:
                grant_digest = compute_registration_grant_digest(
                    secret=self.config.auth_secret,
                    phone=payload.phone,
                    grant_code=payload.registration_code,
                )
                grant_stmt = select(AuthRegistrationGrant).where(
                    AuthRegistrationGrant.grant_digest == grant_digest,
                    AuthRegistrationGrant.bound_phone == payload.phone,
                )
                if session.get_bind().dialect.name == "postgresql":
                    grant_stmt = grant_stmt.with_for_update()
                grant = session.scalar(grant_stmt)
                if (
                    grant is None
                    or grant.revoked_at is not None
                    or grant.consumed_at is not None
                    or _ensure_utc(grant.expires_at) <= now_commit
                ):
                    session.rollback()
                    raise AuthServiceError(
                        "Invalid, expired, or already-used registration code.",
                        status_code=403,
                    )
            else:
                grant = None

            owner_display_name = (
                f"{payload.shop_name} Owner"
                if len(payload.shop_name) + 6 <= 120
                else payload.shop_name[:120]
            )
            user = User(
                phone=payload.phone,
                display_name=owner_display_name,
                preferred_language=payload.preferred_language,
                is_verified=False,
                phone_verified=False,
                password_hash=pw_hash,
                password_algo="vk-scrypt-v1",
                password_updated_at=now_commit,
                credential_version=1,
                status="ACTIVE",
                terms_accepted_at=now_commit,
                created_at=now_commit,
                updated_at=now_commit,
            )
            session.add(user)
            session.flush()

            if grant is not None:
                grant.consumed_at = now_commit
                grant.consumed_by_user_id = user.id

            shop = Shop(
                name=payload.shop_name,
                location=payload.location,
                default_language=payload.preferred_language,
                timezone="Asia/Kolkata",
                status="ACTIVE",
                auto_reminders_enabled=False,
                reminder_time_local="09:00",
                reminder_sms_enabled=True,
                reminder_whatsapp_enabled=False,
                created_at=now_commit,
                updated_at=now_commit,
            )
            session.add(shop)
            session.flush()

            session.add(
                ShopMembership(
                    shop_id=shop.id,
                    user_id=user.id,
                    role="OWNER",
                    status="ACTIVE",
                    created_at=now_commit,
                    updated_at=now_commit,
                )
            )
            out, refresh_token = self._issue_session(session, user=user, active_shop_id=shop.id)
            self._log_audit(
                session,
                action="REGISTER_PASSWORD",
                entity_type="user",
                entity_id=str(user.id),
                shop_id=shop.id,
                actor_user_id=user.id,
            )
            session.commit()
            return out, refresh_token
        except IntegrityError as exc:
            session.rollback()
            raise AuthServiceError("Registration could not be completed. Please try again.", status_code=409) from exc
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def login_with_password(
        self, payload: PasswordLoginIn, *, client_ip: str = "127.0.0.1"
    ) -> tuple[AuthSessionOut, str]:
        if self.config.auth_mode not in {"password", "password_and_otp"}:
            raise AuthServiceError("Password login is disabled.", status_code=403)
        now = self._now()
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_password_rate_limit(
                session,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="PASSWORD_LOGIN_ATTEMPT",
                now=now,
            )
            user_ro = session.scalar(select(User).where(User.phone == payload.phone))
            snapshot_hash = user_ro.password_hash if user_ro is not None else None
            snapshot_ver = user_ro.credential_version if user_ro is not None else None
            snapshot_active = user_ro is not None and user_ro.status == "ACTIVE"
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        pw_ok = self._run_password_verify(payload.password, snapshot_hash)
        if not pw_ok or not snapshot_active or snapshot_hash is None:
            raise AuthServiceError("Invalid mobile number or password.", status_code=401)

        tx_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(tx_sess, (f"phone:{payload.phone}",))
            user_stmt = select(User).where(User.phone == payload.phone)
            if tx_sess.get_bind().dialect.name == "postgresql":
                user_stmt = user_stmt.with_for_update()
            user = tx_sess.scalar(user_stmt)
            if (
                user is None
                or user.status != "ACTIVE"
                or user.password_hash != snapshot_hash
                or user.credential_version != snapshot_ver
            ):
                tx_sess.rollback()
                raise AuthServiceError("Invalid mobile number or password.", status_code=401)

            shops = self._get_user_shops(tx_sess, user.id)
            active_shop_id = shops[0].id if len(shops) == 1 else None
            out, refresh_token = self._issue_session(
                tx_sess, user=user, active_shop_id=active_shop_id
            )
            self._log_audit(
                tx_sess,
                action="LOGIN_PASSWORD",
                entity_type="user",
                entity_id=str(user.id),
                shop_id=active_shop_id,
                actor_user_id=user.id,
            )
            tx_sess.commit()
            return out, refresh_token
        except Exception:
            tx_sess.rollback()
            raise
        finally:
            tx_sess.close()

    def change_password(
        self,
        *,
        auth_ctx: AuthContext,
        payload: PasswordChangeIn,
        client_ip: str = "127.0.0.1",
    ) -> None:
        from .passwords import validate_password_policy

        now = self._now()
        ro_sess = self.session_factory()
        try:
            user_ro = ro_sess.get(User, auth_ctx.user_id)
            sess_ro = ro_sess.get(AuthSession, auth_ctx.session_id)
            if user_ro is None or user_ro.status != "ACTIVE" or not user_ro.password_hash:
                raise AuthServiceError("Password change is not available for this account.", status_code=403)
            if (
                sess_ro is None
                or sess_ro.user_id != auth_ctx.user_id
                or sess_ro.revoked_at is not None
                or _ensure_utc(sess_ro.expires_at) <= now
                or sess_ro.credential_version != user_ro.credential_version
            ):
                raise AuthServiceError("Session is invalid or expired.", status_code=401)
            old_hash = user_ro.password_hash
            old_ver = user_ro.credential_version
            user_phone = user_ro.phone
            self._begin_auth_write_tx(ro_sess, (f"ip:{client_ip}", f"phone:{user_phone}"))
            self._check_password_rate_limit(
                ro_sess,
                phone=user_phone,
                client_ip=client_ip,
                event_kind="PASSWORD_CHANGE_ATTEMPT",
                now=now,
            )
            ro_sess.commit()
        except Exception:
            ro_sess.rollback()
            raise
        finally:
            ro_sess.close()

        if not self._run_password_verify(payload.current_password, old_hash):
            raise AuthServiceError("Current password is incorrect.", status_code=401)

        try:
            norm_new = validate_password_policy(
                payload.new_password, payload.confirm_password, phone=user_phone
            )
        except PasswordPolicyError as exc:
            raise AuthServiceError(f"{exc.code}: {exc.message}", status_code=400) from exc

        new_hash = self._run_password_hash(norm_new)

        tx_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(tx_sess, (f"phone:{user_phone}",))
            u_stmt = select(User).where(User.id == auth_ctx.user_id)
            s_stmt = select(AuthSession).where(AuthSession.id == auth_ctx.session_id)
            if tx_sess.get_bind().dialect.name == "postgresql":
                u_stmt = u_stmt.with_for_update()
                s_stmt = s_stmt.with_for_update()
            user = tx_sess.scalar(u_stmt)
            sess_cur = tx_sess.scalar(s_stmt)
            now_commit = self._now()
            if (
                user is None
                or user.status != "ACTIVE"
                or user.password_hash != old_hash
                or user.credential_version != old_ver
                or sess_cur is None
                or sess_cur.user_id != user.id
                or sess_cur.revoked_at is not None
                or _ensure_utc(sess_cur.expires_at) <= now_commit
                or sess_cur.credential_version != old_ver
            ):
                tx_sess.rollback()
                raise AuthServiceError(
                    "Credential state or session changed concurrently. Please re-authenticate.",
                    status_code=409,
                )

            user.password_hash = new_hash
            user.password_algo = "vk-scrypt-v1"
            user.password_updated_at = now_commit
            user.credential_version = (user.credential_version or 1) + 1
            user.updated_at = now_commit

            tx_sess.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now_commit)
            )
            tx_sess.execute(
                update(AuthRecoveryCode)
                .where(
                    AuthRecoveryCode.user_id == user.id,
                    AuthRecoveryCode.used_at.is_(None),
                    AuthRecoveryCode.revoked_at.is_(None),
                )
                .values(revoked_at=now_commit)
            )
            self._log_audit(
                tx_sess,
                action="PASSWORD_CHANGED",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
            )
            tx_sess.commit()
        except Exception:
            tx_sess.rollback()
            raise
        finally:
            tx_sess.close()

    def enroll_password(
        self,
        *,
        auth_ctx: AuthContext,
        payload: PasswordEnrollIn,
        client_ip: str = "127.0.0.1",
    ) -> None:
        """Allow an existing OTP-verified passwordless user to enroll a password after recent proof."""
        from .passwords import validate_password_policy

        now = self._now()
        ro_sess = self.session_factory()
        try:
            user_ro = ro_sess.get(User, auth_ctx.user_id)
            sess_ro = ro_sess.get(AuthSession, auth_ctx.session_id)
            if user_ro is None or user_ro.status != "ACTIVE":
                raise AuthServiceError("Account is inactive.", status_code=403)
            if user_ro.password_hash is not None:
                raise AuthServiceError(
                    "Password already enrolled. Use the password change flow.",
                    status_code=409,
                )
            if not (user_ro.phone_verified or user_ro.is_verified):
                raise AuthServiceError("Verified OTP account required for password enrollment.", status_code=403)
            user_phone = user_ro.phone
            old_ver = user_ro.credential_version

            self._begin_auth_write_tx(ro_sess, (f"ip:{client_ip}", f"phone:{user_phone}"))
            self._check_password_rate_limit(
                ro_sess,
                phone=user_phone,
                client_ip=client_ip,
                event_kind="PASSWORD_ENROLL_ATTEMPT",
                now=now,
            )
            ro_sess.commit()

            fresh_session = (
                sess_ro is not None
                and sess_ro.user_id == auth_ctx.user_id
                and sess_ro.revoked_at is None
                and _ensure_utc(sess_ro.expires_at) > now
                and sess_ro.parent_session_id is None
                and (now - _ensure_utc(sess_ro.created_at)).total_seconds() <= 300
            )
            if not fresh_session:
                if payload.otp_challenge_id is None or not payload.otp:
                    raise AuthServiceError(
                        "Recent OTP verification is required to enroll a password.",
                        status_code=403,
                    )
                if self.config.env == "production" and not self.config.allow_simulated_otp:
                    raise AuthServiceError(
                        "OTP verification for password enrollment requires an active OTP provider.",
                        status_code=403,
                    )
        except Exception:
            ro_sess.rollback()
            raise
        finally:
            ro_sess.close()

        if not fresh_session and payload.otp_challenge_id is not None and payload.otp:
            self._verify_challenge(
                challenge_id=payload.otp_challenge_id,
                phone=user_phone,
                otp=payload.otp,
                purpose="LOGIN",
            )

        try:
            norm_pw = validate_password_policy(
                payload.new_password, payload.confirm_password, phone=user_phone
            )
        except PasswordPolicyError as exc:
            raise AuthServiceError(f"{exc.code}: {exc.message}", status_code=400) from exc

        pw_hash = self._run_password_hash(norm_pw)

        tx_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(tx_sess, (f"phone:{user_phone}",))
            u_stmt = select(User).where(User.id == auth_ctx.user_id)
            s_stmt = select(AuthSession).where(AuthSession.id == auth_ctx.session_id)
            if tx_sess.get_bind().dialect.name == "postgresql":
                u_stmt = u_stmt.with_for_update()
                s_stmt = s_stmt.with_for_update()
            user = tx_sess.scalar(u_stmt)
            sess_cur = tx_sess.scalar(s_stmt)
            now_commit = self._now()
            if (
                user is None
                or user.status != "ACTIVE"
                or user.password_hash is not None
                or user.credential_version != old_ver
                or sess_cur is None
                or sess_cur.user_id != user.id
                or sess_cur.revoked_at is not None
                or _ensure_utc(sess_cur.expires_at) <= now_commit
                or sess_cur.credential_version != old_ver
            ):
                tx_sess.rollback()
                raise AuthServiceError("Password enrollment cannot be completed.", status_code=409)

            user.password_hash = pw_hash
            user.password_algo = "vk-scrypt-v1"
            user.password_updated_at = now_commit
            user.credential_version = (user.credential_version or 1) + 1
            user.updated_at = now_commit

            tx_sess.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now_commit)
            )
            self._log_audit(
                tx_sess,
                action="PASSWORD_ENROLLED",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
            )
            tx_sess.commit()
        except Exception:
            tx_sess.rollback()
            raise
        finally:
            tx_sess.close()

    def regenerate_recovery_codes(
        self,
        *,
        auth_ctx: AuthContext,
        current_password: str,
        client_ip: str = "127.0.0.1",
    ) -> list[str]:
        now = self._now()
        ro_sess = self.session_factory()
        try:
            user_ro = ro_sess.get(User, auth_ctx.user_id)
            sess_ro = ro_sess.get(AuthSession, auth_ctx.session_id)
            if user_ro is None or user_ro.status != "ACTIVE" or not user_ro.password_hash:
                raise AuthServiceError("Password authentication required.", status_code=403)
            if (
                sess_ro is None
                or sess_ro.user_id != auth_ctx.user_id
                or sess_ro.revoked_at is not None
                or _ensure_utc(sess_ro.expires_at) <= now
                or sess_ro.credential_version != user_ro.credential_version
            ):
                raise AuthServiceError("Session is invalid or expired.", status_code=401)
            cur_hash = user_ro.password_hash
            cur_ver = user_ro.credential_version
            user_phone = user_ro.phone
            self._begin_auth_write_tx(ro_sess, (f"ip:{client_ip}", f"phone:{user_phone}"))
            self._check_password_rate_limit(
                ro_sess,
                phone=user_phone,
                client_ip=client_ip,
                event_kind="RECOVERY_CODES_REGENERATE_ATTEMPT",
                now=now,
            )
            ro_sess.commit()
        except Exception:
            ro_sess.rollback()
            raise
        finally:
            ro_sess.close()

        if not self._run_password_verify(current_password, cur_hash):
            raise AuthServiceError("Current password is incorrect.", status_code=401)

        plaintext_codes = generate_recovery_codes(10)
        batch_id = uuid.uuid4().hex
        tx_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(tx_sess, (f"phone:{user_phone}",))
            u_stmt = select(User).where(User.id == auth_ctx.user_id)
            s_stmt = select(AuthSession).where(AuthSession.id == auth_ctx.session_id)
            if tx_sess.get_bind().dialect.name == "postgresql":
                u_stmt = u_stmt.with_for_update()
                s_stmt = s_stmt.with_for_update()
            user = tx_sess.scalar(u_stmt)
            sess_cur = tx_sess.scalar(s_stmt)
            now_commit = self._now()
            if (
                user is None
                or user.status != "ACTIVE"
                or user.password_hash != cur_hash
                or user.credential_version != cur_ver
                or sess_cur is None
                or sess_cur.user_id != user.id
                or sess_cur.revoked_at is not None
                or _ensure_utc(sess_cur.expires_at) <= now_commit
                or sess_cur.credential_version != cur_ver
            ):
                tx_sess.rollback()
                raise AuthServiceError(
                    "Credential state or session changed concurrently. Please re-authenticate.",
                    status_code=409,
                )

            tx_sess.execute(
                update(AuthRecoveryCode)
                .where(
                    AuthRecoveryCode.user_id == auth_ctx.user_id,
                    AuthRecoveryCode.used_at.is_(None),
                    AuthRecoveryCode.revoked_at.is_(None),
                )
                .values(revoked_at=now_commit)
            )
            for code in plaintext_codes:
                tx_sess.add(
                    AuthRecoveryCode(
                        user_id=auth_ctx.user_id,
                        batch_id=batch_id,
                        code_digest=compute_recovery_code_digest(
                            secret=self.config.auth_secret, user_id=auth_ctx.user_id, code=code
                        ),
                        created_at=now_commit,
                    )
                )
            self._log_audit(
                tx_sess,
                action="RECOVERY_CODES_REGENERATED",
                entity_type="user",
                entity_id=str(auth_ctx.user_id),
                actor_user_id=auth_ctx.user_id,
                metadata={"batch_id": batch_id, "count": len(plaintext_codes)},
            )
            tx_sess.commit()
            return plaintext_codes
        except Exception:
            tx_sess.rollback()
            raise
        finally:
            tx_sess.close()

    def join_with_password(
        self, payload: PasswordJoinIn, *, client_ip: str = "127.0.0.1"
    ) -> tuple[AuthSessionOut, str]:
        """Register a brand-new employee password account using an authorized shop invitation."""
        if self.config.auth_mode not in {"password", "password_and_otp"}:
            raise AuthServiceError("Password onboarding is disabled.", status_code=403)
        from .passwords import validate_password_policy

        try:
            norm_pw = validate_password_policy(
                payload.password, payload.confirm_password, phone=payload.phone
            )
        except PasswordPolicyError as exc:
            raise AuthServiceError(f"{exc.code}: {exc.message}", status_code=400) from exc

        now = self._now()
        # Step 1: Durable rate-limit check (shares PASSWORD_REGISTER_ATTEMPT abuse budget) BEFORE scrypt
        pre_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(pre_sess, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_password_rate_limit(
                pre_sess,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="PASSWORD_REGISTER_ATTEMPT",
                now=now,
            )
            pre_sess.commit()
        except Exception:
            pre_sess.rollback()
            raise
        finally:
            pre_sess.close()

        # Step 2: Non-consuming pre-validation outside DB write locks BEFORE expensive scrypt hashing
        ro_sess = self.session_factory()
        try:
            existing_ro = ro_sess.scalar(select(User).where(User.phone == payload.phone))
            if existing_ro is not None:
                raise AuthServiceError(
                    "An account with this mobile number already exists. Please log in and accept the invitation.",
                    status_code=409,
                )
            inv_ro = ro_sess.get(EmployeeInvitation, payload.invitation_id)
            if inv_ro is None:
                raise AuthServiceError("Invitation not found.", status_code=404)
            if inv_ro.invited_phone != payload.phone:
                raise AuthServiceError("This invitation is not addressed to your mobile number.", status_code=403)
            if inv_ro.intended_role != "EMPLOYEE":
                raise AuthServiceError("Unsupported invitation role.", status_code=403)
            if inv_ro.status != "PENDING" or _ensure_utc(inv_ro.expires_at) <= now:
                raise AuthServiceError("Invitation is expired, revoked, or already used.", status_code=403)
            if not inv_ro.invite_secret_digest:
                raise AuthServiceError("Invalid invitation secret.", status_code=403)
            expected_digest = compute_invite_secret_digest(
                secret=self.config.auth_secret,
                shop_id=inv_ro.shop_id,
                phone=payload.phone,
                invite_secret=payload.invitation_secret,
            )
            if not hmac.compare_digest(expected_digest, inv_ro.invite_secret_digest):
                raise AuthServiceError("Invalid invitation secret.", status_code=403)
            shop_ro = ro_sess.get(Shop, inv_ro.shop_id)
            if shop_ro is None or shop_ro.status != "ACTIVE":
                raise AuthServiceError("Target shop is inactive or unavailable.", status_code=403)
        finally:
            ro_sess.close()

        # Step 3: Bounded scrypt hashing outside database write locks
        pw_hash = self._run_password_hash(norm_pw)

        # Step 4: Final atomic write transaction with fresh post-lock timestamp
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(
                session, (f"invite:{payload.invitation_id}", f"phone:{payload.phone}")
            )
            existing = session.scalar(select(User).where(User.phone == payload.phone))
            if existing is not None:
                session.rollback()
                raise AuthServiceError(
                    "An account with this mobile number already exists. Please log in and accept the invitation.",
                    status_code=409,
                )

            inv_stmt = select(EmployeeInvitation).where(EmployeeInvitation.id == payload.invitation_id)
            if session.get_bind().dialect.name == "postgresql":
                inv_stmt = inv_stmt.with_for_update()
            inv = session.scalar(inv_stmt)
            if inv is None:
                session.rollback()
                raise AuthServiceError("Invitation not found.", status_code=404)
            if inv.invited_phone != payload.phone:
                session.rollback()
                raise AuthServiceError("This invitation is not addressed to your mobile number.", status_code=403)
            if inv.intended_role != "EMPLOYEE":
                session.rollback()
                raise AuthServiceError("Unsupported invitation role.", status_code=403)
            if not inv.invite_secret_digest:
                session.rollback()
                raise AuthServiceError("Invalid invitation secret.", status_code=403)
            expected_digest = compute_invite_secret_digest(
                secret=self.config.auth_secret,
                shop_id=inv.shop_id,
                phone=payload.phone,
                invite_secret=payload.invitation_secret,
            )
            if not hmac.compare_digest(expected_digest, inv.invite_secret_digest):
                session.rollback()
                raise AuthServiceError("Invalid invitation secret.", status_code=403)

            shop_stmt = select(Shop).where(Shop.id == inv.shop_id)
            if session.get_bind().dialect.name == "postgresql":
                shop_stmt = shop_stmt.with_for_update()
            shop = session.scalar(shop_stmt)
            now_commit = self._now()
            if inv.status != "PENDING" or _ensure_utc(inv.expires_at) <= now_commit:
                session.rollback()
                raise AuthServiceError("Invitation is expired, revoked, or already used.", status_code=403)
            if shop is None or shop.status != "ACTIVE":
                session.rollback()
                raise AuthServiceError("Target shop is inactive or unavailable.", status_code=403)

            clean_name = " ".join((inv.employee_name or "").strip().split())[:120] or "Employee"
            user = User(
                phone=payload.phone,
                display_name=clean_name,
                preferred_language=payload.preferred_language,
                is_verified=False,
                phone_verified=False,
                password_hash=pw_hash,
                password_algo="vk-scrypt-v1",
                password_updated_at=now_commit,
                credential_version=1,
                status="ACTIVE",
                terms_accepted_at=now_commit,
                created_at=now_commit,
                updated_at=now_commit,
            )
            session.add(user)
            session.flush()

            session.add(
                ShopMembership(
                    shop_id=shop.id,
                    user_id=user.id,
                    role="EMPLOYEE",
                    status="ACTIVE",
                    created_at=now_commit,
                    updated_at=now_commit,
                )
            )
            inv.status = "ACCEPTED"
            inv.accepted_by_user_id = user.id
            inv.accepted_at = now_commit
            inv.updated_at = now_commit

            out, refresh_token = self._issue_session(session, user=user, active_shop_id=shop.id)
            self._log_audit(
                session,
                action="JOIN_PASSWORD",
                entity_type="employee_invitation",
                entity_id=str(inv.id),
                shop_id=shop.id,
                actor_user_id=user.id,
                metadata={"role": "EMPLOYEE"},
            )
            session.commit()
            return out, refresh_token
        except IntegrityError as exc:
            session.rollback()
            raise AuthServiceError(
                "Employee onboarding could not be completed. Please try again.",
                status_code=409,
            ) from exc
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def recover_password(self, payload: PasswordRecoverIn, *, client_ip: str = "127.0.0.1") -> None:
        from .passwords import validate_password_policy

        try:
            norm_new = validate_password_policy(
                payload.new_password, payload.confirm_password, phone=payload.phone
            )
        except PasswordPolicyError as exc:
            raise AuthServiceError(f"{exc.code}: {exc.message}", status_code=400) from exc

        now = self._now()
        # Step 1: Durable rate limit & non-consuming recovery-code check BEFORE expensive scrypt hashing
        pre_sess = self.session_factory()
        try:
            self._begin_auth_write_tx(pre_sess, (f"ip:{client_ip}", f"phone:{payload.phone}"))
            self._check_password_rate_limit(
                pre_sess,
                phone=payload.phone,
                client_ip=client_ip,
                event_kind="PASSWORD_RECOVERY_ATTEMPT",
                now=now,
            )
            pre_sess.commit()
        except Exception:
            pre_sess.rollback()
            raise
        finally:
            pre_sess.close()

        ro_sess = self.session_factory()
        try:
            user_ro = ro_sess.scalar(select(User).where(User.phone == payload.phone))
            if user_ro is None or user_ro.status != "ACTIVE":
                raise AuthServiceError("Invalid mobile number or recovery code.", status_code=401)
            digest_ro = compute_recovery_code_digest(
                secret=self.config.auth_secret, user_id=user_ro.id, code=payload.recovery_code
            )
            rc_ro = ro_sess.scalar(
                select(AuthRecoveryCode).where(
                    AuthRecoveryCode.user_id == user_ro.id,
                    AuthRecoveryCode.code_digest == digest_ro,
                )
            )
            if rc_ro is None or rc_ro.used_at is not None or rc_ro.revoked_at is not None:
                raise AuthServiceError("Invalid mobile number or recovery code.", status_code=401)
        finally:
            ro_sess.close()

        # Step 2: Bounded scrypt hashing outside DB write locks
        new_hash = self._run_password_hash(norm_new)

        # Step 3: Reacquire lock & atomically consume code + revoke remaining batch + revoke all sessions
        now_commit = self._now()
        session = self.session_factory()
        try:
            self._begin_auth_write_tx(session, (f"phone:{payload.phone}",))
            u_stmt = select(User).where(User.phone == payload.phone)
            if session.get_bind().dialect.name == "postgresql":
                u_stmt = u_stmt.with_for_update()
            user = session.scalar(u_stmt)
            if user is None or user.status != "ACTIVE":
                session.rollback()
                raise AuthServiceError("Invalid mobile number or recovery code.", status_code=401)

            digest = compute_recovery_code_digest(
                secret=self.config.auth_secret, user_id=user.id, code=payload.recovery_code
            )
            rc_stmt = select(AuthRecoveryCode).where(
                AuthRecoveryCode.user_id == user.id,
                AuthRecoveryCode.code_digest == digest,
            )
            if session.get_bind().dialect.name == "postgresql":
                rc_stmt = rc_stmt.with_for_update()
            rc = session.scalar(rc_stmt)
            if rc is None or rc.used_at is not None or rc.revoked_at is not None:
                session.rollback()
                raise AuthServiceError("Invalid mobile number or recovery code.", status_code=401)

            rc.used_at = now_commit
            session.execute(
                update(AuthRecoveryCode)
                .where(
                    AuthRecoveryCode.user_id == user.id,
                    AuthRecoveryCode.id != rc.id,
                    AuthRecoveryCode.used_at.is_(None),
                    AuthRecoveryCode.revoked_at.is_(None),
                )
                .values(revoked_at=now_commit)
            )
            user.password_hash = new_hash
            user.password_algo = "vk-scrypt-v1"
            user.password_updated_at = now_commit
            user.credential_version = (user.credential_version or 1) + 1
            user.updated_at = now_commit

            session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=now_commit)
            )
            self._log_audit(
                session,
                action="PASSWORD_RECOVERED",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
