FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install runtime dependencies from lockfile first for layer caching
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project

# Copy application code, templates, and reference data
COPY app ./app
COPY templates ./templates
COPY data ./data

ENV PATH="/app/.venv/bin:$PATH" \
    EXTRACTOR_PROVIDER=auto \
    TRIAGE_DB_PATH=/app/data/triage.db

EXPOSE 8000

CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
