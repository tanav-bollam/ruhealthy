# RUHealthy web app: Flask behind gunicorn, SQLite in /app/instance (mount a volume there).
# Runs offline: the committed data/ (menus + labels) is baked in and loaded on first start.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FLASK_APP=app:create_app \
    PORT=8000

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY config.yaml ./
COPY scraper ./scraper
COPY app ./app
COPY data ./data

RUN useradd --create-home --uid 10001 ruhealthy \
    && mkdir -p /app/instance \
    && chown ruhealthy:ruhealthy /app/instance
USER ruhealthy
VOLUME ["/app/instance"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz', timeout=4)"

# One worker so the optional background sync thread runs once and SQLite has a single writer process;
# threads handle concurrency. Free hosts set $PORT.
CMD ["sh", "-c", "exec gunicorn --workers 1 --threads 4 --bind 0.0.0.0:${PORT} --access-logfile - 'app:create_app()'"]
