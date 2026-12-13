FROM debian:trixie-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /service
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates python3-requests && rm -rf /var/lib/apt/lists/*

FROM base AS web
RUN apt-get update && apt-get install -y --no-install-recommends \
    gunicorn python3-flask python3-qrcode && rm -rf /var/lib/apt/lists/*
COPY goyimstore/ goyimstore/
USER 10001:10001
CMD ["gunicorn", "-b", "0.0.0.0:8080", "--threads", "8", "--workers", "2", "--timeout", "240", "goyimstore.web:app"]

FROM base AS worker
RUN apt-get update && apt-get install -y --no-install-recommends \
    aapt apksigner openjdk-21-jdk-headless python3-xxhash && rm -rf /var/lib/apt/lists/*
COPY goyimstore/ goyimstore/
USER 10001:10001
CMD ["python3", "-m", "goyimstore.catalog"]
