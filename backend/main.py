"""FastAPI application entrypoint for VoiceKhata.

Serves the REST API under `/api/*` and, when built, serves the compiled Vite
React frontend (`frontend/dist`) on port 3000 with SPA fallback.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

logger = logging.getLogger("voicekhata.ops")

from .auth import (
    AuthConfig,
    AuthService,
    OtpDeliveryProvider,
    SimulatedDevOtpProvider,
    UnconfiguredProductionOtpProvider,
    create_auth_router,
    create_r3_shop_router,
    get_auth_config,
)
from .auth.dependencies import make_current_auth_dependency, make_current_shop_dependency
from .modules.r3_business import R3BusinessService, create_r3_business_router
from .modules.r3_reminders.webhook_router import create_r3_webhooks_router
from .modules.r3_reports import R3ReportsService, create_r3_reports_router
from .modules.r3_team import R3TeamService, create_r3_team_router
from .database import Database
from .db.config import DatabaseConfig, get_database_config
from .db.session import create_db_engine, create_session_factory
from .ledger_service import DuplicateCustomerError, LedgerService, NotFoundError
from .models import VoiceIntent, paise_to_rupees_str
from .reminder_service import ReminderService
from .schemas import (
    CustomerCreate,
    CustomerDetailOut,
    CustomerOut,
    CustomerUpdate,
    DashboardSummary,
    DeleteCustomerOut,
    HealthOut,
    ReminderBatchOut,
    ReminderLogOut,
    ReminderPreviewRequest,
    ShopSettingsOut,
    ShopSettingsUpdate,
    TransactionCreate,
    TransactionOut,
    TtsStatusOut,
    TtsSynthesisRequest,
    VoiceParseRequest,
    VoiceParseResponse,
)
from .tts_service import (
    TtsBusyError,
    TtsSynthesisError,
    TtsUnavailableError,
    get_tts_status,
    synthesize_wav,
)
from .voice_parser import parse_voice_transcript

FRONTEND_DIST_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def create_app(
    db_path: Optional[str] = None,
    shop_name: Optional[str] = None,
    seed_demo: Optional[bool] = None,
    r3_sqlite_path: Optional[str] = None,
    auth_config: Optional[AuthConfig] = None,
    otp_provider: Optional[OtpDeliveryProvider] = None,
) -> FastAPI:
    """Build and configure the FastAPI app (factory supports isolated testing)."""
    resolved_auth = auth_config or get_auth_config()
    resolved_r3_db = get_database_config(
        env=resolved_auth.env,
        sqlite_path=r3_sqlite_path,
        seed_demo=False,
    )
    r3_engine = create_db_engine(resolved_r3_db)
    r3_session_factory = create_session_factory(r3_engine)

    if resolved_r3_db.is_sqlite:
        from alembic import command as alembic_command
        from alembic.config import Config as AlembicConfig
        from sqlalchemy import inspect

        if "alembic_version" not in inspect(r3_engine).get_table_names():
            alembic_cfg = AlembicConfig(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
            alembic_cfg.set_main_option("sqlalchemy.url", resolved_r3_db.database_url)
            alembic_command.upgrade(alembic_cfg, "head")

    resolved_otp_provider: OtpDeliveryProvider
    if otp_provider is not None:
        resolved_otp_provider = otp_provider
    elif resolved_auth.env == "production" or not resolved_auth.allow_simulated_otp:
        resolved_otp_provider = UnconfiguredProductionOtpProvider()
    else:
        inbox_path = (
            resolved_auth.dev_otp_inbox_path
            if resolved_auth.env == "development" and resolved_auth.dev_otp_inbox_enabled
            else None
        )
        resolved_otp_provider = SimulatedDevOtpProvider(
            expose_preview=False,
            inbox_path=inbox_path,
        )

    auth_service = AuthService(
        config=resolved_auth,
        session_factory=r3_session_factory,
        otp_provider=resolved_otp_provider,
    )

    resolved_shop_name = shop_name or os.getenv("VOICEKHATA_SHOP_NAME", "Sri Lakshmi Kirana Store")
    resolved_seed = (
        seed_demo
        if seed_demo is not None
        else os.getenv("VOICEKHATA_SEED_DEMO", "true").lower() in {"1", "true", "yes"}
    )

    legacy_enabled = resolved_auth.legacy_routes_enabled and resolved_auth.env != "production"
    db = Database(db_path=db_path) if legacy_enabled else None
    ledger = LedgerService(db=db) if db is not None else None
    reminders = ReminderService(db=db, shop_name=resolved_shop_name) if db is not None else None

    def _initialize_db() -> None:
        if db is None:
            return
        db.init_schema()
        if resolved_seed:
            db.seed_demo_data_if_empty()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _initialize_db()
        logger.info(
            "VoiceKhata startup complete: env=%s db_dialect=%s auth_mode=%s legacy_routes=%s",
            resolved_auth.env,
            "postgresql" if resolved_r3_db.is_postgresql else "sqlite",
            resolved_auth.auth_mode,
            legacy_enabled,
        )
        yield
        logger.info("VoiceKhata shutdown: env=%s", resolved_auth.env)

    app = FastAPI(
        title="VoiceKhata API",
        description="Voice-first digital credit ledger for Indian kirana shops.",
        version="0.2.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def _security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
        return response

    @app.exception_handler(RequestValidationError)
    async def _redacted_validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        sanitized = [
            {
                "type": err.get("type", "value_error"),
                "loc": err.get("loc", []),
                "msg": err.get("msg", "Invalid input."),
            }
            for err in exc.errors()
        ]
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, content={"detail": sanitized})

    # Ensure schema is ready even if app is called without ASGI lifespan in unit tests
    _initialize_db()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_auth.allowed_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(
        create_auth_router(
            auth_service=auth_service,
            config=resolved_auth,
            session_factory=r3_session_factory,
        )
    )
    app.include_router(
        create_r3_shop_router(
            config=resolved_auth,
            session_factory=r3_session_factory,
        )
    )
    r3_business_service = R3BusinessService(
        session_factory=r3_session_factory,
        auth_config=resolved_auth,
    )
    get_current_shop = make_current_shop_dependency(
        config=resolved_auth,
        session_factory=r3_session_factory,
    )
    get_current_shop_mutation = make_current_shop_dependency(
        config=resolved_auth,
        session_factory=r3_session_factory,
        require_context_headers=True,
    )
    app.include_router(
        create_r3_business_router(
            service=r3_business_service,
            get_current_shop=get_current_shop,
            get_current_shop_mutation=get_current_shop_mutation,
        )
    )
    r3_team_service = R3TeamService(
        session_factory=r3_session_factory,
        invite_secret_key=resolved_auth.auth_secret,
        env=resolved_auth.env,
    )
    get_current_auth = make_current_auth_dependency(
        config=resolved_auth,
        session_factory=r3_session_factory,
    )
    app.include_router(
        create_r3_team_router(
            service=r3_team_service,
            get_current_auth=get_current_auth,
            get_current_shop=get_current_shop,
            get_current_shop_mutation=get_current_shop_mutation,
        )
    )
    r3_reports_service = R3ReportsService(session_factory=r3_session_factory)
    app.include_router(
        create_r3_reports_router(
            service=r3_reports_service,
            get_current_shop=get_current_shop,
        )
    )
    app.include_router(create_r3_webhooks_router(session_factory=r3_session_factory))

    @app.get("/api/health", response_model=HealthOut)
    def health() -> HealthOut:
        if ledger is not None and db is not None:
            customers_count, tx_count = ledger.get_counts()
            return HealthOut(
                status="ok",
                shop_name=resolved_shop_name,
                db_path=db.db_path if resolved_auth.env != "production" else "redacted",
                customers_count=customers_count,
                transactions_count=tx_count,
            )
        return HealthOut(
            status="ok",
            shop_name="VoiceKhata",
            db_path="redacted",
            customers_count=0,
            transactions_count=0,
        )

    @app.get("/api/ready")
    def readiness() -> JSONResponse:
        from alembic.config import Config as AlembicConfig
        from alembic.script import ScriptDirectory

        alembic_cfg = AlembicConfig(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        expected_head = ScriptDirectory.from_config(alembic_cfg).get_current_head()
        sess = r3_session_factory()
        try:
            sess.execute(text("SELECT 1"))
            current_rev = sess.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:
            logger.warning("Readiness check failed: database_unavailable")
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "unavailable", "database": "unavailable", "schema_ready": False},
                headers={"Cache-Control": "no-store"},
            )
        finally:
            sess.close()

        if not current_rev or current_rev != expected_head:
            logger.warning("Readiness check failed: schema_mismatch")
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "unavailable", "database": "ok", "schema_ready": False},
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ready", "database": "ok", "schema_ready": True},
            headers={"Cache-Control": "no-store"},
        )

    if legacy_enabled and ledger is not None and reminders is not None:
        @app.get("/api/dashboard", response_model=DashboardSummary)
        def get_dashboard() -> DashboardSummary:
            return ledger.get_dashboard_summary(shop_name=resolved_shop_name)

        @app.patch("/api/settings", response_model=ShopSettingsOut)
        def update_settings(payload: ShopSettingsUpdate) -> ShopSettingsOut:
            saved = ledger.set_shop_name(payload.shop_name)
            return ShopSettingsOut(shop_name=saved)

        @app.get("/api/customers", response_model=list[CustomerOut])
        def list_customers(
            q: Optional[str] = Query(default=None, description="Search by name or phone"),
            due_only: bool = Query(default=False, description="Only customers with balance > 0"),
        ) -> list[CustomerOut]:
            return ledger.list_customers(query=q, due_only=due_only)

        @app.post(
            "/api/customers",
            response_model=CustomerOut,
            status_code=status.HTTP_201_CREATED,
        )
        def create_customer(payload: CustomerCreate) -> CustomerOut:
            try:
                return ledger.create_customer(payload)
            except DuplicateCustomerError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        @app.get("/api/customers/{customer_id}", response_model=CustomerDetailOut)
        def get_customer_detail(customer_id: int) -> CustomerDetailOut:
            try:
                return ledger.get_customer_detail(customer_id)
            except NotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        @app.patch("/api/customers/{customer_id}", response_model=CustomerOut)
        def update_customer(customer_id: int, payload: CustomerUpdate) -> CustomerOut:
            try:
                return ledger.update_customer(customer_id, payload)
            except NotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        @app.delete("/api/customers/{customer_id}", response_model=DeleteCustomerOut)
        def delete_customer(customer_id: int) -> DeleteCustomerOut:
            try:
                return ledger.delete_customer(customer_id)
            except NotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

        @app.get("/api/transactions", response_model=list[TransactionOut])
        def list_transactions(
            limit: int = Query(default=50, ge=1, le=200),
            customer_id: Optional[int] = Query(default=None, ge=1),
        ) -> list[TransactionOut]:
            return ledger.list_transactions(limit=limit, customer_id=customer_id)

        @app.post(
            "/api/transactions",
            response_model=TransactionOut,
            status_code=status.HTTP_201_CREATED,
        )
        def create_transaction(payload: TransactionCreate) -> JSONResponse | TransactionOut:
            try:
                result = ledger.commit_transaction(payload)
            except NotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            if result.duplicate_prevented:
                return JSONResponse(status_code=status.HTTP_200_OK, content=result.model_dump(mode="json"))
            return result

        @app.post("/api/voice/parse", response_model=VoiceParseResponse)
        def parse_voice(payload: VoiceParseRequest) -> VoiceParseResponse:
            rows = ledger.get_all_customer_rows()
            summary = ledger.get_dashboard_summary(shop_name=resolved_shop_name)
            resp = parse_voice_transcript(
                transcript=payload.transcript,
                language=payload.language,
                customer_rows=rows,
                dashboard_summary=summary,
            )
            if (
                resp.intent == VoiceIntent.TRANSACTION_HISTORY
                and resp.parsed.matched_customer_id is not None
            ):
                txs = ledger.list_transactions(
                    limit=5, customer_id=resp.parsed.matched_customer_id
                )
                resp.recent_transactions = txs
                cust = resp.parsed.customer_name or "Customer"
                bal = resp.parsed.current_balance_display or "₹0"
                if txs:
                    latest = txs[0]
                    if payload.language == "hi-IN":
                        resp.tts_prompt = (
                            f"{cust} के {len(txs)} हालिया लेनदेन: अंतिम {latest.tx_type.lower()} "
                            f"{paise_to_rupees_str(latest.amount_paise)} रुपये। वर्तमान बकाया {paise_to_rupees_str(resp.parsed.current_balance_paise or 0)} रुपये।"
                        )
                    elif payload.language == "te-IN":
                        resp.tts_prompt = (
                            f"{cust} చివరి {len(txs)} లావాదేవీలు: తాజా {latest.tx_type.lower()} "
                            f"{paise_to_rupees_str(latest.amount_paise)} రూపాయలు. ప్రస్తుత బాకీ {paise_to_rupees_str(resp.parsed.current_balance_paise or 0)} రూపాయలు."
                        )
                    else:
                        resp.tts_prompt = (
                            f"{cust} has {len(txs)} recent transaction{'s' if len(txs) != 1 else ''}. "
                            f"Latest: {latest.tx_type.lower()} {latest.amount_display}. "
                            f"Current balance is {bal}."
                        )
                else:
                    resp.tts_prompt = f"{cust} has no transactions recorded yet. Balance is {bal}."
            return resp

        @app.post("/api/reminders/preview", response_model=ReminderBatchOut)
        def preview_reminders(payload: ReminderPreviewRequest) -> ReminderBatchOut:
            return reminders.generate_previews(payload)

        @app.post("/api/reminders/simulate-send", response_model=ReminderBatchOut)
        def simulate_send_reminders(payload: ReminderPreviewRequest) -> ReminderBatchOut:
            return reminders.log_simulated_dispatch(payload)

        @app.get("/api/reminders/logs", response_model=list[ReminderLogOut])
        def list_reminder_logs(limit: int = Query(default=25, ge=1, le=100)) -> list[ReminderLogOut]:
            return reminders.list_logs(limit=limit)

        @app.get("/api/tts/status", response_model=TtsStatusOut)
        def tts_status() -> TtsStatusOut:
            return TtsStatusOut(**get_tts_status())

        @app.post("/api/tts")
        def synthesize_tts_audio(payload: TtsSynthesisRequest) -> Response:
            try:
                wav_bytes, voice = synthesize_wav(payload.text, payload.language)
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            except TtsBusyError as exc:
                raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
            except TtsUnavailableError as exc:
                raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
            except TtsSynthesisError as exc:
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
            return Response(
                content=wav_bytes,
                media_type="audio/wav",
                headers={
                    "Cache-Control": "no-store",
                    "X-VoiceKhata-TTS-Voice": voice,
                },
            )

    # Serve compiled Vite static assets and SPA fallback when frontend/dist exists
    if FRONTEND_DIST_DIR.is_dir():
        assets_dir = FRONTEND_DIST_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found.")
            dist_root = FRONTEND_DIST_DIR.resolve()
            candidate = (dist_root / full_path).resolve()
            if full_path and candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(dist_root / "index.html")

    return app


app = create_app()
