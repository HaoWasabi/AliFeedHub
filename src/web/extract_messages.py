"""List every translatable message key used by the web UI.

Run ``python src/web/extract_messages.py`` to print keys that are missing
from the English or Chinese catalogs.
"""
import json
import re
import sys
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent
SRC_DIR = WEB_DIR.parent

# _('...') / _("...") in templates, _t("...") in Python.
_TEMPLATE_CALL = re.compile(r"""\b_\(\s*(['"])((?:(?!\1).)+)\1""")
_PY_CALL = re.compile(r"""\b_t\(\s*(['"])((?:(?!\1).)+)\1""")

# Keys produced at runtime (data values rendered through _()).
DYNAMIC_KEYS = {
    "Active", "Pending",
    "Đang diễn ra", "Sắp diễn ra", "Hết hạn", "chờ duyệt",
    "thanh toán lỗi", "tạm ngưng", "đã hủy", "hết hạn",
}


def collect_keys() -> set:
    keys = set(DYNAMIC_KEYS)
    for template in (WEB_DIR / "templates").rglob("*.html"):
        keys.update(m.group(2) for m in _TEMPLATE_CALL.finditer(template.read_text(encoding="utf-8")))
    for source in (WEB_DIR / "app.py",):
        keys.update(m.group(2) for m in _PY_CALL.finditer(source.read_text(encoding="utf-8")))
    return keys


def missing_keys(lang: str) -> list:
    path = WEB_DIR / "translations" / f"{lang}.json"
    catalog = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return sorted(k for k in collect_keys() if not catalog.get(k))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--all" in sys.argv:
        print(json.dumps(sorted(collect_keys()), ensure_ascii=False, indent=1))
    else:
        total_missing = 0
        for lang in ("en", "zh"):
            missing = missing_keys(lang)
            total_missing += len(missing)
            print(f"{lang}: {len(missing)} missing")
            for key in missing:
                print("  ", key)
        sys.exit(1 if total_missing else 0)
