# """FastAPI application for Enterprise AI Operations Agent."""

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.access import allow, is_cross_site
from app.api.routes import chat, login, orders
from app.config import settings
from app.llm.factory import get_provider
from app.observability import configure_logging, new_request_id, request_id_var
from app.orders import worker
from app.orders.store import OrderError
from app.sandbox import sandbox

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def run_worker(app: FastAPI):
    stop = worker.start()
    yield
    stop.set()


app = FastAPI(title="Enterprise AI Operations Agent", lifespan=run_worker)

app.include_router(login.router)
app.include_router(chat.router)
app.include_router(orders.router)
app.mount("/sandbox", sandbox)


@app.middleware("http")
async def correlate_request(request: Request, call_next):
    request_id = new_request_id(request.headers.get("x-request-id"))
    token = request_id_var.set(request_id)
    started = time.monotonic()
    try:
        response = (JSONResponse({"detail": "Requests from other websites are refused"}, 403)
                    if is_cross_site(request) else await call_next(request))
        response.headers["X-Request-ID"] = request_id
        # Browsers must ask before reusing a page or script, or an update leaves people on the old one.
        response.headers["Cache-Control"] = "no-cache"
        logger.info("request_completed method=%s status=%s duration_ms=%.1f",
                    request.method, response.status_code,
                    (time.monotonic() - started) * 1000)
        return response
    except Exception:
        logger.error("request_failed method=%s duration_ms=%.1f",
                     request.method,
                     (time.monotonic() - started) * 1000)
        raise
    finally:
        request_id_var.reset(token)


@app.exception_handler(OrderError)
def order_error(request: Request, error: OrderError):
    return JSONResponse({"detail": str(error)}, error.status)


@app.get("/health")
def health_check():
    """Health check endpoint."""
    return {"status": "ok"}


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
