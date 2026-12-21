"""Container health checks (stdlib only, exits 0 when healthy).

    python src/healthcheck.py web   # GET /healthz on the local web server
    python src/healthcheck.py bot   # bot heartbeat file updated recently
"""
import os
import sys
import time
import urllib.request


def check_web() -> bool:
    port = os.getenv("WEB_PORT", "8080")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as response:
            return response.status == 200
    except OSError:
        return False


def check_bot() -> bool:
    path = os.getenv("HEARTBEAT_FILE", "/tmp/alibot-heartbeat")
    max_age = int(os.getenv("HEARTBEAT_MAX_AGE", "300"))
    try:
        return time.time() - os.path.getmtime(path) < max_age
    except OSError:
        return False


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "web"
    checks = {"web": check_web, "bot": check_bot}
    if target not in checks:
        sys.exit(f"Unknown target {target!r}; use 'web' or 'bot'")
    sys.exit(0 if checks[target]() else 1)
