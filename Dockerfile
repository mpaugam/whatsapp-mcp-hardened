# One image, two commands: `whatsapp-bridge` (Go, whatsmeow) and `whatsapp-mcp-server` (Python, FastMCP).
# See docker-compose.example.yml for how to run them as two hardened containers.

# --- Go bridge (CGO for SQLite) ---
FROM golang:1.26-bookworm AS bridge
WORKDIR /src
COPY whatsapp-bridge/go.mod whatsapp-bridge/go.sum ./
RUN go mod download && go mod verify
COPY whatsapp-bridge/ ./
RUN CGO_ENABLED=1 go build -trimpath -ldflags "-s -w" -o /out/whatsapp-bridge .

# --- Python MCP server ---
FROM python:3.12-slim-bookworm AS mcp
COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY whatsapp-mcp-server/pyproject.toml whatsapp-mcp-server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --python /usr/local/bin/python3
COPY whatsapp-mcp-server/*.py ./

# --- runtime ---
FROM python:3.12-slim-bookworm
# ffmpeg is off by default: it would parse media sent by anyone, in the container that holds
# the bridge token. Without it view_media passes images under 4 MB through unscaled and cannot
# show video frames. --build-arg WITH_FFMPEG=1 adds downscaling, video frames, audio conversion.
ARG WITH_FFMPEG=0
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates tzdata \
 && if [ "$WITH_FFMPEG" = "1" ]; then apt-get install -y --no-install-recommends ffmpeg; fi \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --user-group --no-create-home --home-dir /data app \
 && mkdir -p /data/store /data/outbox /data/audit \
 && chown -R 10001:10001 /data && chmod 700 /data/store /data/outbox /data/audit
COPY --from=bridge /out/whatsapp-bridge /usr/local/bin/whatsapp-bridge
COPY --from=mcp /app /app
RUN printf '#!/bin/sh\nexec python /app/main.py "$@"\n' > /usr/local/bin/whatsapp-mcp-server \
 && chmod 755 /usr/local/bin/whatsapp-mcp-server

# Safe defaults; override per container.
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WHATSAPP_DB_PATH=/data/store/messages.db \
    WHATSMEOW_DB_PATH=/data/store/whatsapp.db \
    WHATSAPP_MEDIA_ROOTS=/data/outbox \
    WHATSAPP_MCP_AUDIT_LOG=/data/audit/sends.jsonl \
    WHATSAPP_MCP_READ_ONLY=1 \
    WHATSAPP_TRANSCRIPTION_PROVIDER=none \
    WEBHOOK_ENABLED=false \
    WHATSAPP_AUTO_DOWNLOAD_MEDIA=false \
    WHATSAPP_LOG_LEVEL=INFO

USER 10001:10001
# The bridge keeps its databases in ./store relative to the working directory.
WORKDIR /data
CMD ["whatsapp-mcp-server"]
