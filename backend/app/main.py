import contextlib
import logging
import os
import re
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.routes_ai import router as ai_router
from app.api.routes_backtest import router as backtest_router
from app.api.routes_data import router as data_router
from app.api.routes_lab import router as lab_router
from app.api.routes_lab_paper import router as lab_paper_router
from app.api.routes_fno import router as fno_router
from app.api.routes_news import router as news_router
from app.api.routes_paper_trading import router as paper_trading_router
from app.api.routes_plan import router as plan_router
from app.api.routes_portfolio import router as portfolio_router
from app.api.routes_positions import router as positions_router
from app.api.routes_system import router as system_router
from app.api.routes_universe import router as universe_router
from app.api.routes_watchlists import router as watchlists_router
from app.db import init_db
from app.providers.manager import provider_manager
from app.scheduler.jobs import start_scheduler, stop_scheduler
from app.settings import settings
from app.owner_session import router as owner_session_router, valid_owner_bearer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("swing_algo")

security = HTTPBearer(auto_error=False)


def verify_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Security(security),
):
    """Require the configured bearer token on every non-health API route in production.
    Fails closed: if in production (or deployed on cloud hosts like Render), ANY non-whitelisted
    path MUST provide a valid configured owner Bearer token or a revocable
    browser session access grant. If app_token is empty or invalid, all
    protected endpoints are rejected with 401.
    """
    path = request.url.path.lower().rstrip("/")
    # Whitelist of genuinely public health and liveness endpoints for orchestration / uptime probes
    public_paths = {
        "",
        "/",
        "/health",
        "/healthz",
        "/ping",
        "/api",
        "/api/health",
        "/api/healthz",
        "/api/ping",
        "/api/health/db",
    }
    if path in public_paths:
        return True

    if settings.is_production:
        token = (settings.app_token or "").strip()
        if not token or token == "demo-token-change-in-prod":
            raise HTTPException(
                status_code=401,
                detail="Production authentication is not configured. APP_TOKEN must be set.",
            )
        if not valid_owner_bearer(request, credentials):
            raise HTTPException(status_code=401, detail="Invalid or missing API Bearer token")
        return True

    # In development / testing:
    # If a custom APP_TOKEN is configured and credentials are supplied, validate them
    token = (settings.app_token or "").strip()
    if token and token != "demo-token-change-in-prod" and credentials:
        if credentials.credentials.strip() != token:
            raise HTTPException(status_code=401, detail="Invalid API Bearer token")

    return True


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    from app.providers.chart_stream import hub as chart_hub
    chart_hub.startup()
    logger.info("Starting Swing Trading Intelligence Platform Backend...")
    readiness = init_db()
    app.state.db_readiness = readiness
    if readiness.get("status") != "HEALTHY":
        # Keep health/diagnostic endpoints available, but do not start jobs that
        # can fail or write to an unverified database schema.
        logger.warning("Database not ready; background jobs paused until restart with reviewed migrations.")
        try:
            yield
        finally:
            from app.providers.chart_stream import hub as chart_hub
            chart_hub.close()
        return
    if settings.fno_paper_enabled and settings.fno_continuous_observation_enabled:
        from app.fno.continuous_observation import observer
        observer.reset()
        chart_hub.set_observer(observer)

    # Cache instruments in non-blocking background thread on boot so Uvicorn starts immediately
    import threading
    def _async_load_instruments():
        try:
            provider_manager.angelone._load_cached_instruments()
            if not provider_manager.angelone.instrument_map:
                logger.info("Angel One scrip master is empty; fetching latest official instrument list in background...")
                provider_manager.angelone.refresh_instruments()
        except Exception as e:
            logger.warning(f"Initial instrument cache loading warning: {e}")

    threading.Thread(target=_async_load_instruments, daemon=True, name="instrument_loader").start()

    # Start scheduler
    start_scheduler()

    # Recover any interrupted Strategy Lab backtest jobs from prior runs
    try:
        from app.lab.runner import recover_interrupted_jobs
        recover_interrupted_jobs()
    except Exception as e:
        logger.warning(f"Lab job recovery warning: {e}")

    # Startup catch-up for forward paper trading if enabled
    if settings.lab_paper_enabled:
        def _async_lab_catchup():
            try:
                from app.db import transaction_context
                from app.api.routes_lab_paper import run_nightly_evaluation

                with transaction_context() as db:
                    result = run_nightly_evaluation(db=db)
                if result.get("status") == "OK":
                    logger.info("[Lab] Startup catch-up complete (%s studies evaluated).", result.get("successful"))
                else:
                    logger.warning("[Lab] Startup catch-up status: %s (%s/%s succeeded).",
                                   result.get("status"), result.get("successful", 0), result.get("evaluated", 0))
            except Exception as catchup_err:
                logger.warning(f"[Lab] Startup catch-up failed: {catchup_err}")

        threading.Thread(target=_async_lab_catchup, daemon=True, name="lab_paper_catchup").start()

    try:
        yield
    finally:
        from app.providers.chart_stream import hub as chart_hub
        chart_hub.close()
        logger.info("Shutting down background scheduler...")
        stop_scheduler()


