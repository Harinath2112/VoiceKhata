"""FastAPI router for Phase 16 read-only Financial Reports, Analytics, and CSV Exports."""

from __future__ import annotations

from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response as FastApiResponse
from fastapi.responses import Response

from backend.auth.dependencies import ShopContext

from .schemas import (
    CustomerReportItemOut,
    ReportExportType,
    ReportGranularity,
    ReportPreset,
    ReportsBalanceDistributionOut,
    ReportsComparisonOut,
    ReportsCustomersOut,
    ReportsOverviewOut,
    ReportsRemindersOut,
    ReportsTransactionsOut,
    ReportsTrendsOut,
)
from .service import R3ReportError, R3ReportsService


def _no_store(response: FastApiResponse) -> None:
    response.headers["Cache-Control"] = "no-store"


def create_r3_reports_router(
    *,
    service: R3ReportsService,
    get_current_shop: Callable[..., ShopContext],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/r3/reports",
        tags=["r3-reports"],
        dependencies=[Depends(_no_store)],
    )

    @router.get("/overview", response_model=ReportsOverviewOut)
    def get_reports_overview(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsOverviewOut:
        try:
            return service.get_overview(
                ctx, preset=preset, start_date=start_date, end_date=end_date, granularity=granularity
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/comparison", response_model=ReportsComparisonOut)
    def get_reports_comparison(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsComparisonOut:
        try:
            return service.get_comparison(
                ctx, preset=preset, start_date=start_date, end_date=end_date, granularity=granularity
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/trends", response_model=ReportsTrendsOut)
    def get_reports_trends(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsTrendsOut:
        try:
            return service.get_trends(
                ctx, preset=preset, start_date=start_date, end_date=end_date, granularity=granularity
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/customers", response_model=ReportsCustomersOut)
    def get_reports_customers(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        search: Optional[str] = Query(default=None, max_length=100),
        balance_status: Optional[str] = Query(default=None, max_length=20),
        archived_filter: Optional[str] = Query(default=None, max_length=20),
        min_balance_paise: Optional[int] = Query(default=None, ge=0),
        max_balance_paise: Optional[int] = Query(default=None, ge=0),
        sort_by: str = Query(default="closing_balance", max_length=32),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsCustomersOut:
        try:
            return service.get_customers_report(
                ctx,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
                search=search,
                balance_status=balance_status,
                archived_filter=archived_filter,
                min_balance_paise=min_balance_paise,
                max_balance_paise=max_balance_paise,
                sort_by=sort_by,
                limit=limit,
                offset=offset,
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/customers/{customer_id}", response_model=CustomerReportItemOut)
    def get_single_customer_report(
        customer_id: int,
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> CustomerReportItemOut:
        try:
            return service.get_single_customer_report(
                ctx,
                customer_id,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/balance-distribution", response_model=ReportsBalanceDistributionOut)
    def get_balance_distribution(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsBalanceDistributionOut:
        try:
            return service.get_balance_distribution(
                ctx, preset=preset, start_date=start_date, end_date=end_date, granularity=granularity
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/transactions", response_model=ReportsTransactionsOut)
    def get_transactions_report(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        customer_id: Optional[int] = Query(default=None, ge=1),
        tx_type: Optional[str] = Query(default=None, max_length=16),
        source: Optional[str] = Query(default=None, max_length=24),
        search: Optional[str] = Query(default=None, max_length=100),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsTransactionsOut:
        try:
            return service.get_transactions_report(
                ctx,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
                customer_id=customer_id,
                tx_type=tx_type,
                source=source,
                search=search,
                limit=limit,
                offset=offset,
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/reminders", response_model=ReportsRemindersOut)
    def get_reminders_report(
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        channel: Optional[str] = Query(default=None, max_length=16),
        delivery_namespace: Optional[str] = Query(default=None, max_length=16),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> ReportsRemindersOut:
        try:
            return service.get_reminders_report(
                ctx,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
                channel=channel,
                delivery_namespace=delivery_namespace,
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.get("/export")
    def export_report_csv(
        report_type: ReportExportType = Query(default="balances"),
        preset: ReportPreset = Query(default="this_month"),
        start_date: Optional[str] = Query(default=None, max_length=10),
        end_date: Optional[str] = Query(default=None, max_length=10),
        granularity: Optional[ReportGranularity] = Query(default=None),
        customer_id: Optional[int] = Query(default=None, ge=1),
        tx_type: Optional[str] = Query(default=None, max_length=16),
        source: Optional[str] = Query(default=None, max_length=24),
        search: Optional[str] = Query(default=None, max_length=100),
        balance_status: Optional[str] = Query(default=None, max_length=20),
        archived_filter: Optional[str] = Query(default=None, max_length=20),
        channel: Optional[str] = Query(default=None, max_length=16),
        delivery_namespace: Optional[str] = Query(default=None, max_length=16),
        ctx: ShopContext = Depends(get_current_shop),
    ) -> Response:
        try:
            filename, csv_bytes = service.export_csv(
                ctx,
                report_type=report_type,
                preset=preset,
                start_date=start_date,
                end_date=end_date,
                granularity=granularity,
                customer_id=customer_id,
                tx_type=tx_type,
                source=source,
                search=search,
                balance_status=balance_status,
                archived_filter=archived_filter,
                channel=channel,
                delivery_namespace=delivery_namespace,
            )
        except R3ReportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    return router
