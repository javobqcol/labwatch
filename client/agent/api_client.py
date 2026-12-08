# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTPS client for labwatch-server (:8443) agent endpoints."""

from __future__ import annotations

import json
import ssl
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .config import ClientConfig


class LabwatchApiClient:
    def __init__(self, config: ClientConfig) -> None:
        self.config = config

    def _read_token(self) -> str:
        p = Path(self.config.token_file)
        try:
            return p.read_text(encoding="utf-8").strip() if p.is_file() else ""
        except OSError:
            return ""

    def _ssl_ctx(self, url: str) -> ssl.SSLContext | None:
        if not url.startswith("https://"):
            return None
        ca = Path(self.config.ca_cert)
        if ca.is_file():
            return ssl.create_default_context(cafile=str(ca))
        return ssl.create_default_context()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        hdrs = dict(extra or {})
        tok = self._read_token()
        if tok:
            hdrs["X-Labwatch-Token"] = tok
        return hdrs

    def fetch_policy(self, host: str, *, timeout: float = 3.0) -> dict[str, Any] | None:
        url = f"{self.config.server_url}/api/v1/agent/policy?{urlencode({'host': host})}"
        try:
            req = Request(url, headers=self._headers(), method="GET")
            with urlopen(req, timeout=timeout, context=self._ssl_ctx(url)) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and data.get("ok"):
                return data
        except Exception:
            return None
        return None

    def send_heartbeat(self, payload: dict[str, Any], *, timeout: float = 3.0) -> bool:
        url = f"{self.config.server_url}/api/v1/agent/heartbeat"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            req = Request(url, data=body, headers=self._headers({"Content-Type": "application/json"}), method="POST")
            with urlopen(req, timeout=timeout, context=self._ssl_ctx(url)) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False

    def upload_screen(self, host: str, jpeg_bytes: bytes, *, timeout: float = 4.0) -> bool:
        if not jpeg_bytes:
            return False
        url = f"{self.config.server_url}/api/v1/agent/screen?{urlencode({'host': host})}"
        try:
            req = Request(
                url,
                data=jpeg_bytes,
                headers=self._headers({"Content-Type": "image/jpeg", "X-Labwatch-Host": host}),
                method="POST",
            )
            with urlopen(req, timeout=timeout, context=self._ssl_ctx(url)) as resp:
                return 200 <= resp.status < 300
        except Exception:
            return False
