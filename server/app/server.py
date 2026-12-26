# SPDX-License-Identifier: GPL-3.0-or-later
"""Unified HTTPS (:8443) server for labwatch Teacher Portal and workstation agent API."""

from __future__ import annotations

import argparse
import datetime
import hmac
import json
import mimetypes
import secrets
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import CONTRACT_VERSION, LABWATCH_VERSION
from .auth_ad import ADAuthenticator
from .config import (
    LabwatchConfig,
    load_access_groups_override,
    sanitize_group_list,
    save_access_groups_override,
)
from .core_client import CoreContractClient
from .demo import MAX_SIGNAL_BYTES, DemoSessionManager, proxy_mediamtx_signal
from .guac_proxy import (
    GUAC_WS_SUBPROTOCOL,
    bridge_websocket_to_guacd,
    connect_guacd,
    handshake_guacd_rdp,
    is_guacd_available,
)
from .remote import RemoteSessionManager, bridge_websocket_to_vnc, compute_ws_accept, connect_vnc_with_retry
from .rooms import RoomManager
from .screens import MAX_JPEG_BYTES, ScreenStore, sanitize_host
from .sessions import SessionManager, load_or_create_secret
from .wol import send_wol


class AuditLogger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(self, action: str, *, actor: str = "", target: str = "", ok: bool = True, ip: str = "", details: dict[str, Any] | None = None) -> None:
        entry: dict[str, Any] = {
            "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "action": action,
            "actor": actor,
            "target": target,
            "ok": bool(ok),
            "source_ip": ip,
        }
        if details:
            entry["details"] = details
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line)
        except OSError:
            pass


