FROM eclipse-temurin:17-jre AS jre

FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.10.12 /uv /bin/uv
ENV UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300 UV_HTTP_RETRIES=8
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY docker/worker-requirements.txt /tmp/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python .venv/bin/python -r /tmp/worker-requirements.txt
ARG ICEBERG_VERSION=1.12.0
RUN cd "$(.venv/bin/python -c 'import os, pyspark; print(os.path.dirname(pyspark.__file__))')/jars" \
 && base=https://repo1.maven.org/maven2/org/apache/iceberg \
 && for name in iceberg-spark-runtime-4.1_2.13 iceberg-aws-bundle; do \
      jar="$name-$ICEBERG_VERSION.jar"; \
      curl -fsSL --retry 8 --retry-all-errors -o "$jar" "$base/$name/$ICEBERG_VERSION/$jar" \
      && sum="$(curl -fsSL --retry 8 --retry-all-errors "$base/$name/$ICEBERG_VERSION/$jar.sha1")" \
      && echo "$sum  $jar" | sha1sum -c - || exit 1; \
    done
COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --inexact

FROM python:3.12-slim-bookworm AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends procps tini \
 && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 reflow
COPY --from=jre /opt/java/openjdk /opt/java/openjdk
WORKDIR /app/backend
COPY --from=build --chown=reflow /app/backend /app/backend
COPY demo /app/demo
COPY config /app/config
ENV JAVA_HOME=/opt/java/openjdk PATH=/app/backend/.venv/bin:/opt/java/openjdk/bin:$PATH \
    PYTHONPATH=/app/demo PYTHONUNBUFFERED=1
USER reflow
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "reflow.worker.main"]

# Adds test tools. Used only by scripts/test-stack.sh.
FROM build AS test-deps
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --inexact

FROM runtime AS test
COPY --from=test-deps --chown=reflow /app/backend/.venv /app/backend/.venv
CMD ["pytest", "tests/integration", "-q"]