app = FastAPI(
    title="Swing Trading Intelligence Platform",
    version="1.0.0",
    description="End-of-day positional swing-trading signal platform for Indian (NSE) and US equities.",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS Middleware
origins = [
    "https://algo-trading-xi-opal.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=r"https://.*\.vercel\.app",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Ensure unhandled exceptions return a JSONResponse inside CORSMiddleware
    so browsers receive CORS headers instead of an opaque CORS error."""
    logger.exception(f"Unhandled error on {request.method} {request.url.path}: {exc}")
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.middleware("http")
async def telemetry_middleware(request: Request, call_next):
    import time
    from app.telemetry import current_route_ctx, tracker

    route = request.url.path
    token = current_route_ctx.set(route)
    start_t = time.perf_counter()
    try:
        response = await call_next(request)
        duration = time.perf_counter() - start_t

        content_length = response.headers.get("content-length")
        bytes_sent = int(content_length) if content_length and content_length.isdigit() else 128
        tracker.record_http(route, response.status_code, bytes_sent, duration)
        return response
    finally:
        current_route_ctx.reset(token)

# Include all API Routers under /api
protected_api = [Depends(verify_token)]
app.include_router(owner_session_router)
app.include_router(system_router, prefix="/api", tags=["System & Settings"], dependencies=protected_api)
app.include_router(plan_router, prefix="/api", tags=["Trade Plan & Signals"], dependencies=protected_api)
app.include_router(watchlists_router, prefix="/api", tags=["Watchlists"], dependencies=protected_api)
app.include_router(positions_router, prefix="/api", tags=["Positions & Journal"], dependencies=protected_api)
app.include_router(portfolio_router, prefix="/api", tags=["Zerodha Portfolio & Valuation"], dependencies=protected_api)
app.include_router(news_router, prefix="/api", tags=["News Intelligence"], dependencies=protected_api)
app.include_router(backtest_router, prefix="/api", tags=["Backtesting & Research"], dependencies=protected_api)
app.include_router(data_router, prefix="/api", tags=["Historical Data & Ingestion"], dependencies=protected_api)
app.include_router(universe_router, prefix="/api", tags=["Universe & Coverage"], dependencies=protected_api)
app.include_router(paper_trading_router, prefix="/api", tags=["Paper Trading & Research"], dependencies=protected_api)
app.include_router(lab_router, dependencies=protected_api)
app.include_router(lab_paper_router, dependencies=protected_api)
app.include_router(fno_router, dependencies=protected_api)
from app.api.routes_chart_stream import router as chart_stream_router
app.include_router(chart_stream_router, dependencies=protected_api)
from app.api.routes_chart_drawings import router as chart_drawings_router
app.include_router(chart_drawings_router, dependencies=protected_api)
app.include_router(ai_router, prefix="/api", tags=["AI Research"], dependencies=protected_api)

# This exact no-op route authenticates with its own QStash signature. The
# ordinary protected API and app lifecycle are unchanged. Disabled by default.
from app.api.routes_qstash_timing import router as qstash_timing_router
app.include_router(qstash_timing_router)
from app.api.routes_qstash_fno import router as qstash_fno_router
app.include_router(qstash_fno_router)

from app.api.routes_web_push import router as push_router, queue_router as push_queue_router
app.include_router(push_router, dependencies=protected_api)
# Exact callback authenticates its own QStash signature; disabled by default.
app.include_router(push_queue_router)


from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

# High-priority, zero-latency health and liveness endpoints for Render/orchestration probes
@app.api_route("/", methods=["GET", "HEAD", "OPTIONS"], tags=["Health"])
def root():
    return {
        "status": "HEALTHY",
        "service": "algo-trading-backend",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/api/health",
        "disclaimer": "Signals are rules-based, not advice. Past/backtested performance does not guarantee future results.",
    }


@app.api_route("/health", methods=["GET", "HEAD", "OPTIONS"], tags=["Health"])
@app.api_route("/healthz", methods=["GET", "HEAD", "OPTIONS"], tags=["Health"])
@app.api_route("/ping", methods=["GET", "HEAD", "OPTIONS"], tags=["Health"])
@app.api_route("/api/healthz", methods=["GET", "HEAD", "OPTIONS"], tags=["Health"])
@app.api_route("/api/ping", methods=["GET", "HEAD", "OPTIONS"], tags=["Health"])
def liveness():
    # Render sets the deployed Git SHA, not a secret or API token. Exposing
    # only a validated SHA makes rollout checks distinguish old healthy builds.
    sha = os.getenv("RENDER_GIT_COMMIT", "")
    return {"status": "HEALTHY", "service": "algo-trading-backend",
            "release_commit": sha.lower() if re.fullmatch(r"[0-9a-fA-F]{40}", sha) else None}


FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    if (FRONTEND_DIST / "assets").exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    if (FRONTEND_DIST / "icons").exists():
        app.mount("/icons", StaticFiles(directory=FRONTEND_DIST / "icons"), name="pwa-icons")

    @app.get("/nitiarc-push-sw.js", include_in_schema=False)
    def pwa_worker():
        return FileResponse(FRONTEND_DIST / "nitiarc-push-sw.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def pwa_manifest():
        return FileResponse(FRONTEND_DIST / "manifest.webmanifest", media_type="application/manifest+json",
                            headers={"Cache-Control": "no-cache"})

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if any(full_path.startswith(p) for p in ("api", "docs", "redoc", "openapi.json", "health", "healthz", "ping")):
            raise HTTPException(status_code=404, detail="Not Found")
        index_file = FRONTEND_DIST / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return {"app": "Swing Trading Intelligence Platform", "status": "Running"}