class LabwatchContext:
    """Shared dependencies for all HTTP request handler threads."""

    def __init__(
        self,
        config: LabwatchConfig,
        *,
        core_client: CoreContractClient | None = None,
        rooms: RoomManager | None = None,
        screens: ScreenStore | None = None,
        auth: ADAuthenticator | None = None,
        sessions: SessionManager | None = None,
        audit: AuditLogger | None = None,
        remote: RemoteSessionManager | None = None,
        demo: DemoSessionManager | None = None,
        wol_sender=send_wol,
    ) -> None:
        self.config = config
        self.core = core_client or CoreContractClient(config)
        self.rooms = rooms or RoomManager(config.rooms_file, config.state_dir)
        self.screens = screens or ScreenStore(config.screens_dir)
        self.auth = auth or ADAuthenticator(config)
        secret = load_or_create_secret(config.session_secret_file)
        self.sessions = sessions or SessionManager(secret, ttl_sec=config.session_ttl_sec, secure_cookie=config.tls_enabled)
        self.audit = audit or AuditLogger(config.audit_log)
        self.remote = remote or RemoteSessionManager(vnc_port=config.vnc_port, rdp_port=config.rdp_port)
        self.demo = demo or DemoSessionManager(mediamtx_bin=config.mediamtx_bin, mediamtx_url=config.mediamtx_url)
        self.wol_sender = wol_sender
        self._broadcast_lock = threading.Lock()
        self._broadcasts: dict[str, dict[str, Any]] = {}
        self._access_lock = threading.RLock()
        self._access_source = "server.conf"
        override = load_access_groups_override(config.state_dir)
        if override:
            self.config.admin_groups = list(override["admin_groups"])
            self.config.teacher_groups = list(override["teacher_groups"])
            self._access_source = "portal"

    def get_access_groups(self) -> dict[str, Any]:
        with self._access_lock:
            return {
                "admin_groups": list(self.config.admin_groups),
                "teacher_groups": list(self.config.teacher_groups),
                "source": self._access_source,
            }

    def update_access_groups(self, admin_groups_raw: Any, teacher_groups_raw: Any) -> dict[str, Any]:
        admins = sanitize_group_list(admin_groups_raw)
        teachers = sanitize_group_list(teacher_groups_raw)
        if not admins:
            raise ValueError("admin_groups_required")
        with self._access_lock:
            save_access_groups_override(self.config.state_dir, admins, teachers)
            self.config.admin_groups = list(admins)
            self.config.teacher_groups = list(teachers)
            self._access_source = "portal"
            return {
                "admin_groups": list(admins),
                "teacher_groups": list(teachers),
                "source": "portal",
            }

    def publish_broadcast(self, room_id: str, *, kind: str, value: str, targets: list[str] | None = None, ttl_sec: int = 60) -> dict[str, Any]:
        """Queue a one-time instant message or http(s) URL open command for a room (or host subset)."""
        k = str(kind or "").strip().lower()
        val = str(value or "").strip()
        if k not in ("message", "url") or not val:
            raise ValueError("invalid_broadcast")
        if k == "url":
            parsed = urlparse(val)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("invalid_url")
            val = val[:1024]
        else:
            val = val[:500]
        rec = {
            "id": secrets.token_hex(6),
            "kind": k,
            "value": val,
            "targets": {str(h).strip().upper() for h in targets if str(h).strip()} if targets else None,
            "expires_at": time.time() + max(10, int(ttl_sec)),
        }
        with self._broadcast_lock:
            self._broadcasts[room_id] = rec
        return {"id": rec["id"], "kind": k, "value": val}

    def get_broadcast_directive(self, room_id: str, host: str) -> dict[str, Any] | None:
        with self._broadcast_lock:
            rec = self._broadcasts.get(room_id)
            if not rec:
                return None
            if time.time() >= rec["expires_at"]:
                self._broadcasts.pop(room_id, None)
                return None
            targets = rec["targets"]
            if targets is not None and str(host).strip().upper() not in targets:
                return None
            return {"id": rec["id"], "kind": rec["kind"], "value": rec["value"]}

    def read_agent_token(self) -> str:
        p = Path(self.config.agent_token_file)
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8").strip()
            except OSError:
                return ""
        return ""

    def verify_agent_token(self, provided: str) -> bool:
        expected = self.read_agent_token()
        if not expected:
            return False
        return hmac.compare_digest(str(provided or "").strip(), expected)

    def build_room_view(self, room: dict[str, Any], catalog: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Combine Core host catalog + live screen heartbeats for a single room."""
        known = set(catalog.keys()) | set(self.screens.list_known_hosts())
        hosts_out: list[dict[str, Any]] = []
        for h_name in sorted(known):
            meta = catalog.get(h_name) or {
                "host": h_name, "ou_rel": "", "ad_enabled": True, "ip": "", "mac": "", "distro": "", "active_user": "",
            }
            owner_room = self.rooms.resolve_host_room(h_name, meta.get("ou_rel", ""))
            if owner_room["id"] != room["id"]:
                continue
            live = self.screens.get_host_status(h_name)
            override = (room.get("host_overrides") or {}).get(h_name) or {}
            eff_mode = override.get("mode") or room.get("mode") or "normal"
            eff_mute = bool(override["mute_speakers"]) if "mute_speakers" in override else bool(room.get("mute_speakers", False))
            hosts_out.append({
                "host": h_name,
                "ou_rel": meta.get("ou_rel", ""),
                "ip": meta.get("ip", "") or live.get("ip", ""),
                "mac": meta.get("mac", ""),
                "distro": meta.get("distro", ""),
                "ad_enabled": bool(meta.get("ad_enabled", True)),
                "online": live["online"],
                "active_user": live["active_user"] if live["online"] else "",
                "session_state": live["session_state"],
                "effective_mode": eff_mode,
                "effective_mute": eff_mute,
                "override": override,
                "display_scale": live.get("display_scale", 1.0),
                "remote_backend": live.get("remote_backend", ""),
                "has_screen": live["has_screen"],
                "last_seen_ts": live["last_seen_ts"],
                "last_screen_ts": live["last_screen_ts"],
                "pending_poweroff": h_name in (room.get("pending_poweroff") or []),
            })
        return {**room, "hosts": hosts_out, "demo": self.demo.get_room_state(room["id"])}


class LabwatchHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], ctx: LabwatchContext) -> None:
        self.ctx = ctx
        super().__init__(server_address, LabwatchRequestHandler)


class LabwatchRequestHandler(BaseHTTPRequestHandler):
    server: LabwatchHTTPServer

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else ""

    def _send_json(self, payload: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, blob: bytes, content_type: str, status: int = 200, cache_control: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(blob)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(blob)

    def _read_body(self, max_bytes: int = 256 * 1024) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"ok": False, "error": "invalid_content_length"}, 400)
            return None
        if length < 0 or length > max_bytes:
            self._send_json({"ok": False, "error": "payload_too_large"}, 413)
            return None
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self) -> dict[str, Any] | None:
        raw = self._read_body(256 * 1024)
        if raw is None:
            return None
        try:
            data = json.loads(raw.decode("utf-8") if raw else "{}")
        except Exception:
            self._send_json({"ok": False, "error": "invalid_json"}, 400)
            return None
        if not isinstance(data, dict):
            self._send_json({"ok": False, "error": "invalid_json"}, 400)
            return None
        return data

    def _require_session(self, *, require_csrf: bool = False, admin_only: bool = False) -> dict[str, Any] | None:
        tok = SessionManager.extract_cookie(self.headers.get("Cookie", ""))
        sess = self.server.ctx.sessions.verify_token(tok)
        if not sess:
            self._send_json({"ok": False, "error": "unauthorized"}, 401)
            return None
        if require_csrf:
            csrf_hdr = (self.headers.get("X-CSRF-Token") or "").strip()
            if not csrf_hdr or not hmac.compare_digest(csrf_hdr, str(sess.get("csrf") or "")):
                self._send_json({"ok": False, "error": "csrf_invalid"}, 403)
                return None
        if admin_only and sess.get("role") != "admin":
            self._send_json({"ok": False, "error": "admin_required"}, 403)
            return None
        return sess

    def _require_agent(self) -> bool:
        tok = self.headers.get("X-Labwatch-Token") or self.headers.get("X-API-Token") or ""
        if not self.server.ctx.verify_agent_token(tok):
            self._send_json({"ok": False, "error": "invalid_agent_token"}, 401)
            return False
        return True

    def _serve_static_file(self, root_dir: str | Path, rel_path: str, *, cache_control: str = "no-cache") -> None:
        root = Path(root_dir).resolve()
        clean = rel_path.lstrip("/") or "index.html"
        target = (root / clean).resolve()
        if not (target == root or root in target.parents) or not target.is_file():
            self._send_json({"ok": False, "error": "not_found"}, 404)
            return
        if target.suffix.lower() in (".js", ".mjs"):
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix.lower() == ".css":
            ctype = "text/css; charset=utf-8"
        else:
            ctype, _ = mimetypes.guess_type(str(target))
        self._send_bytes(target.read_bytes(), ctype or "application/octet-stream", cache_control=cache_control)

    def _serve_portal_file(self, rel_path: str) -> None:
        self._serve_static_file(self.server.ctx.config.portal_dir, rel_path)

    def _handle_remote_ws(self, room_id: str, host: str, ticket_id: str) -> None:
        ctx = self.server.ctx
        sess = self._require_session()
        if not sess:
            return
        room = ctx.rooms.get_room(room_id)
        if not room:
            self._send_json({"ok": False, "error": "room_not_found"}, 404)
            return
        if not ctx.rooms.user_can_access_room(sess["role"], set(sess.get("groups") or []), room):
            self._send_json({"ok": False, "error": "forbidden"}, 403)
            return
        remote_sess = ctx.remote.validate_ws_ticket(room_id=room_id, host=host, ticket_id=ticket_id)
        if not remote_sess:
            self._send_json({"ok": False, "error": "invalid_or_expired_ticket"}, 403)
            return
        ws_key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        upgrade = (self.headers.get("Upgrade") or "").strip().lower()
        if upgrade != "websocket" or not ws_key:
            self._send_json({"ok": False, "error": "websocket_upgrade_required"}, 426)
            return
        try:
            vnc_sock = connect_vnc_with_retry(remote_sess.host_ip, remote_sess.port, wait_sec=10.0)
        except OSError as exc:
            ctx.audit.record(
                "remote.ws_connect_failed",
                actor=sess["u"], target=f"{room_id}:{host}", ok=False,
                ip=self._client_ip(), details={"host_ip": remote_sess.host_ip, "port": remote_sess.port, "error": str(exc)},
            )
            self._send_json({"ok": False, "error": "vnc_unreachable"}, 502)
            return

        # Complete RFC 6455 HTTP/1.1 101 Switching Protocols handshake
        req_protos = [p.strip().lower() for p in (self.headers.get("Sec-WebSocket-Protocol") or "").split(",") if p.strip()]
        accept = compute_ws_accept(ws_key)
        lines = [
            "HTTP/1.1 101 Switching Protocols",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Accept: {accept}",
        ]
        if "binary" in req_protos:
            lines.append("Sec-WebSocket-Protocol: binary")
        raw_resp = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        self.connection.sendall(raw_resp)
        self.close_connection = True

        ctx.audit.record(
            "remote.ws_connected",
            actor=sess["u"], target=f"{room_id}:{host}", ok=True,
            ip=self._client_ip(), details={"host_ip": remote_sess.host_ip, "port": remote_sess.port},
        )
        try:
            bridge_websocket_to_vnc(
                self.connection,
                vnc_sock,
                on_activity=lambda: ctx.remote.touch(host, ticket_id),
            )
        finally:
            ctx.remote.stop(host, room_id=room_id, ticket_id=ticket_id)

    def _handle_remote_rdp_ws(self, room_id: str, host: str, ticket_id: str) -> None:
        ctx = self.server.ctx
        sess = self._require_session()
        if not sess:
            return
        room = ctx.rooms.get_room(room_id)
        if not room:
            self._send_json({"ok": False, "error": "room_not_found"}, 404)
            return
        if not ctx.rooms.user_can_access_room(sess["role"], set(sess.get("groups") or []), room):
            self._send_json({"ok": False, "error": "forbidden"}, 403)
            return
        remote_sess = ctx.remote.validate_ws_ticket(room_id=room_id, host=host, ticket_id=ticket_id)
        if not remote_sess or remote_sess.protocol != "rdp":
            self._send_json({"ok": False, "error": "invalid_or_expired_ticket"}, 403)
            return
        ws_key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        upgrade = (self.headers.get("Upgrade") or "").strip().lower()
        if upgrade != "websocket" or not ws_key:
            self._send_json({"ok": False, "error": "websocket_upgrade_required"}, 426)
            return

        # Wait briefly until the workstation agent confirms it has started the matching ticket_id
        # (prevents NLA SEC_E_MESSAGE_ALTERED race when reopening before the previous grd session stops).
        deadline = time.time() + 12.0
        while time.time() < (deadline - 2.0):
            cur_tid = ctx.screens.get_host_status(host).get("remote_ticket_id", "")
            if cur_tid == remote_sess.ticket_id:
                break
            time.sleep(0.25)

        guac_sock = None
        conn_id = ""
        gbuf = None
        last_err: Exception = OSError("guacd handshake timeout")
        while time.time() < deadline:
            sock = None
            try:
                sock = connect_guacd(ctx.config.guacd_host, ctx.config.guacd_port, timeout=4.0)
                conn_id, gbuf = handshake_guacd_rdp(
                    sock,
                    hostname=remote_sess.host_ip,
                    port=remote_sess.port,
                    username=remote_sess.username or "labwatch",
                    password=remote_sess.password,
                    view_only=remote_sess.view_only,
                    wait_sec=max(2.0, min(6.0, deadline - time.time())),
                )
                guac_sock = sock
                break
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                time.sleep(0.6)

        if guac_sock is None:
            ctx.audit.record(
                "remote.rdp_connect_failed",
                actor=sess["u"], target=f"{room_id}:{host}", ok=False,
                ip=self._client_ip(), details={"host_ip": remote_sess.host_ip, "port": remote_sess.port, "error": str(last_err)},
            )
            self._send_json({"ok": False, "error": "rdp_unreachable"}, 502)
            return

        req_protos = [p.strip().lower() for p in (self.headers.get("Sec-WebSocket-Protocol") or "").split(",") if p.strip()]
        accept = compute_ws_accept(ws_key)
        lines = [
            "HTTP/1.1 101 Switching Protocols",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Accept: {accept}",
        ]
        if GUAC_WS_SUBPROTOCOL in req_protos:
            lines.append(f"Sec-WebSocket-Protocol: {GUAC_WS_SUBPROTOCOL}")
        self.connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
        self.close_connection = True

        ctx.audit.record(
            "remote.rdp_connected",
            actor=sess["u"], target=f"{room_id}:{host}", ok=True,
            ip=self._client_ip(), details={"host_ip": remote_sess.host_ip, "port": remote_sess.port},
        )
        try:
            bridge_websocket_to_guacd(
                self.connection,
                guac_sock,
                connection_id=conn_id,
                initial_buf=gbuf,
                on_activity=lambda: ctx.remote.touch(host, ticket_id),
            )
        finally:
            ctx.remote.stop(host, room_id=room_id, ticket_id=ticket_id)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        ctx = self.server.ctx

        if path == "/api/v1/health":
            self._send_json({
                "ok": True,
                "service": "labwatch",
                "version": LABWATCH_VERSION,
                "contract_version": CONTRACT_VERSION,
                "domain": ctx.config.domain,
                "org_name": ctx.config.org_name,
                "demo_available": ctx.demo.is_installed(),
                "rdp_available": is_guacd_available(ctx.config.guacd_host, ctx.config.guacd_port),
            })
            return

        if path == "/api/v1/auth/me":
            sess = self._require_session()
            if not sess:
                return
            self._send_json({
                "ok": True,
                "user": {
                    "username": sess["u"],
                    "display_name": sess["name"],
                    "role": sess["role"],
                    "groups": sess.get("groups", []),
                },
                "csrf_token": sess["csrf"],
                "org_name": ctx.config.org_name,
                "domain": ctx.config.domain,
            })
            return

        if path == "/api/v1/agent/policy":
            if not self._require_agent():
                return
            host = sanitize_host(qs.get("host", [""])[0])
            if not host:
                self._send_json({"ok": False, "error": "missing_host"}, 400)
                return
            catalog = ctx.core.get_host_catalog()
            host_ou = (catalog.get(host) or {}).get("ou_rel", "")
            pol = ctx.rooms.evaluate_host_policy(host, host_ou)
            pol["remote"] = ctx.remote.get_agent_directive(host)
            pol["demo"] = ctx.demo.get_agent_directive(str(pol.get("room_id") or ""), host=host)
            bc = ctx.get_broadcast_directive(str(pol.get("room_id") or ""), host)
            if bc:
                pol["broadcast"] = bc
            self._send_json(pol)
            return

        if path == "/api/v1/rooms":
            sess = self._require_session()
            if not sess:
                return
            catalog = ctx.core.get_host_catalog()
            user_groups = set(sess.get("groups") or [])
            visible = [
                ctx.build_room_view(r, catalog)
                for r in ctx.rooms.list_rooms()
                if ctx.rooms.user_can_access_room(sess["role"], user_groups, r)
            ]
            self._send_json({"ok": True, "rooms": visible})
            return

        if path == "/api/v1/core/ous":
            sess = self._require_session(admin_only=True)
            if not sess:
                return
            self._send_json({"ok": True, "ous": ctx.core.get_ous()})
            return

        if path == "/api/v1/core/groups":
            sess = self._require_session(admin_only=True)
            if not sess:
                return
            raw_groups = ctx.core.get_groups(include_system=False)
            groups_out = list(raw_groups)
            if not any(str(g.get("name") or "").strip().lower() == "domain admins" for g in groups_out if isinstance(g, dict)):
                groups_out.insert(0, {"name": "Domain Admins", "description": "Active Directory domain administrators", "is_system": True})
            self._send_json({"ok": True, "groups": groups_out})
            return

        if path == "/api/v1/settings/access":
            sess = self._require_session(admin_only=True)
            if not sess:
                return
            self._send_json({"ok": True, **ctx.get_access_groups()})
            return

        if path.startswith("/api/v1/screens/") and path.endswith(".jpg"):
            sess = self._require_session()
            if not sess:
                return
            host = sanitize_host(unquote(path[len("/api/v1/screens/") : -4]))
            if not host:
                self._send_json({"ok": False, "error": "invalid_host"}, 400)
                return
            catalog = ctx.core.get_host_catalog()
            room = ctx.rooms.resolve_host_room(host, (catalog.get(host) or {}).get("ou_rel", ""))
            if not ctx.rooms.user_can_access_room(sess["role"], set(sess.get("groups") or []), room):
                self._send_json({"ok": False, "error": "forbidden"}, 403)
                return
            blob = ctx.screens.read_screen(host)
            if not blob:
                self._send_json({"ok": False, "error": "not_found"}, 404)
                return
            self._send_bytes(blob, "image/jpeg", cache_control="no-store")
            return

        # WebSocket proxies for interactive remote control:
        #   noVNC: /api/v1/rooms/<room>/remote/<host>/ws?ticket=<id>
        #   guacd: /api/v1/rooms/<room>/remote/<host>/rdp-ws?ticket=<id>
        parts = [p for p in path.split("/") if p]
        if len(parts) == 7 and parts[:3] == ["api", "v1", "rooms"] and parts[4] == "remote" and parts[6] in ("ws", "rdp-ws"):
            room_id = unquote(parts[3])
            host = sanitize_host(unquote(parts[5]))
            ticket_id = qs.get("ticket", [""])[0]
            if not host:
                self._send_json({"ok": False, "error": "invalid_host"}, 400)
                return
            if parts[6] == "rdp-ws":
                self._handle_remote_rdp_ws(room_id, host, ticket_id)
            else:
                self._handle_remote_ws(room_id, host, ticket_id)
            return

        if path.startswith("/novnc/"):
            self._serve_static_file(ctx.config.novnc_dir, path[len("/novnc/") :], cache_control="public, max-age=3600")
            return

        if not path.startswith("/api/"):
            self._serve_portal_file("index.html" if path == "/" else path)
            return

        self._send_json({"ok": False, "error": "not_found"}, 404)

    def _handle_demo_signal(self, method: str, parts: list[str], qs: dict[str, list[str]]) -> None:
        # parts: ["api", "v1", "demo", "signal", <stream>, <whip|whep>, ...]
        ctx = self.server.ctx
        if len(parts) < 6:
            self._send_json({"ok": False, "error": "not_found"}, 404)
            return
        stream = unquote(parts[4])
        direction = unquote(parts[5]).lower()
        subpath = "/".join(unquote(p) for p in parts[6:])
        token = (self.headers.get("X-Demo-Token") or qs.get("token", [""])[0] or "").strip()
        auth_hdr = (self.headers.get("Authorization") or "").strip()
        if not token and auth_hdr.lower().startswith("bearer "):
            token = auth_hdr[7:].strip()

        sess = ctx.demo.validate_signal_token(stream, direction, token)
        if not sess:
            self._send_json({"ok": False, "error": "invalid_demo_token"}, 403)
            return

        body = b""
        if method in ("POST", "PATCH"):
            raw = self._read_body(MAX_SIGNAL_BYTES)
            if raw is None:
                return
            body = raw

        try:
            status, out_headers, resp_body = proxy_mediamtx_signal(
                ctx.config.mediamtx_url,
                method=method,
                stream=stream,
                direction=direction,
                subpath=subpath,
                body=body,
                content_type=self.headers.get("Content-Type", ""),
                if_match=self.headers.get("If-Match", ""),
                token_for_location=token,
            )
        except OSError as exc:
            ctx.audit.record("demo.signal_error", target=f"{stream}/{direction}", ok=False, ip=self._client_ip(), details={"error": str(exc)})
            self._send_json({"ok": False, "error": "mediamtx_unreachable"}, 502)
            return

        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in out_headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        if resp_body:
            self.wfile.write(resp_body)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        ctx = self.server.ctx

        parts_sig = [p for p in path.split("/") if p]
        if len(parts_sig) >= 6 and parts_sig[:4] == ["api", "v1", "demo", "signal"]:
            self._handle_demo_signal("POST", parts_sig, qs)
            return

        # 1. Portal Authentication
        if path == "/api/v1/auth/login":
            body = self._read_json()
            if body is None:
                return
            username = str(body.get("username") or "").strip()
            password = str(body.get("password") or "")
            extra_groups: set[str] = set()
            for r in ctx.rooms.list_rooms():
                extra_groups.update(r.get("allowed_groups") or [])
            user, status, err = ctx.auth.authenticate(
                username, password, client_ip=self._client_ip(), extra_room_groups=extra_groups,
            )
            if not user:
                ctx.audit.record("auth.login", actor=username, ok=False, ip=self._client_ip(), details={"error": err})
                self._send_json({"ok": False, "error": err}, status)
                return
            tok, sess = ctx.sessions.create_session(
                username=user.username, display_name=user.display_name, role=user.role, groups=user.groups,
            )
            ctx.audit.record("auth.login", actor=user.username, ok=True, ip=self._client_ip(), details={"role": user.role})
            self._send_json(
                {
                    "ok": True,
                    "user": {"username": user.username, "display_name": user.display_name, "role": user.role},
                    "csrf_token": sess["csrf"],
                },
                200,
                extra_headers={"Set-Cookie": ctx.sessions.build_set_cookie(tok)},
            )
            return

        if path == "/api/v1/auth/logout":
            self._send_json({"ok": True}, 200, extra_headers={"Set-Cookie": ctx.sessions.build_clear_cookie()})
            return

        # 2. Workstation Agent Endpoints
        if path == "/api/v1/agent/heartbeat":
            if not self._require_agent():
                return
            body = self._read_json()
            if body is None:
                return
            host = sanitize_host(str(body.get("host") or ""))
            if not host:
                self._send_json({"ok": False, "error": "missing_host"}, 400)
                return
            if body.get("ack_poweroff"):
                ctx.rooms.ack_poweroff(host)
            hb = ctx.screens.record_heartbeat(
                host,
                ip=self._client_ip(),
                active_user=str(body.get("active_user") or ""),
                session_state=str(body.get("session_state") or ""),
                mode=str(body.get("mode") or "normal"),
                agent_version=str(body.get("agent_version") or ""),
                display_scale=body.get("display_scale", 1.0),
                remote_backend=str(body.get("remote_backend") or ""),
                remote_ticket_id=str(body.get("remote_ticket_id") or ""),
            )
            self._send_json({"ok": True, "heartbeat": hb})
            return

        if path == "/api/v1/agent/screen":
            if not self._require_agent():
                return
            host = sanitize_host(qs.get("host", [""])[0] or self.headers.get("X-Labwatch-Host", ""))
            if not host:
                self._send_json({"ok": False, "error": "missing_host"}, 400)
                return
            blob = self._read_body(MAX_JPEG_BYTES)
            if blob is None:
                return
            if not ctx.screens.save_screen(host, blob):
                self._send_json({"ok": False, "error": "invalid_jpeg"}, 400)
                return
            self._send_json({"ok": True, "host": host, "bytes": len(blob)})
            return

        # 3. Teacher / Admin Portal Mutations (require session + CSRF)
        if path == "/api/v1/settings/access":
            sess = self._require_session(require_csrf=True, admin_only=True)
            if not sess:
                return
            body = self._read_json()
            if body is None:
                return
            try:
                updated = ctx.update_access_groups(body.get("admin_groups"), body.get("teacher_groups"))
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
                return
            ctx.audit.record(
                "settings.access_update",
                actor=sess["u"],
                target="access-groups",
                ok=True,
                ip=self._client_ip(),
                details={"admin_groups": updated["admin_groups"], "teacher_groups": updated["teacher_groups"]},
            )
            self._send_json({"ok": True, **updated})
            return

        if path == "/api/v1/rooms":
            sess = self._require_session(require_csrf=True, admin_only=True)
            if not sess:
                return
            body = self._read_json()
            if body is None:
                return
            room = ctx.rooms.upsert_room(body)
            ctx.audit.record("room.upsert", actor=sess["u"], target=room["id"], ok=True, ip=self._client_ip())
            self._send_json({"ok": True, "room": room})
            return

        parts = [p for p in path.split("/") if p]
        # /api/v1/rooms/<room_id>/<action>[/...]
        if len(parts) >= 5 and parts[:3] == ["api", "v1", "rooms"]:
            sess = self._require_session(require_csrf=True)
            if not sess:
                return
            room_id = unquote(parts[3])
            action = parts[4]
            room = ctx.rooms.get_room(room_id)
            if not room:
                self._send_json({"ok": False, "error": "room_not_found"}, 404)
                return
            if not ctx.rooms.user_can_access_room(sess["role"], set(sess.get("groups") or []), room):
                self._send_json({"ok": False, "error": "forbidden"}, 403)
                return
            body = self._read_json()
            if body is None:
                return

            if action == "mode":
                try:
                    st = ctx.rooms.set_room_mode(
                        room_id,
                        mode=str(body.get("mode") or "normal"),
                        exam_allowlist=body.get("exam_allowlist"),
                        mute_speakers=body.get("mute_speakers"),
                        message=body.get("message"),
                        actor=sess["u"],
                    )
                except ValueError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                    return
                ctx.audit.record("room.mode", actor=sess["u"], target=room_id, ok=True, ip=self._client_ip(), details={"mode": st["mode"]})
                self._send_json({"ok": True, "state": st})
                return

            if action == "focus":
                host = sanitize_host(str(body.get("host") or ""))
                if not host:
                    self._send_json({"ok": False, "error": "invalid_host"}, 400)
                    return
                active = bool(body.get("active", True))
                ctx.rooms.set_host_focus(host, active=active)
                self._send_json({"ok": True, "host": host, "focus": active})
                return

            if action == "demo" and len(parts) == 6 and parts[5] in ("start", "stop"):
                sub = parts[5]
                if sub == "stop":
                    stopped = ctx.demo.stop(room_id)
                    ctx.audit.record("demo.stop", actor=sess["u"], target=room_id, ok=True, ip=self._client_ip())
                    self._send_json({"ok": True, "room_id": room_id, "stopped": stopped})
                    return
                if not ctx.demo.is_installed():
                    self._send_json({"ok": False, "error": "demo_not_installed"}, 503)
                    return
                raw_excl = body.get("exclude_hosts")
                excl = [sanitize_host(str(h)) for h in raw_excl if sanitize_host(str(h))] if isinstance(raw_excl, list) else []
                dsess = ctx.demo.start(room_id, sess["u"], exclude_hosts=excl)
                ctx.audit.record(
                    "demo.start", actor=sess["u"], target=room_id, ok=True,
                    ip=self._client_ip(), details={"stream": dsess.stream, "exclude_hosts": sorted(dsess.exclude_hosts)},
                )
                self._send_json({
                    "ok": True,
                    "room_id": room_id,
                    "stream": dsess.stream,
                    "publish_token": dsess.publish_token,
                    "view_token": dsess.view_token,
                    "exclude_hosts": sorted(dsess.exclude_hosts),
                    "whip_path": f"/api/v1/demo/signal/{dsess.stream}/whip",
                    "whep_path": f"/api/v1/demo/signal/{dsess.stream}/whep",
                })
                return

            if action == "remote" and len(parts) == 6 and parts[5] in ("start", "stop"):
                sub = parts[5]
                host = sanitize_host(str(body.get("host") or ""))
                if not host:
                    self._send_json({"ok": False, "error": "invalid_host"}, 400)
                    return
                catalog = ctx.core.get_host_catalog()
                view = ctx.build_room_view(room, catalog)
                host_entry = next((h for h in view["hosts"] if h["host"] == host), None)
                if not host_entry:
                    self._send_json({"ok": False, "error": "host_not_in_room"}, 404)
                    return
                if sub == "stop":
                    stopped = ctx.remote.stop(host, room_id=room_id)
                    ctx.audit.record("remote.stop", actor=sess["u"], target=f"{room_id}:{host}", ok=True, ip=self._client_ip())
                    self._send_json({"ok": True, "host": host, "stopped": stopped})
                    return
                host_ip = str(host_entry.get("ip") or "").strip()
                if not host_ip:
                    self._send_json({"ok": False, "error": "host_ip_unknown"}, 409)
                    return
                view_only = bool(body.get("view_only", False))
                rdp_ok = is_guacd_available(ctx.config.guacd_host, ctx.config.guacd_port)
                guac_js_ok = (Path(ctx.config.portal_dir) / "vendor" / "guacamole-common.min.js").is_file()
                req_proto = str(body.get("protocol") or "").strip().lower()
                host_backend = str(host_entry.get("remote_backend") or "").strip().lower()
                use_rdp = bool(rdp_ok and guac_js_ok and (req_proto == "rdp" or host_backend == "grd-rdp"))
                protocol = "rdp" if use_rdp else "vnc"
                rsess = ctx.remote.start_or_refresh(
                    host=host, room_id=room_id, actor=sess["u"], host_ip=host_ip, view_only=view_only, protocol=protocol,
                )
                ctx.audit.record(
                    "remote.start", actor=sess["u"], target=f"{room_id}:{host}", ok=True,
                    ip=self._client_ip(),
                    details={"host_ip": host_ip, "port": rsess.port, "protocol": rsess.protocol, "view_only": rsess.view_only},
                )
                novnc_ok = (Path(ctx.config.novnc_dir) / "core" / "rfb.js").is_file()
                self._send_json({
                    "ok": True,
                    "host": host,
                    "protocol": rsess.protocol,
                    "ticket_id": rsess.ticket_id,
                    "port": rsess.port,
                    "username": rsess.username,
                    "password": rsess.password,
                    "view_only": rsess.view_only,
                    "ws_path": f"/api/v1/rooms/{room_id}/remote/{host}/ws?ticket={rsess.ticket_id}",
                    "rdp_ws_path": f"/api/v1/rooms/{room_id}/remote/{host}/rdp-ws?ticket={rsess.ticket_id}" if rsess.protocol == "rdp" else "",
                    "display_scale": float(host_entry.get("display_scale") or 1.0),
                    "novnc_available": novnc_ok,
                    "rdp_available": rdp_ok and guac_js_ok,
                })
                return

            if action == "hosts" and len(parts) == 7 and parts[6] == "override":
                host = sanitize_host(unquote(parts[5]))
                if not host:
                    self._send_json({"ok": False, "error": "invalid_host"}, 400)
                    return
                try:
                    ov = ctx.rooms.set_host_override(
                        room_id,
                        host,
                        mode=body.get("mode"),
                        message=body.get("message"),
                        mute_speakers=body.get("mute_speakers"),
                        actor=sess["u"],
                    )
                except ValueError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                    return
                ctx.audit.record("host.override", actor=sess["u"], target=f"{room_id}:{host}", ok=True, ip=self._client_ip())
                self._send_json({"ok": True, "host_overrides": ov})
                return

            if action == "broadcast":
                raw_hosts = body.get("hosts")
                targets = [sanitize_host(str(h)) for h in raw_hosts if sanitize_host(str(h))] if isinstance(raw_hosts, list) and raw_hosts else None
                try:
                    bc = ctx.publish_broadcast(
                        room_id,
                        kind=str(body.get("kind") or "message"),
                        value=str(body.get("value") or ""),
                        targets=targets,
                    )
                except ValueError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                    return
                ctx.audit.record(
                    "room.broadcast", actor=sess["u"], target=room_id, ok=True,
                    ip=self._client_ip(), details={"kind": bc["kind"], "targets": targets or "all"},
                )
                self._send_json({"ok": True, "broadcast": bc})
                return

            if action == "wol":
                catalog = ctx.core.get_host_catalog()
                view = ctx.build_room_view(room, catalog)
                req_hosts = body.get("hosts")
                wanted = {sanitize_host(h) for h in req_hosts} if isinstance(req_hosts, list) and req_hosts else None
                bcast = room.get("wol_broadcast") or ctx.config.wol_broadcast
                sent, skipped = [], []
                for h_info in view["hosts"]:
                    if wanted is not None and h_info["host"] not in wanted:
                        continue
                    mac = h_info.get("mac") or ""
                    if not mac:
                        skipped.append(h_info["host"])
                        continue
                    try:
                        ctx.wol_sender(mac, broadcast=bcast)
                        sent.append(h_info["host"])
                    except Exception:
                        skipped.append(h_info["host"])
                ctx.audit.record("room.wol", actor=sess["u"], target=room_id, ok=True, ip=self._client_ip(), details={"sent": len(sent)})
                self._send_json({"ok": True, "sent": sent, "skipped": skipped})
                return

            if action == "poweroff":
                password = str(body.get("password") or "")
                if not ctx.auth.verify_credentials(sess["u"], password):
                    ctx.audit.record("room.poweroff", actor=sess["u"], target=room_id, ok=False, ip=self._client_ip(), details={"reason": "bad_password"})
                    self._send_json({"ok": False, "error": "password_verification_failed"}, 403)
                    return
                catalog = ctx.core.get_host_catalog()
                view = ctx.build_room_view(room, catalog)
                room_host_names = {h["host"] for h in view["hosts"]}
                req_hosts = body.get("hosts")
                if isinstance(req_hosts, list) and req_hosts:
                    targets = [sanitize_host(h) for h in req_hosts if sanitize_host(h) in room_host_names]
                else:
                    targets = sorted(room_host_names)
                queued = ctx.rooms.queue_poweroff(room_id, targets, actor=sess["u"])
                ctx.audit.record("room.poweroff", actor=sess["u"], target=room_id, ok=True, ip=self._client_ip(), details={"hosts": queued})
                self._send_json({"ok": True, "queued": queued})
                return

        self._send_json({"ok": False, "error": "not_found"}, 404)

    def do_PATCH(self) -> None:
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        qs = parse_qs(parsed.query)
        if len(parts) >= 6 and parts[:4] == ["api", "v1", "demo", "signal"]:
            self._handle_demo_signal("PATCH", parts, qs)
            return
        self._send_json({"ok": False, "error": "not_found"}, 404)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        qs = parse_qs(parsed.query)
        ctx = self.server.ctx

        if len(parts) >= 6 and parts[:4] == ["api", "v1", "demo", "signal"]:
            self._handle_demo_signal("DELETE", parts, qs)
            return

        if len(parts) == 4 and parts[:3] == ["api", "v1", "rooms"]:
            sess = self._require_session(require_csrf=True, admin_only=True)
            if not sess:
                return
            room_id = unquote(parts[3])
            deleted = ctx.rooms.delete_room(room_id)
            ctx.audit.record("room.delete", actor=sess["u"], target=room_id, ok=deleted, ip=self._client_ip())
            self._send_json({"ok": deleted}, 200 if deleted else 404)
            return

        self._send_json({"ok": False, "error": "not_found"}, 404)


def create_server(config: LabwatchConfig, ctx: LabwatchContext | None = None) -> LabwatchHTTPServer:
    srv = LabwatchHTTPServer((config.bind_host, config.port), ctx or LabwatchContext(config))
    if config.tls_enabled:
        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ssl_ctx.load_cert_chain(certfile=config.tls_cert, keyfile=config.tls_key)
        srv.socket = ssl_ctx.wrap_socket(srv.socket, server_side=True)
    return srv


def main() -> int:
    parser = argparse.ArgumentParser(description="labwatch unified HTTPS Teacher Portal & Agent API server")
    parser.add_argument("--config", default=None, help="Path to /etc/labwatch/server.conf")
    args = parser.parse_args()
    cfg = LabwatchConfig.from_files(args.config)
    srv = create_server(cfg)
    proto = "https" if cfg.tls_enabled else "http"
    print(f"labwatch-server v{LABWATCH_VERSION} listening on {proto}://{cfg.bind_host}:{cfg.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
