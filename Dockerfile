FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TW_DATA_DIR=/app/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY refresh.py ./

# Run as an unprivileged user; only the data directory is writable.
RUN useradd --create-home --uid 10001 tracker \
    && mkdir -p /app/data \
    && chown tracker:tracker /app/data
USER tracker

EXPOSE 8000

# --proxy-headers so client IPs/scheme are correct behind the host's TLS proxy.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
