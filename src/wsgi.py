"""WSGI entry point for production.

    gunicorn --chdir src --bind 0.0.0.0:8080 --workers 1 --threads 8 wsgi:app

Run a single worker process (with threads): admin login throttling and the
OAuth token cache live in process memory.
"""
import logging
import os

from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(name)s [%(levelname)s] %(message)s",
)

from web.app import app  # noqa: E402

__all__ = ["app"]
