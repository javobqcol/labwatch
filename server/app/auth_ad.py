# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct Active Directory LDAP/LDAPS authentication for labwatch Teacher Portal.

Teachers authenticate directly against Samba 4 AD (LDAPS or StartTLS) with zero Cockpit
access, zero local Linux accounts, and zero sudo privileges.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .config import LabwatchConfig

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def ldap_escape(value: str) -> str:
    out = []
    for ch in str(value or ""):
        if ch in ("\\", "*", "(", ")", "\x00"):
            out.append(f"\\{ord(ch):02x}")
        else:
            out.append(ch)
    return "".join(out)


def _parse_ldif_groups(ldif: str) -> tuple[str, set[str]]:
    unfolded: list[str] = []
    for raw in ldif.splitlines():
        if raw.startswith(" ") and unfolded:
            unfolded[-1] += raw[1:]
        else:
            unfolded.append(raw)

    display_name = ""
    groups: set[str] = set()
    for line in unfolded:
        if line.startswith("#") or not line.strip():
            continue
        if ":: " in line:
            k, b64 = line.split(":: ", 1)
            try:
                v = base64.b64decode(b64.strip()).decode("utf-8", errors="replace")
            except Exception:
                v = b64.strip()
        elif ": " in line:
            k, v = line.split(": ", 1)
        else:
            continue
        kl = k.strip().lower()
        val = v.strip()
        if kl == "displayname" and not display_name:
            display_name = val
        elif kl == "cn" and not display_name:
            display_name = val
        elif kl == "memberof":
            first = val.split(",", 1)[0]
            if "=" in first:
                groups.add(first.split("=", 1)[1].strip().lower())
    return display_name, groups


@dataclass(frozen=True)
class AuthenticatedUser:
    username: str
    display_name: str
    role: str  # "admin" | "teacher"
    groups: set[str]


class RateLimiter:
    """Simple sliding-window login failure limiter."""

    def __init__(self, max_failures: int = 5, window_sec: float = 60.0) -> None:
        self.max_failures = max_failures
        self.window_sec = window_sec
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def is_blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            arr = [t for t in self._hits.get(key, []) if (now - t) < self.window_sec]
            self._hits[key] = arr
            return len(arr) >= self.max_failures

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            arr = [t for t in self._hits.get(key, []) if (now - t) < self.window_sec]
            arr.append(now)
            self._hits[key] = arr

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


class ADAuthenticator:
    """Authenticates teachers & IT admins directly via Samba AD LDAPS/StartTLS."""

    def __init__(
        self,
        config: LabwatchConfig,
        *,
        ldap_runner: Callable[[list[str], dict[str, str]], tuple[int, str]] | None = None,
    ) -> None:
        self.config = config
        self._runner = ldap_runner or self._exec_ldap
        self.limiter = RateLimiter(max_failures=5, window_sec=60.0)

    def _base_dn(self) -> str:
        return ",".join(f"DC={p}" for p in self.config.domain.split(".") if p)

    def _ldap_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["LC_ALL"] = "C.UTF-8"
        if self.config.ldap_ca_cert and os.path.isfile(self.config.ldap_ca_cert):
            env["LDAPTLS_CACERT"] = self.config.ldap_ca_cert
            env["LDAPTLS_REQCERT"] = "demand"
        else:
            env["LDAPTLS_REQCERT"] = "allow"
        return env

    @staticmethod
    def _exec_ldap(cmd: list[str], env: dict[str, str]) -> tuple[int, str]:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=6, check=False, env=env)
        return proc.returncode, proc.stdout

    def _run_with_password_file(self, base_cmd: list[str], password: str) -> tuple[int, str]:
        fd, pw_path = tempfile.mkstemp(prefix=".lw_pw_", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
        try:
            os.chmod(pw_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(password)
            return self._runner([*base_cmd, "-y", pw_path], self._ldap_env())
        finally:
            try:
                os.unlink(pw_path)
            except OSError:
                pass

    def _normalize_username(self, raw: str) -> str:
        u = str(raw or "").strip()
        if "\\" in u:
            u = u.split("\\", 1)[1]
        if "@" in u:
            u = u.split("@", 1)[0]
        return u.strip()

    def verify_credentials(self, username: str, password: str) -> bool:
        """Verify username + password directly against Active Directory (used for poweroff confirmation)."""
        user = self._normalize_username(username)
        if not user or not password or not USERNAME_RE.match(user):
            return False
        bind_dn = f"{user}@{self.config.domain}"
        cmd = ["ldapwhoami", "-H", self.config.ldap_url, "-x", "-D", bind_dn]
        if self.config.ldap_starttls:
            cmd.append("-ZZ")
        rc, _ = self._run_with_password_file(cmd, password)
        return rc == 0

    def authenticate(
        self,
        username: str,
        password: str,
        *,
        client_ip: str = "",
        extra_room_groups: set[str] | None = None,
    ) -> tuple[AuthenticatedUser | None, int, str]:
        """Authenticate against AD and resolve role ('admin' | 'teacher').

        Returns (user_or_none, http_status, error_code).
        """
        user = self._normalize_username(username)
        if not user or not password or not USERNAME_RE.match(user):
            return None, 400, "invalid_credentials"

        rl_key = f"{client_ip}:{user.lower()}"
        if self.limiter.is_blocked(rl_key):
            return None, 429, "too_many_attempts"

        bind_dn = f"{user}@{self.config.domain}"
        cmd = [
            "ldapsearch", "-H", self.config.ldap_url, "-x",
            "-D", bind_dn,
            "-b", self._base_dn(),
            "-o", "nettimeout=5",
            f"(&(objectClass=user)(sAMAccountName={ldap_escape(user)}))",
            "displayName", "cn", "memberOf",
        ]
        if self.config.ldap_starttls:
            cmd.append("-ZZ")

        rc, stdout = self._run_with_password_file(cmd, password)
        if rc != 0:
            self.limiter.record_failure(rl_key)
            return None, 401, "invalid_credentials"

        self.limiter.clear(rl_key)
        display_name, groups = _parse_ldif_groups(stdout)

        admin_set = {g.lower() for g in self.config.admin_groups}
        teacher_set = {g.lower() for g in self.config.teacher_groups} | {g.lower() for g in (extra_room_groups or set())}

        if user.lower() == "administrator" or (groups & admin_set):
            role = "admin"
        elif groups & teacher_set:
            role = "teacher"
        else:
            return None, 403, "not_authorized_role"

        return AuthenticatedUser(
            username=user,
            display_name=display_name or user,
            role=role,
            groups=groups,
        ), 200, ""
