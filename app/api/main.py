# """FastAPI application for Enterprise AI Operations Agent."""

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Thread

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles

from app import monitoring, readiness
from app.agent.graph import run_graph
from app.api.access import allow, is_cross_site
from app.api.routes import admin, chat, login, orders, users
from app.auth.store import WeakPassword
from app.config import settings
from app.llm.factory import get_provider
from app.observability import configure_logging, new_request_id, request_id_var
from app.orders import worker
from app.orders.store import OrderError
from app.sandbox import sandbox

configure_logging()
logger = logging.getLogger(__name__)

# Called by machines every few minutes, and by the dashboard itself.
UNRECORDED = {"/health", "/ready", "/admin/metrics", "/admin/requests"}


def warm_up() -> None:
    """Load the search model, the names in the data and the phrases, so that the first visitor does not wait."""
    try:
        readiness.check()
        run_graph("What was July revenue?")
    except Exception as error:
        logger.warning("warm_up_failed category=%s", type(error).__name__)


@asynccontextmanager
async def run_worker(app: FastAPI):
    stops = [worker.start(), monitoring.start()]
    Thread(target=warm_up, name="warm-up", daemon=True).start()
    yield
    for stop in stops:
        stop.set()
    try:
        monitoring.flush()
    except Exception as error:
        logger.error("request_log_failed category=%s", type(error).__name__)


app = FastAPI(title="Enterprise AI Operations Agent", lifespan=run_worker)

app.include_router(login.router)
app.include_router(chat.router)
app.include_router(orders.router)
app.include_router(admin.router)
app.include_router(users.router)
app.mount("/sandbox", sandbox)


@app.middleware("http")
async def correlate_request(request: Request, call_next):
    request_id = new_request_id(request.headers.get("x-request-id"))
    token = request_id_var.set(request_id)
    trace = monitoring.start_trace()
    started = time.monotonic()
    try:
        if is_cross_site(request):
            response = JSONResponse({"detail": "Requests from other websites are refused"}, 403)
        else:
            try:
                response = await call_next(request)
            except Exception as error:
                # The text of an error can hold a person's words, so only its type and place are kept.
                trace.record_error(error)
                logger.error("request_failed error=%s step=%s at=%s",
                             trace.error_type, trace.error_step, trace.error_at)
                response = JSONResponse({"detail": "Internal server error"}, 500)
        response.headers["X-Request-ID"] = request_id
        # Browsers must ask before reusing a page or script, or an update leaves people on the old one.
        response.headers["Cache-Control"] = "no-cache"
        seconds = time.monotonic() - started
        logger.info("request_completed method=%s status=%s duration_ms=%.1f",
                    request.method, response.status_code, seconds * 1000)
        route = request.scope.get("route")
        if isinstance(route, APIRoute) and route.path not in UNRECORDED:
            monitoring.save(trace, request_id, request.method, route.path, response.status_code, seconds)
        return response
    finally:
        request_id_var.reset(token)


@app.exception_handler(OrderError)
def order_error(request: Request, error: OrderError):
    return JSONResponse({"detail": str(error)}, error.status)


@app.exception_handler(WeakPassword)
def weak_password(request: Request, error: WeakPassword):
    return JSONResponse({"detail": str(error)}, 422)


@app.get("/health")
def health_check():
    """Health check endpoint."""
    return {"status": "ok"}


@app.get("/ready")
def readiness_check(response: Response):
    """Tell whether questions can be answered now. The uptime check calls this."""
    checks = readiness.check()
    response.status_code = 200 if all(checks.values()) else 503
    return {"status": "ready" if all(checks.values()) else "not ready", "checks": checks}


@app.get("/config", dependencies=[Depends(allow("admin"))])
def runtime_config():
    """Expose non-secret runtime diagnostics for deployment troubleshooting."""
    provider = get_provider()
    return {
        "provider": settings.llm_provider,
        "provider_class": type(provider).__name__,
        "groq_api_key_configured": bool(settings.groq_api_key),
        "groq_model": settings.groq_model,
        "database_url_configured": bool(settings.database_url),
        "vector_store_path": settings.vector_store_path,
        "provider_health": provider.health(),
    }


# Mounted last so the API routes above take precedence over the static files.
app.mount(
    "/",
    StaticFiles(directory=Path(__file__).resolve().parents[2] / "frontend", html=True),
    name="frontend",
)
