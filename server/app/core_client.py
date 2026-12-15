# SPDX-License-Identifier: GPL-3.0-or-later
"""Contract v1 client for consuming linux-ad-gpo Core API (/api/v1/*) with extension:read token."""

from __future__ import annotations

import json
import ssl
import threading
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from .config import LabwatchConfig


class CoreContractClient:
    """Queries linux-ad-gpo Core API without duplicating AD directory or MAC inventory."""

    def __init__(self, config: LabwatchConfig, *, cache_ttl: float = 10.0) -> None:
        self.config = config
        self.cache_ttl = max(0.0, float(cache_ttl))
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[float, Any]] = {}

    def _read_token(self) -> str:
        p = Path(self.config.core_token_file)
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8").strip()
            except OSError:
                return ""
        return ""

    def _ssl_context(self, url: str) -> ssl.SSLContext | None:
        if not url.startswith("https://"):
            return None
        ca = Path(self.config.ca_cert)
        if ca.is_file():
            return ssl.create_default_context(cafile=str(ca))
        return ssl.create_default_context()

    def _get_json(self, path: str, *, timeout: float = 4.0) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(path)
            if cached is not None and (now - cached[0]) < self.cache_ttl:
                return cached[1]

        url = f"{self.config.core_api_url}{path}"
        headers: dict[str, str] = {}
        tok = self._read_token()
        if tok:
            headers["X-API-Token"] = tok
        try:
            req = Request(url, headers=headers, method="GET")
            with urlopen(req, timeout=timeout, context=self._ssl_context(url)) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict):
                with self._lock:
                    self._cache[path] = (now, data)
                return data
        except Exception:
            with self._lock:
                stale = self._cache.get(path)
                if stale is not None:
                    return stale[1]
        return None

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def get_inventory(self) -> list[dict[str, Any]]:
        data = self._get_json("/api/v1/inventory")
        if data and isinstance(data.get("hosts"), list):
            return data["hosts"]
        return []

    def get_computers(self) -> list[dict[str, Any]]:
        data = self._get_json("/api/v1/directory/computers")
        if data and isinstance(data.get("computers"), list):
            return data["computers"]
        return []

    def get_ous(self) -> list[dict[str, Any]]:
        data = self._get_json("/api/v1/directory/ous")
        if data and isinstance(data.get("ous"), list):
            return data["ous"]
        return []

    def get_groups(self, *, include_system: bool = False) -> list[dict[str, Any]]:
        path = "/api/v1/directory/groups?include_system=1" if include_system else "/api/v1/directory/groups"
        data = self._get_json(path)
        if data and isinstance(data.get("groups"), list):
            return data["groups"]
        return []

    def get_host_catalog(self) -> dict[str, dict[str, Any]]:
        """Merge AD computer OU metadata with Core inventory (IP/MAC/distro/active_user)."""
        catalog: dict[str, dict[str, Any]] = {}
        for comp in self.get_computers():
            name = str(comp.get("name") or "").strip().upper()
            if not name or comp.get("is_dc"):
                continue
            catalog[name] = {
                "host": name,
                "ou_rel": str(comp.get("ou_rel") or ""),
                "dn": str(comp.get("dn") or ""),
                "ad_enabled": bool(comp.get("enabled", True)),
                "ip": "",
                "mac": "",
                "distro": "",
                "active_user": "",
            }

        for inv in self.get_inventory():
            name = str(inv.get("host") or "").strip().upper()
            if not name:
                continue
            entry = catalog.setdefault(name, {
                "host": name,
                "ou_rel": "",
                "dn": "",
                "ad_enabled": True,
                "ip": "",
                "mac": "",
                "distro": "",
                "active_user": "",
            })
            entry["ip"] = str(inv.get("ip") or entry["ip"])
            entry["mac"] = str(inv.get("mac") or entry["mac"]).upper()
            entry["distro"] = str(inv.get("distro") or entry["distro"])
            entry["active_user"] = str(inv.get("active_user") or entry["active_user"])
            entry["core_updated_at"] = str(inv.get("updated_at") or inv.get("timestamp") or "")
        return catalog
