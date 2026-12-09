"""FastAPI router for Round 3 tenant-scoped business APIs under /api/r3."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse

from backend.auth.dependencies import ShopContext

from .schemas import (
    R3ConsentUpdate,
    R3CustomerCreate,
    R3CustomerDetailOut,
    R3CustomerOut,
    R3CustomerUpdate,
    R3DashboardSummaryOut,
    R3ReminderDispatchOut,
    R3ReminderDispatchRequest,
    R3ReminderLogOut,
    R3ReminderPreviewItemOut,
    R3ShopSettingsOut,
    R3ShopSettingsUpdate,
    R3TransactionCancelOut,
    R3TransactionCancelRequest,
    R3TransactionCommitRequest,
    R3TransactionOut,
    R3TransactionPreviewOut,
    R3TransactionPreviewRequest,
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
        ctx: ShopContext = Depends(get_current_shop),
    ) -> R3CustomerDetailOut:
        try:
            return service.get_customer_detail(ctx, customer_id)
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

    @router.post("/voice/parse", response_model=R3VoiceParseOut)
    def parse_voice(
        payload: R3VoiceParseRequest,
        ctx: ShopContext = Depends(mutation_dep),
    ) -> R3VoiceParseOut:
        try:
            return service.parse_voice(ctx, payload)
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
        ctx: ShopContext = Depends(get_current_shop),
    ) -> list[R3ReminderLogOut]:
        try:
            return service.list_reminder_logs(ctx, limit=limit)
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

    return router
