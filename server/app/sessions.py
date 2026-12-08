# SPDX-License-Identifier: GPL-3.0-or-later
"""HMAC-SHA256 signed session cookies and CSRF tokens for labwatch Teacher Portal."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

COOKIE_NAME = "labwatch_session"


def load_or_create_secret(path: str | Path) -> bytes:
    p = Path(path)
    if p.is_file():
        raw = p.read_text(encoding="utf-8").strip()
        if len(raw) >= 32:
            return raw.encode("utf-8")
    secret = secrets.token_hex(32)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(secret + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except OSError:
        pass
    return secret.encode("utf-8")


class SessionManager:
    """Issues and verifies signed HttpOnly session cookies with embedded CSRF tokens."""

    def __init__(self, secret: bytes, *, ttl_sec: int = 28800, secure_cookie: bool = True) -> None:
        self.secret = secret
        self.ttl_sec = max(300, int(ttl_sec))
        self.secure_cookie = secure_cookie

    def _sign(self, payload_b64: str) -> str:
        return hmac.new(self.secret, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()

    def create_session(self, *, username: str, display_name: str, role: str, groups: set[str]) -> tuple[str, dict[str, Any]]:
        now = int(time.time())
        session_data = {
            "u": username,
            "name": display_name or username,
            "role": role,
            "groups": sorted(groups),
            "csrf": secrets.token_urlsafe(24),
            "iat": now,
            "exp": now + self.ttl_sec,
        }
        raw = json.dumps(session_data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii")
        token = f"{b64}.{self._sign(b64)}"
        return token, session_data

    def verify_token(self, token: str) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        b64, sig = token.rsplit(".", 1)
        expected = self._sign(b64)
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            raw = base64.urlsafe_b64decode(b64.encode("ascii"))
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        if int(data.get("exp") or 0) < int(time.time()):
            return None
        return data

    def build_set_cookie(self, token: str) -> str:
        parts = [
            f"{COOKIE_NAME}={token}",
            "Path=/",
            f"Max-Age={self.ttl_sec}",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if self.secure_cookie:
            parts.append("Secure")
        return "; ".join(parts)

    def build_clear_cookie(self) -> str:
        parts = [f"{COOKIE_NAME}=", "Path=/", "Max-Age=0", "HttpOnly", "SameSite=Strict"]
        if self.secure_cookie:
            parts.append("Secure")
        return "; ".join(parts)

    @staticmethod
    def extract_cookie(cookie_header: str) -> str:
        for chunk in (cookie_header or "").split(";"):
            part = chunk.strip()
            if part.startswith(f"{COOKIE_NAME}="):
                return part[len(COOKIE_NAME) + 1 :].strip()
        return ""
