FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-cache
ENV PATH="/app/.venv/bin:$PATH"

COPY alembic.ini ./
COPY app ./app
COPY data ./data
COPY vector_store ./vector_store
COPY scripts ./scripts
COPY frontend ./frontend

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
