# Stage 1: Build Frontend
FROM node:20-alpine AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: Production Backend + Static Frontend (Same-Origin)
FROM python:3.12-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000 \
    VOICEKHATA_ENV=production \
    VOICEKHATA_AUTH_MODE=password \
    VOICEKHATA_RESTRICTED_REGISTRATION=true \
    VOICEKHATA_ALLOW_SIMULATED_OTP=false \
    VOICEKHATA_DEV_OTP_INBOX=false \
    VOICEKHATA_LEGACY_ROUTES=false \
    VOICEKHATA_SEED_DEMO=false \
    VOICEKHATA_ENABLE_LIVE_MESSAGING=false

RUN apt-get update \
    && apt-get install -y --no-install-recommends espeak-ng \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir --default-timeout=120 --retries 5 -r ./backend/requirements.txt

COPY alembic.ini ./alembic.ini
COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN addgroup --system voicekhata \
    && adduser --system --ingroup voicekhata voicekhata \
    && chown -R voicekhata:voicekhata /app

USER voicekhata

EXPOSE 10000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '10000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=3)" || exit 1

CMD ["sh", "-c", "exec uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
