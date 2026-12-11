"""FastAPI router for Round 3 tenant-scoped business APIs under /api/r3."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse

from backend.auth.dependencies import ShopContext
from backend.schemas import TtsStatusOut, TtsSynthesisRequest
from backend.tts_service import (
    TtsBusyError,
    TtsSynthesisError,
    TtsUnavailableError,
    get_tts_status,
    synthesize_wav,
)

from .schemas import (
    R3ConsentUpdate,
    R3CustomerCreate,
    R3CustomerDetailOut,
    R3CustomerDirectoryOut,
    R3CustomerOut,
    R3CustomerUpdate,
    R3DashboardSummaryOut,
    R3DuplicateWarningOut,
    R3ManualSmsCatchupOut,
    R3ManualSmsCatchupRequest,
    R3ManualSmsHandoffRequest,
    R3ManualSmsItemOut,
    R3ManualSmsListOut,
    R3ManualSmsPrepareRequest,
    R3ManualSmsSkipCancelRequest,
    R3ReminderAttemptOut,
    R3ReminderDispatchOut,
    R3ReminderDispatchRequest,
    R3ReminderLogOut,
    R3ReminderMonthlySummaryOut,
    R3ReminderPreviewItemOut,
    R3ReminderSettingsOut,
    R3ReminderSettingsUpdate,
    R3ReversalCommitRequest,
    R3ReversalPreviewOut,
    R3ReversalPreviewRequest,
    R3ShopSettingsOut,
    R3ShopSettingsUpdate,
    R3TransactionCancelOut,
    R3TransactionCancelRequest,
    R3TransactionCommitRequest,
    R3TransactionDetailOut,
    R3TransactionOut,
    R3TransactionPreviewOut,
    R3TransactionPreviewRequest,
    R3VoiceCustomerCommitOut,
    R3VoiceCustomerCommitRequest,
    R3VoiceParseOut,
    R3VoiceParseRequest,
)
from .service import R3BusinessError, R3BusinessService


def create_r3_business_router(
    *,
    service: R3BusinessService,
    get_current_shop,
    get_current_shop_mutation=None,
) -> APIRouter:
    mutation_dep = get_current_shop_mutation or get_current_shop
    router = APIRouter(prefix="/api/r3", tags=["r3-business"])

    @router.get("/dashboard", response_model=R3DashboardSummaryOut)
    def get_dashboard(ctx: ShopContext = Depends(get_current_shop)) -> R3DashboardSummaryOut:
        try:
            return service.get_dashboard_summary(ctx)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/customers", response_model=list[R3CustomerOut])
    def list_customers(
        q: Optional[str] = Query(default=None),
        due_only: bool = Query(default=False),
        include_archived: bool = Query(default=False),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3CustomerOut]:
        try:
            return service.list_customers(
                ctx, query=q, due_only=due_only, include_archived=include_archived
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/customers/directory", response_model=R3CustomerDirectoryOut)
    def list_customer_directory(
        q: Optional[str] = Query(default=None),
        status_filter: str = Query(default="active"),
        balance_filter: str = Query(default="all"),
        sort_by: str = Query(default="name_asc"),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3CustomerDirectoryOut:
        try:
            return service.list_customer_directory(
                ctx,
                query=q,
                status_filter=status_filter,
                balance_filter=balance_filter,
                sort_by=sort_by,
                page=page,
                page_size=page_size,
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/customers/check-duplicate", response_model=list[R3DuplicateWarningOut])
    def check_duplicate_customers(
        name: str = Query(default=""),
        phone: str = Query(default=""),
        exclude_customer_id: Optional[int] = Query(default=None, ge=1),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3DuplicateWarningOut]:
        try:
            return service.check_duplicate_customers(
                ctx,
                name=name,
                phone=phone,
                exclude_customer_id=exclude_customer_id,
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post(
        "/customers",
        response_model=R3CustomerOut,
        status_code=status.HTTP_201_CREATED,
    )
    def create_customer(
        payload: R3CustomerCreate,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3CustomerOut:
        try:
            return service.create_customer(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/customers/{customer_id}", response_model=R3CustomerDetailOut)
    def get_customer_detail(
        customer_id: int,
        tx_type: Optional[str] = Query(default=None),
        date_from: Optional[str] = Query(default=None),
        date_to: Optional[str] = Query(default=None),
        note_q: Optional[str] = Query(default=None),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3CustomerDetailOut:
        try:
            return service.get_customer_detail(
                ctx,
                customer_id,
                tx_type=tx_type,
                date_from=date_from,
                date_to=date_to,
                note_q=note_q,
                page=page,
                page_size=page_size,
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.patch("/customers/{customer_id}", response_model=R3CustomerOut)
    def update_customer(
        customer_id: int,
        payload: R3CustomerUpdate,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3CustomerOut:
        try:
            return service.update_customer(ctx, customer_id, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/customers/{customer_id}/archive", response_model=R3CustomerOut)
    def archive_customer(
        customer_id: int,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3CustomerOut:
        try:
            return service.archive_customer(ctx, customer_id)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/customers/{customer_id}/restore", response_model=R3CustomerOut)
    def restore_customer(
        customer_id: int,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3CustomerOut:
        try:
            return service.restore_customer(ctx, customer_id)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.patch("/customers/{customer_id}/consents", response_model=R3CustomerOut)
    def update_consents(
        customer_id: int,
        payload: R3ConsentUpdate,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3CustomerOut:
        try:
            return service.update_consents(ctx, customer_id, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/transactions", response_model=list[R3TransactionOut])
    def list_transactions(
        limit: int = Query(default=50, ge=1, le=200),
        customer_id: Optional[int] = Query(default=None, ge=1),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3TransactionOut]:
        try:
            return service.list_transactions(ctx, limit=limit, customer_id=customer_id)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/transactions/preview", response_model=R3TransactionPreviewOut)
    def preview_transaction(
        payload: R3TransactionPreviewRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3TransactionPreviewOut:
        try:
            return service.preview_transaction(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post(
        "/transactions",
        response_model=R3TransactionOut,
        status_code=status.HTTP_201_CREATED,
    )
    def commit_transaction(
        payload: R3TransactionCommitRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> JSONResponse | R3TransactionOut:
        try:
            result = service.commit_transaction(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        if result.duplicate_prevented:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=result.model_dump(mode="json"),
            )
        return result

    @router.post("/transactions/cancel", response_model=R3TransactionCancelOut)
    def cancel_transaction(
        payload: R3TransactionCancelRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3TransactionCancelOut:
        try:
            return service.cancel_transaction(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/transactions/{transaction_id}", response_model=R3TransactionDetailOut)
    def get_transaction_detail(
        transaction_id: int,
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3TransactionDetailOut:
        try:
            return service.get_transaction_detail(ctx, transaction_id)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post(
        "/transactions/{transaction_id}/reverse/preview",
        response_model=R3ReversalPreviewOut,
    )
    def preview_reversal(
        transaction_id: int,
        payload: R3ReversalPreviewRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ReversalPreviewOut:
        try:
            return service.preview_reversal(ctx, transaction_id, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post(
        "/transactions/{transaction_id}/reverse",
        response_model=R3TransactionOut,
        status_code=status.HTTP_201_CREATED,
    )
    def commit_reversal(
        transaction_id: int,
        payload: R3ReversalCommitRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> JSONResponse | R3TransactionOut:
        try:
            result = service.commit_reversal(ctx, transaction_id, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        if result.duplicate_prevented:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=result.model_dump(mode="json"),
            )
        return result

    @router.post("/voice/parse", response_model=R3VoiceParseOut)
    def parse_voice(
        payload: R3VoiceParseRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3VoiceParseOut:
        try:
            return service.parse_voice(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post(
        "/voice/create-customer",
        response_model=R3VoiceCustomerCommitOut,
        status_code=status.HTTP_201_CREATED,
    )
    def commit_voice_customer(
        payload: R3VoiceCustomerCommitRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> JSONResponse | R3VoiceCustomerCommitOut:
        try:
            result = service.commit_voice_customer(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        if result.duplicate_prevented:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content=result.model_dump(mode="json"),
            )
        return result

    @router.get("/reminders/settings", response_model=R3ReminderSettingsOut)
    def get_reminder_settings(
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3ReminderSettingsOut:
        try:
            return service.get_reminder_settings(ctx)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.patch("/reminders/settings", response_model=R3ReminderSettingsOut)
    def update_reminder_settings(
        payload: R3ReminderSettingsUpdate,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ReminderSettingsOut:
        try:
            return service.update_reminder_settings(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders/summary", response_model=R3ReminderMonthlySummaryOut)
    def get_reminder_monthly_summary(
        billing_period: Optional[str] = Query(default=None, max_length=7),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3ReminderMonthlySummaryOut:
        try:
            return service.get_reminder_monthly_summary(ctx, billing_period=billing_period)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders/preview", response_model=list[R3ReminderPreviewItemOut])
    def get_reminder_previews(
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3ReminderPreviewItemOut]:
        try:
            return service.get_reminder_previews(ctx)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/dispatch", response_model=R3ReminderDispatchOut)
    def dispatch_reminders(
        payload: R3ReminderDispatchRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ReminderDispatchOut:
        try:
            return service.dispatch_reminders(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders/logs", response_model=list[R3ReminderLogOut])
    def list_reminder_logs(
        limit: int = Query(default=50, ge=1, le=200),
        billing_period: Optional[str] = Query(default=None, max_length=7),
        channel: Optional[str] = Query(default=None, max_length=16),
        status: Optional[str] = Query(default=None, max_length=24),
        customer_id: Optional[int] = Query(default=None, ge=1),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3ReminderLogOut]:
        try:
            return service.list_reminder_logs(
                ctx,
                limit=limit,
                billing_period=billing_period,
                channel=channel,
                status_filter=status,
                customer_id=customer_id,
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/logs/{log_id}/retry", response_model=R3ReminderLogOut)
    def retry_reminder_log(
        log_id: int,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ReminderLogOut:
        try:
            return service.retry_reminder_log(ctx, log_id)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders/manual", response_model=R3ManualSmsListOut)
    def list_manual_sms_reminders(
        billing_period: Optional[str] = Query(default=None, max_length=16),
        status_filter: Optional[str] = Query(default=None, alias="status", max_length=32),
        q: Optional[str] = Query(default=None, max_length=100),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3ManualSmsListOut:
        try:
            return R3ManualSmsListOut(
                **service.list_manual_reminders(
                    ctx, billing_period=billing_period, status=status_filter, q=q
                )
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/manual/catchup", response_model=R3ManualSmsCatchupOut)
    def catchup_manual_sms_reminders(
        payload: Optional[R3ManualSmsCatchupRequest] = None,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ManualSmsCatchupOut:
        try:
            return R3ManualSmsCatchupOut(
                **service.catchup_manual_reminders(
                    ctx, billing_period=payload.billing_period if payload else None
                )
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post(
        "/reminders/manual/customers/{customer_id}/prepare",
        response_model=R3ManualSmsItemOut,
    )
    def prepare_manual_sms_reminder(
        customer_id: int,
        payload: Optional[R3ManualSmsPrepareRequest] = None,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ManualSmsItemOut:
        try:
            return R3ManualSmsItemOut(
                **service.prepare_manual_reminder(
                    ctx,
                    customer_id,
                    billing_period=payload.billing_period if payload else None,
                    custom_message=payload.custom_message if payload else None,
                )
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/manual/{log_id}/copy", response_model=R3ManualSmsItemOut)
    def authorize_manual_sms_copy(
        log_id: int,
        payload: Optional[R3ManualSmsHandoffRequest] = None,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ManualSmsItemOut:
        try:
            return R3ManualSmsItemOut(
                **service.authorize_manual_copy(
                    ctx,
                    log_id,
                    expected_balance_paise=payload.expected_balance_paise if payload else None,
                    expected_message_text=payload.expected_message_text if payload else None,
                )
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/manual/{log_id}/handoff", response_model=R3ManualSmsItemOut)
    def request_manual_sms_handoff(
        log_id: int,
        payload: Optional[R3ManualSmsHandoffRequest] = None,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ManualSmsItemOut:
        try:
            return R3ManualSmsItemOut(
                **service.request_manual_handoff(
                    ctx,
                    log_id,
                    expected_balance_paise=payload.expected_balance_paise if payload else None,
                    expected_message_text=payload.expected_message_text if payload else None,
                )
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/manual/{log_id}/mark-sent", response_model=R3ManualSmsItemOut)
    def mark_manual_sms_sent(
        log_id: int,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ManualSmsItemOut:
        try:
            return R3ManualSmsItemOut(**service.mark_manual_sent(ctx, log_id))
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/reminders/manual/{log_id}/skip-cancel", response_model=R3ManualSmsItemOut)
    def skip_or_cancel_manual_sms(
        log_id: int,
        payload: R3ManualSmsSkipCancelRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ManualSmsItemOut:
        try:
            return R3ManualSmsItemOut(
                **service.skip_or_cancel_manual_reminder(
                    ctx, log_id, action=payload.action, reason=payload.reason
                )
            )
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders/provider-readiness")
    def get_reminder_provider_readiness(
        ctx: ShopContext = Depends(get_current_shop),
    ) -> dict:
        try:
            return service.get_reminder_provider_readiness(ctx)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders/attempts", response_model=list[R3ReminderAttemptOut])
    def list_reminder_attempts(
        delivery_log_id: Optional[int] = Query(default=None, ge=1),
        limit: int = Query(default=50, ge=1, le=200),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3ReminderAttemptOut]:
        try:
            return service.list_reminder_attempts(ctx, delivery_log_id=delivery_log_id, limit=limit)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/settings", response_model=R3ShopSettingsOut)
    def get_settings(ctx: ShopContext = Depends(get_current_shop)) -> R3ShopSettingsOut:
        return service.get_settings(ctx)

    @router.patch("/settings", response_model=R3ShopSettingsOut)
    def update_settings(
        payload: R3ShopSettingsUpdate,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3ShopSettingsOut:
        try:
            return service.update_settings(ctx, payload)
        except R3BusinessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/tts/status", response_model=TtsStatusOut)
    def r3_tts_status(_ctx: ShopContext = Depends(get_current_shop)) -> TtsStatusOut:
        return TtsStatusOut(**get_tts_status())

    import threading
    import time
    from collections import deque

    _tts_rate_lock = threading.Lock()
    _tts_user_windows: dict[int, deque[float]] = {}
    _TTS_RATE_LIMIT_COUNT = 30
    _TTS_RATE_LIMIT_WINDOW_S = 60.0

    @router.post("/tts")
    def r3_synthesize_tts(
        payload: TtsSynthesisRequest,
        ctx: ShopContext = Depends(get_current_shop),
    ) -> Response:
        now = time.monotonic()
        with _tts_rate_lock:
            q = _tts_user_windows.setdefault(ctx.user_id, deque())
            while q and (now - q[0]) > _TTS_RATE_LIMIT_WINDOW_S:
                q.popleft()
            if len(q) >= _TTS_RATE_LIMIT_COUNT:
                raise HTTPException(status_code=429, detail="Too many speech synthesis requests. Please wait.")
            q.append(now)

        try:
            wav_bytes, voice = synthesize_wav(payload.text, payload.language)
        except TtsBusyError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except TtsUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except TtsSynthesisError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "Cache-Control": "no-store",
                "X-VoiceKhata-TTS-Voice": voice,
            },
        )

    return router
