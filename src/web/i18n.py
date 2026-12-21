"""Minimal gettext-style translations for the web UI.

Vietnamese source strings are the message keys. English and Chinese
catalogs live in ``translations/<lang>.json``; a missing entry falls back
to the Vietnamese text so the UI never shows an empty label.
"""
import json
import logging
import os
from functools import lru_cache

from flask import has_request_context, request

logger = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "vi"
LANG_COOKIE = "lang"
# code -> (short switch label, full name, value for <html lang>)
LANGUAGES = {
    "vi": ("VI", "Tiếng Việt", "vi"),
    "en": ("EN", "English", "en"),
    "zh": ("中文", "中文", "zh-CN"),
}
_TRANSLATIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "translations")


@lru_cache(maxsize=None)
def load_catalog(lang: str) -> dict:
    if lang not in LANGUAGES:
        return {}
    path = os.path.join(_TRANSLATIONS_DIR, f"{lang}.json")
    if lang == DEFAULT_LANGUAGE and not os.path.exists(path):
        # Vietnamese keys are the source text; vi.json only holds data values.
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        logger.exception("Unable to load translation catalog %s", path)
        return {}
    return {key: value for key, value in data.items() if isinstance(value, str) and value}


def current_language() -> str:
    if not has_request_context():
        return DEFAULT_LANGUAGE
    lang = request.cookies.get(LANG_COOKIE, "")
    return lang if lang in LANGUAGES else DEFAULT_LANGUAGE


def gettext(text: str, **kwargs) -> str:
    translated = load_catalog(current_language()).get(text, text)
    if not kwargs:
        return translated
    try:
        return translated.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        logger.error("Bad placeholders in translation of %r", text)
        return text.format(**kwargs)
