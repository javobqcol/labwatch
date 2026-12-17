# SPDX-License-Identifier: GPL-3.0-or-later
"""Multi-Room classroom isolation engine for labwatch."""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

VALID_MODES = frozenset({"normal", "exam", "attention"})
VALID_MATCH_TYPES = frozenset({"ou", "prefix", "all"})
POWEROFF_TTL_SEC = 120
FOCUS_TTL_SEC = 18


def slugify_room_id(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(raw or "").strip().lower()).strip("-")
    return s[:48] or f"room-{int(time.time())}"


def _write_json_atomic(path: Path, data: Any, mode: int = 0o640) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _normalize_url_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        items = re.split(r"[\r\n,;]+", str(raw or ""))
    out: list[str] = []
    for tok in items:
        t = tok.strip()
        if t and t not in out:
            out.append(t)
    return out


DEFAULT_ROOM: dict[str, Any] = {
    "id": "default",
    "name": "All Workstations",
    "match_type": "all",
    "match_value": "",
    "allowed_groups": [],
    "wol_broadcast": "",
}


class RoomManager:
    """Manages independent classroom definitions (rooms.json) and live state (rooms-state.json)."""

    def __init__(self, rooms_file: str | Path, state_dir: str | Path) -> None:
        self.rooms_file = Path(rooms_file)
        self.state_file = Path(state_dir) / "rooms-state.json"
        self._lock = threading.RLock()
        self._rooms: list[dict[str, Any]] = []
        self._state: dict[str, dict[str, Any]] = {}
        self._focus: dict[str, float] = {}  # host -> expiry monotonic timestamp
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.rooms_file.is_file():
                try:
                    raw = json.loads(self.rooms_file.read_text(encoding="utf-8"))
                    if isinstance(raw, list) and raw:
                        self._rooms = [self._sanitize_room(r) for r in raw if isinstance(r, dict)]
                except Exception:
                    self._rooms = []
            if not self._rooms:
                self._rooms = [dict(DEFAULT_ROOM)]

            if self.state_file.is_file():
                try:
                    st = json.loads(self.state_file.read_text(encoding="utf-8"))
                    if isinstance(st, dict):
                        self._state = st
                except Exception:
                    self._state = {}

    @staticmethod
    def _sanitize_room(spec: dict[str, Any]) -> dict[str, Any]:
        rid = slugify_room_id(spec.get("id") or spec.get("name") or "room")
        mtype = str(spec.get("match_type") or "prefix").strip().lower()
        if mtype not in VALID_MATCH_TYPES:
            mtype = "prefix"
        mval = str(spec.get("match_value") or "").strip()
        groups_raw = spec.get("allowed_groups")
        if isinstance(groups_raw, str):
            groups = [g.strip().lower() for g in groups_raw.split(",") if g.strip()]
        elif isinstance(groups_raw, list):
            groups = [str(g).strip().lower() for g in groups_raw if str(g).strip()]
        else:
            groups = []
        return {
            "id": rid,
            "name": str(spec.get("name") or rid).strip()[:80],
            "match_type": mtype,
            "match_value": mval,
            "allowed_groups": list(dict.fromkeys(groups)),
            "wol_broadcast": str(spec.get("wol_broadcast") or "").strip(),
        }

    def _default_room_state(self) -> dict[str, Any]:
        return {
            "mode": "normal",
            "exam_allowlist": [],
            "mute_speakers": False,
            "message": "",
            "host_overrides": {},
            "poweroff_queue": {},
            "updated_at": "",
            "updated_by": "",
        }

    def _get_room_state_unlocked(self, room_id: str) -> dict[str, Any]:
        st = self._state.setdefault(room_id, self._default_room_state())
        # Prune expired poweroff requests
        now = time.time()
        pq = st.get("poweroff_queue")
        if isinstance(pq, dict):
            st["poweroff_queue"] = {
                h: ts for h, ts in pq.items()
                if isinstance(ts, (int, float)) and (now - float(ts)) <= POWEROFF_TTL_SEC
            }
        else:
            st["poweroff_queue"] = {}
        return st

    def _save_rooms_unlocked(self) -> None:
        _write_json_atomic(self.rooms_file, self._rooms, mode=0o640)

    def _save_state_unlocked(self) -> None:
        _write_json_atomic(self.state_file, self._state, mode=0o640)

    def list_rooms(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for r in self._rooms:
                st = self._get_room_state_unlocked(r["id"])
                out.append({
                    **r,
                    "mode": st.get("mode", "normal"),
                    "exam_allowlist": list(st.get("exam_allowlist") or []),
                    "mute_speakers": bool(st.get("mute_speakers", False)),
                    "message": str(st.get("message") or ""),
                    "host_overrides": dict(st.get("host_overrides") or {}),
                    "pending_poweroff": sorted((st.get("poweroff_queue") or {}).keys()),
                    "updated_at": str(st.get("updated_at") or ""),
                    "updated_by": str(st.get("updated_by") or ""),
                })
            return out

    def get_room(self, room_id: str) -> dict[str, Any] | None:
        for r in self.list_rooms():
            if r["id"] == room_id:
                return r
        return None

    def upsert_room(self, spec: dict[str, Any]) -> dict[str, Any]:
        clean = self._sanitize_room(spec)
        with self._lock:
            idx = next((i for i, r in enumerate(self._rooms) if r["id"] == clean["id"]), None)
            if idx is not None:
                self._rooms[idx] = clean
            else:
                self._rooms.append(clean)
            self._save_rooms_unlocked()
            self._get_room_state_unlocked(clean["id"])
            self._save_state_unlocked()
        return clean

    def delete_room(self, room_id: str) -> bool:
        with self._lock:
            before = len(self._rooms)
            self._rooms = [r for r in self._rooms if r["id"] != room_id]
            if len(self._rooms) == before:
                return False
            if not self._rooms:
                self._rooms = [dict(DEFAULT_ROOM)]
            self._state.pop(room_id, None)
            self._save_rooms_unlocked()
            self._save_state_unlocked()
            return True

    def user_can_access_room(self, role: str, user_groups: set[str], room: dict[str, Any]) -> bool:
        if role == "admin":
            return True
        if role != "teacher":
            return False
        allowed = {g.lower() for g in (room.get("allowed_groups") or []) if g}
        if not allowed:
            return True
        return bool(allowed & {g.lower() for g in user_groups})

    def resolve_host_room(self, host: str, host_ou: str = "") -> dict[str, Any]:
        """Resolve which room owns a workstation: specific OU -> prefix -> 'all' fallback."""
        h_up = str(host or "").strip().upper()
        ou_low = str(host_ou or "").strip().lower()
        with self._lock:
            # 1. Match by OU (most specific / deepest OU wins over parent OUs)
            ou_matches: list[tuple[int, int, dict[str, Any]]] = []
            if ou_low:
                ou_parts = [p.strip() for p in ou_low.split(",") if p.strip()]
                for r in self._rooms:
                    if r["match_type"] == "ou" and r["match_value"]:
                        mv = r["match_value"].strip().lower()
                        if ou_low == mv:
                            ou_matches.append((3, len(mv), r))
                        elif ou_low.endswith("," + mv):
                            ou_matches.append((2, len(mv), r))
                        elif ou_low.startswith(mv + ","):
                            ou_matches.append((2, len(mv), r))
                        elif not mv.startswith("ou=") and f"ou={mv}" in ou_parts:
                            ou_matches.append((1, len(mv), r))
            if ou_matches:
                ou_matches.sort(key=lambda x: (x[0], x[1]), reverse=True)
                return dict(ou_matches[0][2])
            # 2. Match by hostname prefix (longest prefix wins)
            prefix_matches = [
                r for r in self._rooms
                if r["match_type"] == "prefix" and r["match_value"] and h_up.startswith(r["match_value"].upper())
            ]
            if prefix_matches:
                prefix_matches.sort(key=lambda x: len(x["match_value"]), reverse=True)
                return dict(prefix_matches[0])
            # 3. Fallback to 'all' room
            for r in self._rooms:
                if r["match_type"] == "all":
                    return dict(r)
            return dict(self._rooms[0])

    def set_room_mode(
        self,
        room_id: str,
        *,
        mode: str,
        exam_allowlist: Any = None,
        mute_speakers: bool | None = None,
        message: str | None = None,
        actor: str = "",
    ) -> dict[str, Any]:
        m = str(mode or "normal").strip().lower()
        if m not in VALID_MODES:
            raise ValueError(f"Invalid mode: {mode}")
        with self._lock:
            if not any(r["id"] == room_id for r in self._rooms):
                raise KeyError(f"Room '{room_id}' not found")
            st = self._get_room_state_unlocked(room_id)
            st["mode"] = m
            if exam_allowlist is not None:
                st["exam_allowlist"] = _normalize_url_list(exam_allowlist)
            if mute_speakers is not None:
                st["mute_speakers"] = bool(mute_speakers)
                # Toggling room-wide audio mute resets per-host speaker overrides so the whole room follows
                ov_map = st.get("host_overrides") or {}
                for hk in list(ov_map.keys()):
                    if isinstance(ov_map[hk], dict) and "mute_speakers" in ov_map[hk]:
                        ov_map[hk].pop("mute_speakers", None)
                        if not ov_map[hk]:
                            ov_map.pop(hk, None)
            if message is not None:
                st["message"] = str(message).strip()[:240]
            if m == "normal":
                # Clearing room back to normal resets per-host lock/mode overrides (preserves speaker mute)
                ov_map = st.get("host_overrides") or {}
                for hk in list(ov_map.keys()):
                    if isinstance(ov_map[hk], dict):
                        ov_map[hk].pop("mode", None)
                        ov_map[hk].pop("message", None)
                        if not ov_map[hk]:
                            ov_map.pop(hk, None)
            st["updated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            st["updated_by"] = actor
            self._save_state_unlocked()
            return dict(st)

    def set_host_override(
        self,
        room_id: str,
        host: str,
        *,
        mode: str | None = None,
        message: str | None = None,
        mute_speakers: Any = None,
        actor: str = "",
    ) -> dict[str, Any]:
        h_up = str(host or "").strip().upper()
        if not h_up:
            raise ValueError("Missing host")
        with self._lock:
            if not any(r["id"] == room_id for r in self._rooms):
                raise KeyError(f"Room '{room_id}' not found")
            st = self._get_room_state_unlocked(room_id)
            overrides = st.setdefault("host_overrides", {})
            if mode is None and message is None and mute_speakers is None:
                overrides.pop(h_up, None)
            else:
                cur = dict(overrides.get(h_up) or {})
                if mode == "inherit":
                    cur.pop("mode", None)
                    cur.pop("message", None)
                elif mode is not None:
                    m = str(mode).strip().lower()
                    if m not in VALID_MODES:
                        raise ValueError(f"Invalid mode: {mode}")
                    cur["mode"] = m
                if message is not None:
                    cur["message"] = str(message).strip()[:240]
                if mute_speakers == "inherit":
                    cur.pop("mute_speakers", None)
                elif mute_speakers is not None:
                    cur["mute_speakers"] = bool(mute_speakers)
                if cur:
                    overrides[h_up] = cur
                else:
                    overrides.pop(h_up, None)
            st["updated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            st["updated_by"] = actor
            self._save_state_unlocked()
            return dict(overrides)

    def queue_poweroff(self, room_id: str, hosts: list[str], *, actor: str = "") -> list[str]:
        now = time.time()
        queued: list[str] = []
        with self._lock:
            if not any(r["id"] == room_id for r in self._rooms):
                raise KeyError(f"Room '{room_id}' not found")
            st = self._get_room_state_unlocked(room_id)
            pq = st.setdefault("poweroff_queue", {})
            for h in hosts:
                h_up = str(h or "").strip().upper()
                if h_up:
                    pq[h_up] = now
                    queued.append(h_up)
            st["updated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            st["updated_by"] = actor
            self._save_state_unlocked()
        return queued

    def ack_poweroff(self, host: str) -> None:
        h_up = str(host or "").strip().upper()
        if not h_up:
            return
        with self._lock:
            changed = False
            for st in self._state.values():
                pq = st.get("poweroff_queue")
                if isinstance(pq, dict) and h_up in pq:
                    pq.pop(h_up, None)
                    changed = True
            if changed:
                self._save_state_unlocked()

    def set_host_focus(self, host: str, active: bool = True, ttl_sec: float = FOCUS_TTL_SEC) -> bool:
        """Mark/unmark a host as zoomed by a teacher so its agent boosts capture FPS temporarily."""
        h_up = str(host or "").strip().upper()
        if not h_up:
            return False
        now = time.monotonic()
        with self._lock:
            if active:
                self._focus[h_up] = now + max(5.0, float(ttl_sec))
            else:
                self._focus.pop(h_up, None)
        return active

    def is_host_focused(self, host: str) -> bool:
        h_up = str(host or "").strip().upper()
        now = time.monotonic()
        with self._lock:
            exp = self._focus.get(h_up)
            if exp is None:
                return False
            if exp < now:
                self._focus.pop(h_up, None)
                return False
            return True

    def evaluate_host_policy(self, host: str, host_ou: str = "") -> dict[str, Any]:
        """Return effective policy JSON consumed by labwatch-agent on a workstation."""
        h_up = str(host or "").strip().upper()
        room = self.resolve_host_room(h_up, host_ou)
        with self._lock:
            st = self._get_room_state_unlocked(room["id"])
            override = (st.get("host_overrides") or {}).get(h_up) or {}
            mode = override.get("mode") or st.get("mode") or "normal"
            msg = override.get("message") if "message" in override else (st.get("message") or "")
            poweroff = h_up in (st.get("poweroff_queue") or {})
            eff_mute = bool(override["mute_speakers"]) if "mute_speakers" in override else bool(st.get("mute_speakers", False))
            return {
                "ok": True,
                "host": h_up,
                "room_id": room["id"],
                "room_name": room["name"],
                "mode": mode,
                "exam_allowlist": list(st.get("exam_allowlist") or []),
                "mute_speakers": eff_mute,
                "message": str(msg or ""),
                "poweroff": poweroff,
                "focus": self.is_host_focused(h_up),
                "updated_at": str(st.get("updated_at") or ""),
            }
