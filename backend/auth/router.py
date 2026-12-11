"""FastAPI routers for Round 3 authentication and authenticated empty-shop summary."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.db.models import Customer, LedgerTransaction, ReminderDeliveryLog, Shop, ShopMembership
from backend.models import format_inr

from .config import AuthConfig
from .dependencies import AuthContext, make_current_auth_dependency, make_origin_csrf_dependency
from .schemas import (
    AuthSessionOut,
    EmptyShopSummaryOut,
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
    RecoveryCodesOut,
    RecoveryRegenerateIn,
    RegisterRequestOtpIn,
    RegisterVerifyOtpIn,
    SelectShopIn,
    ShopSummaryOut,
    StatusMessageOut,
    UserOut,
)
from .service import AuthService, AuthServiceError


def _set_refresh_cookie(response: Response, config: AuthConfig, token: str) -> None:
    response.set_cookie(
        key=config.refresh_cookie_name,
        value=token,
        httponly=True,
        secure=config.cookie_secure,
        samesite=config.cookie_samesite,
        path=config.refresh_cookie_path,
        max_age=config.refresh_token_ttl_seconds,
    )


def _clear_refresh_cookie(response: Response, config: AuthConfig) -> None:
    response.delete_cookie(
        key=config.refresh_cookie_name,
        httponly=True,
        secure=config.cookie_secure,
        samesite=config.cookie_samesite,
        path=config.refresh_cookie_path,
    )


def create_auth_router(
    *,
    auth_service: AuthService,
    config: AuthConfig,
    session_factory: sessionmaker[Session],
) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])
    get_current_auth = make_current_auth_dependency(
        config=config, session_factory=session_factory
    )
    verify_origin = make_origin_csrf_dependency(config)

    def _require_otp_mode() -> None:
        if config.auth_mode == "password":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="OTP authentication is disabled in this deployment.",
            )

    @router.get("/capabilities")
    def auth_capabilities() -> dict[str, object]:
        return {
            "auth_mode": config.auth_mode,
            "restricted_registration": config.restricted_registration,
            "password_enabled": config.auth_mode in {"password", "password_and_otp"},
            "otp_enabled": config.auth_mode in {"otp", "password_and_otp"},
        }

    @router.post("/register/password", response_model=AuthSessionOut, status_code=status.HTTP_201_CREATED)
    def register_password(
        payload: PasswordRegisterIn, request: Request, response: Response
    ) -> AuthSessionOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            out, refresh_token = auth_service.register_with_password(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        _set_refresh_cookie(response, config, refresh_token)
        return out

    @router.post("/join/password", response_model=AuthSessionOut, status_code=status.HTTP_201_CREATED)
    def join_password(
        payload: PasswordJoinIn, request: Request, response: Response
    ) -> AuthSessionOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            out, refresh_token = auth_service.join_with_password(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        _set_refresh_cookie(response, config, refresh_token)
        return out

    @router.post("/login/password", response_model=AuthSessionOut)
    def login_password(
        payload: PasswordLoginIn, request: Request, response: Response
    ) -> AuthSessionOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            out, refresh_token = auth_service.login_with_password(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        _set_refresh_cookie(response, config, refresh_token)
        return out

    @router.post("/password/change", response_model=StatusMessageOut)
    def change_password(
        payload: PasswordChangeIn,
        request: Request,
        response: Response,
        ctx: AuthContext = Depends(get_current_auth),
    ) -> StatusMessageOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            auth_service.change_password(auth_ctx=ctx, payload=payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _clear_refresh_cookie(response, config)
        return StatusMessageOut(
            message="Password updated. Please log in again and generate a fresh recovery code batch."
        )

    @router.post("/password/enroll", response_model=StatusMessageOut)
    def enroll_password(
        payload: PasswordEnrollIn,
        request: Request,
        response: Response,
        ctx: AuthContext = Depends(get_current_auth),
    ) -> StatusMessageOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            auth_service.enroll_password(auth_ctx=ctx, payload=payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _clear_refresh_cookie(response, config)
        return StatusMessageOut(message="Password enrolled. Please log in with your password.")

    @router.post("/recovery-codes/regenerate", response_model=RecoveryCodesOut)
    def regenerate_recovery_codes(
        payload: RecoveryRegenerateIn,
        request: Request,
        response: Response,
        ctx: AuthContext = Depends(get_current_auth),
    ) -> RecoveryCodesOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            codes = auth_service.regenerate_recovery_codes(
                auth_ctx=ctx, current_password=payload.current_password, client_ip=client_ip
            )
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return RecoveryCodesOut(
            codes=codes,
            message="Store these single-use recovery codes safely. They will not be shown again.",
        )

    @router.post("/password/recover", response_model=StatusMessageOut)
    def recover_password(payload: PasswordRecoverIn, request: Request) -> StatusMessageOut:
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            auth_service.recover_password(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        return StatusMessageOut(
            message="Password reset successful. Please log in and generate new recovery codes."
        )

    @router.post("/register/request-otp", response_model=OtpRequestOut)
    def register_request_otp(payload: RegisterRequestOtpIn, request: Request) -> OtpRequestOut:
        _require_otp_mode()
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            return auth_service.request_registration_otp(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @router.post("/register/verify-otp", response_model=AuthSessionOut, status_code=status.HTTP_201_CREATED)
    def register_verify_otp(payload: RegisterVerifyOtpIn, response: Response) -> AuthSessionOut:
        _require_otp_mode()
        try:
            out, refresh_token = auth_service.verify_registration_otp(payload)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _set_refresh_cookie(response, config, refresh_token)
        return out

    @router.post("/login/request-otp", response_model=OtpRequestOut)
    def login_request_otp(payload: LoginRequestOtpIn, request: Request) -> OtpRequestOut:
        _require_otp_mode()
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            return auth_service.request_login_otp(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @router.post("/login/verify-otp", response_model=AuthSessionOut)
    def login_verify_otp(payload: LoginVerifyOtpIn, response: Response) -> AuthSessionOut:
        _require_otp_mode()
        try:
            out, refresh_token = auth_service.verify_login_otp(payload)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _set_refresh_cookie(response, config, refresh_token)
        return out

    @router.post("/join/request-otp", response_model=OtpRequestOut)
    def join_request_otp(payload: JoinRequestOtpIn, request: Request) -> OtpRequestOut:
        _require_otp_mode()
        client_ip = request.client.host if request.client else "127.0.0.1"
        try:
            return auth_service.request_join_otp(payload, client_ip=client_ip)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @router.post("/join/verify-otp", response_model=AuthSessionOut)
    def join_verify_otp(payload: JoinVerifyOtpIn, response: Response) -> AuthSessionOut:
        _require_otp_mode()
        try:
            out, refresh_token = auth_service.verify_join_otp(payload)
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _set_refresh_cookie(response, config, refresh_token)
        return out

    @router.post("/refresh", response_model=AuthSessionOut, dependencies=[Depends(verify_origin)])
    def refresh_session(
        response: Response,
        vk_refresh_token: Optional[str] = Cookie(default=None, alias=config.refresh_cookie_name),
    ) -> AuthSessionOut:
        try:
            out, new_refresh = auth_service.refresh_session(vk_refresh_token or "")
        except AuthServiceError as exc:
            if exc.clear_cookie:
                _clear_refresh_cookie(response, config)
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        _set_refresh_cookie(response, config, new_refresh)
        return out

    @router.post("/logout", dependencies=[Depends(verify_origin)])
    def logout(
        response: Response,
        vk_refresh_token: Optional[str] = Cookie(default=None, alias=config.refresh_cookie_name),
    ) -> dict[str, bool]:
        auth_service.logout(vk_refresh_token)
        _clear_refresh_cookie(response, config)
        return {"ok": True}

    @router.get("/me", response_model=UserOut)
    def get_me(ctx: AuthContext = Depends(get_current_auth)) -> UserOut:
        try:
            user, _ = auth_service.get_me(user_id=ctx.user_id)
            return user
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @router.get("/shops", response_model=list[ShopSummaryOut])
    def get_my_shops(ctx: AuthContext = Depends(get_current_auth)) -> list[ShopSummaryOut]:
        try:
            _, shops = auth_service.get_me(user_id=ctx.user_id)
            return shops
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    @router.post("/select-shop", response_model=AuthSessionOut)
    def select_shop(
        payload: SelectShopIn,
        ctx: AuthContext = Depends(get_current_auth),
    ) -> AuthSessionOut:
        try:
            return auth_service.select_shop(
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                shop_id=payload.shop_id,
            )
        except AuthServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return router


def create_r3_shop_router(
    *,
    config: AuthConfig,
    session_factory: sessionmaker[Session],
) -> APIRouter:
    """Authenticated Round 3 shop landing summary (strictly isolated from legacy demo DB)."""
    router = APIRouter(prefix="/api/r3", tags=["r3-shop"])
    get_current_auth = make_current_auth_dependency(
        config=config, session_factory=session_factory
    )

    @router.get("/shop/summary", response_model=EmptyShopSummaryOut)
    def get_authenticated_shop_summary(
        ctx: AuthContext = Depends(get_current_auth),
    ) -> EmptyShopSummaryOut:
        if ctx.active_shop_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active shop selected.",
            )
        session = session_factory()
        try:
            membership = session.scalar(
                select(ShopMembership).where(
                    ShopMembership.user_id == ctx.user_id,
                    ShopMembership.shop_id == ctx.active_shop_id,
                    ShopMembership.status == "ACTIVE",
                )
            )
            if membership is None:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
            shop = session.get(Shop, ctx.active_shop_id)
            if shop is None or shop.status != "ACTIVE":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found.")

            cust_cnt = int(
                session.scalar(
                    select(func.count(Customer.id)).where(
                        Customer.shop_id == shop.id, Customer.is_archived.is_(False)
                    )
                )
                or 0
            )
            tx_cnt = int(
                session.scalar(
                    select(func.count(LedgerTransaction.id)).where(
                        LedgerTransaction.shop_id == shop.id
                    )
                )
                or 0
            )
            credit_sum = int(
                session.scalar(
                    select(func.coalesce(func.sum(LedgerTransaction.amount_paise), 0)).where(
                        LedgerTransaction.shop_id == shop.id,
                        LedgerTransaction.tx_type == "CREDIT",
                    )
                )
                or 0
            )
            pay_sum = int(
                session.scalar(
                    select(func.coalesce(func.sum(LedgerTransaction.amount_paise), 0)).where(
                        LedgerTransaction.shop_id == shop.id,
                        LedgerTransaction.tx_type == "PAYMENT",
                    )
                )
                or 0
            )
            rem_cnt = int(
                session.scalar(
                    select(func.count(ReminderDeliveryLog.id)).where(
                        ReminderDeliveryLog.shop_id == shop.id
                    )
                )
                or 0
            )
            outstanding = max(0, credit_sum - pay_sum)
            return EmptyShopSummaryOut(
                shop_id=shop.id,
                shop_name=shop.name,
                location=shop.location,
                role=membership.role,
                default_language=shop.default_language,
                total_customers=cust_cnt,
                total_transactions=tx_cnt,
                total_credit_paise=credit_sum,
                total_credit_display=format_inr(credit_sum),
                total_repayments_paise=pay_sum,
                total_repayments_display=format_inr(pay_sum),
                total_outstanding_paise=outstanding,
                total_outstanding_display=format_inr(outstanding),
                total_reminders=rem_cnt,
            )
        finally:
            session.close()

    return router
