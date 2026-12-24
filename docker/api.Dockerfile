FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.10.12 /uv /bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_HTTP_TIMEOUT=120 UV_HTTP_RETRIES=8
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

FROM python:3.12-slim-bookworm
RUN useradd --create-home --uid 10001 reflow
WORKDIR /app/backend
COPY --from=build /app/backend /app/backend
COPY demo /app/demo
COPY config /app/config
ENV PATH=/app/backend/.venv/bin:$PATH PYTHONPATH=/app/demo PYTHONUNBUFFERED=1
USER reflow
EXPOSE 8400
CMD ["uvicorn", "reflow.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8400"]
