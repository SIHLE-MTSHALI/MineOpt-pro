# MineOpt Pro Backend Dockerfile (build context: repository root)
FROM python:3.12-slim

WORKDIR /app

# Install PostgreSQL build/runtime and WeasyPrint native dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi-dev \
    shared-mime-info \
    && rm -rf /var/lib/apt/lists/*

COPY VERSION /app/VERSION
COPY backend/requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY backend/ .

RUN mkdir -p /app/storage/rasters \
    && chmod +x /app/docker-entrypoint.sh \
    && useradd -m -u 1000 appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=5)" || exit 1

ENTRYPOINT ["./docker-entrypoint.sh"]
