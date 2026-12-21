FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY src ./src
COPY prompt.txt .

# Run as an unprivileged user; /data holds the SQLite database volume.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && mkdir -p /data \
    && chown -R app:app /data
USER app

ENV DATABASE_PATH=/data/db.sqlite3 \
    WEB_PORT=8080 \
    HEARTBEAT_FILE=/tmp/alibot-heartbeat

EXPOSE 8080

# Default: the web dashboard behind gunicorn. compose.yaml runs the bot as a
# second service from the same image with `python src/main.py` and RUN_WEB=false.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "src/healthcheck.py", "web"]
CMD ["gunicorn", "--chdir", "src", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "8", \
     "--timeout", "60", "--access-logfile", "-", "wsgi:app"]
