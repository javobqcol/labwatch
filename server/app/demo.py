# SPDX-License-Identifier: GPL-3.0-or-later
"""Demo Mode (1-to-N screen broadcast) control plane & WebRTC WHIP/WHEP signaling proxy.

Relies on MediaMTX (MIT, static Go binary) listening on loopback only (127.0.0.1:8889)
for WHIP/WHEP HTTP signaling while media flows over UDP ICE (:8189). No cookies, no CORS,
and no extra TLS certificates required on browsers: signaling is authenticated and proxied
through labwatch-server (:8443).
"""

from __future__ import annotations

import datetime
import hmac
import http.client
import re
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

STREAM_NAME_RE = re.compile(r"^lw_[a-z0-9_-]{1,48}$")
MAX_SIGNAL_BYTES = 64 * 1024  # SDP offers/answers and trickle-ICE fragments are tiny (<4 KiB typical)


def _utc_iso(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_room_slug(room_id: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", str(room_id or "default").lower()).strip("_")
    return (slug or "default")[:28]


@dataclass
class DemoSession:
    room_id: str
    stream: str
    publish_token: str
    view_token: str
    started_by: str
    started_at: float
    expires_at: float
    exclude_hosts: frozenset[str] = frozenset()

    def is_expired(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) >= self.expires_at


class DemoSessionManager:
    """In-memory ephemeral Demo Mode session registry (one active broadcast per room)."""

    def __init__(
        self,
        *,
        mediamtx_bin: str = "/usr/local/bin/mediamtx",
        mediamtx_url: str = "http://127.0.0.1:8889",
        default_ttl_sec: int = 7200,
    ) -> None:
        self.mediamtx_bin = str(mediamtx_bin or "/usr/local/bin/mediamtx")
        self.mediamtx_url = str(mediamtx_url or "http://127.0.0.1:8889").rstrip("/")
        self.default_ttl_sec = max(60, int(default_ttl_sec))
        self._lock = threading.Lock()
        self._by_room: dict[str, DemoSession] = {}
        self._by_stream: dict[str, DemoSession] = {}

    def is_installed(self) -> bool:
        p = Path(self.mediamtx_bin)
        return p.is_file() and p.stat().st_size > 0

    def _prune_expired_locked(self, now: float) -> None:
        expired_rooms = [rid for rid, s in self._by_room.items() if s.is_expired(now)]
        for rid in expired_rooms:
            sess = self._by_room.pop(rid, None)
            if sess:
                self._by_stream.pop(sess.stream, None)

    def start(
        self,
        room_id: str,
        actor: str,
        *,
        exclude_hosts: list[str] | set[str] | tuple[str, ...] | None = None,
        ttl_sec: int | None = None,
    ) -> DemoSession:
        now = time.time()
        ttl = max(60, int(ttl_sec if ttl_sec is not None else self.default_ttl_sec))
        stream = f"lw_{_safe_room_slug(room_id)}_{secrets.token_hex(4)}"
        excluded = frozenset(
            str(h).strip().upper() for h in (exclude_hosts or ()) if str(h or "").strip()
        )
        sess = DemoSession(
            room_id=room_id,
            stream=stream,
            publish_token=secrets.token_urlsafe(24),
            view_token=secrets.token_urlsafe(24),
            started_by=str(actor or ""),
            started_at=now,
            expires_at=now + ttl,
            exclude_hosts=excluded,
        )
        with self._lock:
            self._prune_expired_locked(now)
            prev = self._by_room.pop(room_id, None)
            if prev:
                self._by_stream.pop(prev.stream, None)
            self._by_room[room_id] = sess
            self._by_stream[stream] = sess
        return sess

    def stop(self, room_id: str) -> bool:
        with self._lock:
            self._prune_expired_locked(time.time())
            sess = self._by_room.pop(room_id, None)
            if sess:
                self._by_stream.pop(sess.stream, None)
                return True
            return False

    def get_room_state(self, room_id: str) -> dict[str, Any]:
        with self._lock:
            self._prune_expired_locked(time.time())
            sess = self._by_room.get(room_id)
        if not sess:
            return {"active": False}
        return {
            "active": True,
            "stream": sess.stream,
            "started_by": sess.started_by,
            "started_at": _utc_iso(sess.started_at),
            "expires_at": _utc_iso(sess.expires_at),
            "exclude_hosts": sorted(sess.exclude_hosts),
        }

    def get_agent_directive(self, room_id: str, *, host: str = "") -> dict[str, Any]:
        with self._lock:
            self._prune_expired_locked(time.time())
            sess = self._by_room.get(room_id)
        if not sess:
            return {"active": False}
        if host and str(host).strip().upper() in sess.exclude_hosts:
            return {"active": False}
        return {
            "active": True,
            "stream": sess.stream,
            "started_by": sess.started_by,
            "view_token": sess.view_token,
            "whep_path": f"/api/v1/demo/signal/{sess.stream}/whep",
            "expires_at": _utc_iso(sess.expires_at),
        }

    def validate_signal_token(self, stream: str, direction: str, token: str) -> DemoSession | None:
        if not STREAM_NAME_RE.match(str(stream or "")):
            return None
        d = str(direction or "").lower()
        if d not in ("whip", "whep"):
            return None
        tok = str(token or "").strip()
        if not tok:
            return None
        with self._lock:
            self._prune_expired_locked(time.time())
            sess = self._by_stream.get(stream)
        if not sess:
            return None
        if d == "whip":
            return sess if hmac.compare_digest(tok, sess.publish_token) else None
        if hmac.compare_digest(tok, sess.view_token) or hmac.compare_digest(tok, sess.publish_token):
            return sess
        return None


def rewrite_mediamtx_location(location: str, stream: str, direction: str, token: str = "") -> str:
    """Rewrite MediaMTX Location header so trickle-ICE PATCH/DELETE route back via :8443."""
    loc = str(location or "").strip()
    if not loc:
        return ""
    parsed = urlparse(loc)
    path = parsed.path or loc
    prefix = f"/{stream}/{direction}"
    if path.startswith(prefix):
        suffix = path[len(prefix):]
    else:
        suffix = ""
    rewritten = f"/api/v1/demo/signal/{stream}/{direction}{suffix}"
    if token:
        rewritten = f"{rewritten}?token={token}"
    return rewritten


def proxy_mediamtx_signal(
    mediamtx_url: str,
    *,
    method: str,
    stream: str,
    direction: str,
    subpath: str = "",
    body: bytes = b"",
    content_type: str = "",
    if_match: str = "",
    token_for_location: str = "",
    timeout_sec: float = 8.0,
) -> tuple[int, dict[str, str], bytes]:
    """Forward a WHIP/WHEP HTTP signaling request to loopback MediaMTX."""
    parsed = urlparse(mediamtx_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 8889)
    clean_sub = "/" + subpath.lstrip("/") if subpath else ""
    upstream_path = f"/{stream}/{direction}{clean_sub}"

    headers: dict[str, str] = {}
    if content_type:
        headers["Content-Type"] = content_type
    if if_match:
        headers["If-Match"] = if_match
    if body:
        headers["Content-Length"] = str(len(body))

    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=timeout_sec)
    try:
        conn.request(method.upper(), upstream_path, body=body or None, headers=headers)
        resp = conn.getresponse()
        resp_body = resp.read(MAX_SIGNAL_BYTES)
        out_headers: dict[str, str] = {}
        resp_ct = resp.getheader("Content-Type")
        if resp_ct:
            out_headers["Content-Type"] = resp_ct
        etag = resp.getheader("ETag")
        if etag:
            out_headers["ETag"] = etag
        accept_patch = resp.getheader("Accept-Patch")
        if accept_patch:
            out_headers["Accept-Patch"] = accept_patch
        loc = resp.getheader("Location")
        if loc:
            out_headers["Location"] = rewrite_mediamtx_location(loc, stream, direction, token_for_location)
        return resp.status, out_headers, resp_body
    finally:
        conn.close()
