from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    llm_provider: Literal["mock", "groq"] = "mock"
    groq_api_key: str | None = None
    groq_model: str = "llama-3.1-8b-instant"
    api_url: str = "http://127.0.0.1:8000"
    approval_database_url: str = "sqlite:///./data/approvals.db"
    approval_api_token: str | None = None
    approval_submit_token: str | None = None
    database_url: str = "sqlite:///./data/operations.db"
    vector_store_path: str = "./vector_store"
    log_level: Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    max_llm_requests_per_session: int = 10
    max_output_tokens: int = 512
    request_timeout: int = Field(default=30, ge=1, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_verification_attempts: int = Field(default=2, ge=0, le=5)
    sql_max_rows: int = Field(default=1000, ge=1, le=10000)
    sql_execution_timeout_ms: int = Field(default=5000, ge=10, le=60000)
    agent_max_steps: int = Field(default=8, ge=1, le=32)
    tool_execution_timeout: float = Field(default=60.0, gt=0, le=300)

    # Ignore unknown keys so an .env file with a removed setting still loads.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
