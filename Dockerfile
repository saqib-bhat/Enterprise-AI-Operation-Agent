FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-cache
ENV PATH="/app/.venv/bin:$PATH"

# The search model is part of the image, so a server never waits for a download or depends on Hugging Face.
ENV HF_HOME=/app/models
COPY app/rag/embeddings.py /tmp/model/
RUN cd /tmp/model && python -c "from embeddings import get_model; get_model()"
ENV HF_HUB_OFFLINE=1

COPY alembic.ini ./
COPY app ./app
COPY data ./data
COPY vector_store ./vector_store
COPY scripts ./scripts
COPY frontend ./frontend

EXPOSE 8000

# Updates the tables and loads changed data files first. If that fails, the server does not start, and the host
# keeps the previous version running.
CMD ["sh", "-c", "export PORT=${PORT:-8000} && export PURCHASING_URL=${PURCHASING_URL:-http://127.0.0.1:$PORT/sandbox} && python scripts/initialize_database.py --changed && exec uvicorn app.api.main:app --host 0.0.0.0 --port $PORT"]
