# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal JSON i18n loader for the labwatch client agent.

To add a new language, drop ``client/agent/i18n/<lang>.json`` (e.g. ``pt.json``,
``fr.json``, ``es_CO.json``). Falls back cleanly to ``en.json`` when a locale or
translation key is absent.
"""

from __future__ import annotations

import json
import locale
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

I18N_DIR = Path(__file__).resolve().parent / "i18n"


def detect_locale_tag() -> str:
    """Return normalized locale tag like 'es_CO' or 'en_US' (default 'en')."""
    raw = ""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = (os.environ.get(var) or "").strip()
        if val:
            raw = val
            break
    if not raw:
        try:
            lang, _ = locale.getlocale()
            if lang:
                raw = str(lang)
        except Exception:
            pass
    if not raw:
        return "en"
    return raw.split(".", 1)[0].split("@", 1)[0].replace("-", "_").strip() or "en"


@lru_cache(maxsize=16)
def _load_catalog(tag: str) -> dict[str, str]:
    path = I18N_DIR / f"{tag}.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def tr(key: str, *, lang: str | None = None, **kwargs: Any) -> str:
    """Translate ``key`` using ``<lang_REGION>.json`` -> ``<lang>.json`` -> ``en.json``."""
    tag = (lang if lang is not None else detect_locale_tag()).strip()
    candidates = [tag]
    if "_" in tag:
        candidates.append(tag.split("_", 1)[0].lower())
    elif tag.lower() != tag:
        candidates.append(tag.lower())
    if "en" not in candidates:
        candidates.append("en")

    template = key
    for cand in candidates:
        cat = _load_catalog(cand)
        if key in cat:
            template = cat[key]
            break
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template
