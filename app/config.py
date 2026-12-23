import secrets
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    llm_provider: Literal["mock", "groq"] = "mock"
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-20b"
    api_url: str = "http://127.0.0.1:8000"
    # Browsers send a secure cookie only over HTTPS. Turn this off for plain http on your own computer.
    cookie_secure: bool = True
    # Shows buttons that open a shared demo account without a password.
    demo_login: bool = False
    chat_requests_per_minute: int = Field(default=10, ge=1, le=1000)
    # Kept below the 100 requests a day of a free Groq key. Past it, the agent uses its rules only.
    model_calls_per_day: int = Field(default=90, ge=0)
    # Hours between automatic checks for low stock. 0 turns them off; people can always ask.
    low_stock_check_hours: int = Field(default=0, ge=0, le=720)
    # Where approved orders are sent. The app serves a sandbox under /sandbox for this.
    purchasing_url: str = "http://127.0.0.1:8000/sandbox"
    # With the built-in sandbox a random key is enough. Set one if several server processes share the work.
    purchasing_api_key: str = Field(default_factory=lambda: secrets.token_urlsafe(32), min_length=16)
    # The application role: owns the tables, loads data and stores users and orders.
    database_url: str = "postgresql+psycopg://ops:ops@127.0.0.1:5432/operations"
    # The role that answers questions. It can only read the three business tables.
    readonly_database_url: str = "postgresql+psycopg://ops_reader:ops_reader@127.0.0.1:5432/operations"
    vector_store_path: str = "./vector_store"
    log_level: Literal["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    max_output_tokens: int = 512
    request_timeout: int = Field(default=30, ge=1, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_verification_attempts: int = Field(default=2, ge=0, le=5)
    sql_max_rows: int = Field(default=1000, ge=1, le=10000)
    sql_execution_timeout_ms: int = Field(default=5000, ge=10, le=60000)
    agent_max_steps: int = Field(default=8, ge=1, le=32)
    tool_execution_timeout: float = Field(default=60.0, gt=0, le=300)

    @field_validator("database_url", "readonly_database_url")
    @classmethod
    def use_postgres(cls, value: str) -> str:
        """Hosts hand out postgres:// or postgresql:// addresses; SQLAlchemy needs the driver name too."""
        scheme, separator, rest = value.partition("://")
        if not separator or scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
            raise ValueError("must be a postgresql:// address")
        return f"postgresql+psycopg://{rest}"

    # Ignore unknown keys so an .env file with a removed setting still loads.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
