# syntax=docker/dockerfile:1

FROM python:3.12-slim AS base

# Bring in uv (Astral's package manager) as a static binary — no pip needed
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install dependencies first so this layer is cached across code changes
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# Now bring in the actual app code
COPY . .
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

# Render sets $PORT at runtime; default to 8000 for local `docker run`
ENV PORT=8000
EXPOSE 8000

# shell form so $PORT gets expanded
CMD gunicorn --preload -w 2 -b 0.0.0.0:$PORT --timeout 120 app:app
