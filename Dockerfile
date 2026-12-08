FROM python:3.12-slim

# Install Stockfish (Debian package puts the binary at /usr/games/stockfish)
RUN apt-get update && apt-get install -y --no-install-recommends stockfish \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Install dependencies (leverages layer cache when only source changes)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Copy source
COPY . .

# Put the venv on PATH so uvicorn is available without `uv run`
ENV PATH="/app/.venv/bin:$PATH"

# Cloud Run sets $PORT; default to 8080 to match Cloud Run's default
ENV PORT=8080

CMD uvicorn app:app --host 0.0.0.0 --port ${PORT:-8080}
