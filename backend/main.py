"""
Main FastAPI application for the AI Agents Platform Dashboard API.
"""

import logging
import os
from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from .router_registry import register_routers
from .capabilities import capabilities

# Import security layer
from .security import (
    CorrelationIdMiddleware,
    RateLimiterMiddleware,
    authenticate_request,
    http_exception_handler,
    generic_exception_handler,
)
from .security.tokens import validate_token_configuration

# Import dependencies for startup/shutdown
import asyncio
from .dependencies import init_services, shutdown_services
from .channel_trigger_worker import run as run_channel_trigger_worker
from .dag_approval_worker import run as run_dag_approval_worker
from .channel_approval_worker import run as run_channel_approval_worker
from .slack_socket_worker import run as run_slack_socket_worker
from .telegram_polling_worker import run as run_telegram_polling_worker
from .workflow_session_worker import run as run_workflow_session_worker
from .dependencies import get_db_manager
from storage.postgres_oidc import PostgresIdentityStore


def _postgres_ready(db):
    from deploy.oidc_profile import profile
    db.check_identity(profile())


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    # Startup: refuse to serve with a missing/weak JWT secret (no built-in fallback key).
    validate_token_configuration()
    db = get_db_manager()
    if isinstance(db, PostgresIdentityStore):
        _postgres_ready(db)
        yield
        return
    stop_channel_worker = asyncio.Event()
    channel_worker = None
    approval_worker = None
    card_worker = None
    polling_worker = None
    socket_worker = None
    workflow_session_worker = None
    try:
        await init_services()
        channel_worker = asyncio.create_task(run_channel_trigger_worker(stop_channel_worker))
        approval_worker = asyncio.create_task(run_dag_approval_worker(stop_channel_worker))
        card_worker = asyncio.create_task(run_channel_approval_worker(stop_channel_worker))
        polling_worker = asyncio.create_task(run_telegram_polling_worker(stop_channel_worker))
        socket_worker = asyncio.create_task(run_slack_socket_worker(stop_channel_worker))
        workflow_session_worker = asyncio.create_task(run_workflow_session_worker(stop_channel_worker))
        yield
    finally:
        stop_channel_worker.set()
        if channel_worker is not None:
            await channel_worker
        if approval_worker is not None:
            await approval_worker
        if card_worker is not None:
            await card_worker
        if polling_worker is not None:
            await polling_worker
        if socket_worker is not None:
            await socket_worker
        if workflow_session_worker is not None:
            await workflow_session_worker
        await shutdown_services()


# Create FastAPI app
app = FastAPI(
    title="AI Agents Platform API",
    description="REST API for managing AI agents, projects, skills, and tasks",
    version="0.1.0",
    lifespan=lifespan
)

# Exception handlers for uniform error structures
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(Exception, generic_exception_handler)

# Configure Middlewares (Order: Correlation -> RateLimiter -> CORS)
def _cors_origins():
    """Explicit origins only; a wildcard is never combined with credentials."""
    raw = os.getenv("PLATFORM_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    if "*" in origins:
        logging.getLogger(__name__).warning("Ignoring '*' in PLATFORM_CORS_ORIGINS; list exact origins.")
    return [o for o in origins if o != "*"]


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(RateLimiterMiddleware)
app.add_middleware(CorrelationIdMiddleware)

# Auth dependencies for protected routes
auth_deps = [Depends(authenticate_request)]

# Optional module imports are isolated by the composition root.
if isinstance(get_db_manager(), PostgresIdentityStore):
    from .api.postgres_installation import register
    register(app)
else:
    register_routers(app)


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "message": "AI Agents Platform API",
        "version": "0.1.0",
        "docs": "/docs"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}

@app.get("/api/v1/capabilities", dependencies=auth_deps)
async def capability_status():
    """Report sanitized availability separately from execution state."""
    return {"capabilities": capabilities.snapshot()}


@app.get("/health/ready")
async def core_readiness():
    """Required-core readiness; optional inference/provider availability is separate."""
    from .dependencies import get_db_manager
    from fastapi.responses import JSONResponse
    try:
        db = get_db_manager()
        if isinstance(db, PostgresIdentityStore):
            _postgres_ready(db)
            return {"status": "ready", "backend": "postgres", "scope": "identity-and-catalog"}
        with db._get_connection() as connection:
            connection.execute("SELECT 1")
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ready"}
