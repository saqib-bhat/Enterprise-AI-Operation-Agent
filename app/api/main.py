# """FastAPI application for Enterprise AI Operations Agent."""

from fastapi import FastAPI

from app.api.routes import chat
from app.config import settings
from app.llm.factory import get_provider

app = FastAPI(title="Enterprise AI Operations Agent")

app.include_router(chat.router)


@app.get("/health")
def health_check():
    """Health check endpoint."""
    return {"status": "ok"}


@app.get("/config")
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
    }
