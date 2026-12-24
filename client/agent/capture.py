# SPDX-License-Identifier: GPL-3.0-or-later
"""Wayland/X11 screen capture helper for labwatch user session agent."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

MAX_UPLOAD_BYTES = 500 * 1024


def _resize_jpeg_if_available(src_path: Path, max_width: int, quality: int) -> bytes:
    """Resize/compress image using Pillow or ImageMagick if installed, else return raw JPEG."""
    try:
        from PIL import Image  # type: ignore[import-not-found]
        import io

        with Image.open(src_path) as im:
            im = im.convert("RGB")
            if im.width > max_width:
                ratio = max_width / float(im.width)
                im = im.resize((max_width, max(1, int(im.height * ratio))))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=quality, optimize=True)
            return buf.getvalue()
    except Exception:
        pass

    conv = shutil.which("magick") or shutil.which("convert")
    if conv:
        out_jpg = src_path.with_suffix(".resized.jpg")
        try:
            subprocess.run(
                [conv, str(src_path), "-resize", f"{max_width}x>", "-quality", str(quality), str(out_jpg)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
            )
            if out_jpg.is_file() and out_jpg.stat().st_size > 0:
                return out_jpg.read_bytes()
        finally:
            out_jpg.unlink(missing_ok=True)

    return src_path.read_bytes() if src_path.is_file() else b""


def _capture_gnome_dbus(out_png: Path) -> bool:
    """Capture GNOME Wayland desktop via session-bus-only labwatch-capture@labwatch extension."""
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return False
    res = subprocess.run(
        [
            gdbus, "call", "--session",
            "--dest", "org.labwatch.Capture",
            "--object-path", "/org/labwatch/Capture",
            "--method", "org.labwatch.Capture.Screenshot",
            str(out_png),
        ],
        capture_output=True, text=True, timeout=5, check=False,
    )
    if res.returncode != 0 or "true" not in (res.stdout or "").lower():
        return False
    return out_png.is_file() and out_png.stat().st_size > 0


def _capture_x11(out_png: Path) -> bool:
    """Fallback X11 root capture (used only when running on X11, never on Wayland)."""
    sess_type = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    if sess_type == "wayland" or (os.environ.get("WAYLAND_DISPLAY") and sess_type != "x11"):
        return False
    if not os.environ.get("DISPLAY"):
        return False
    if shutil.which("import"):
        res = subprocess.run(
            ["import", "-window", "root", str(out_png)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
        )
        if res.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
            return True
    if shutil.which("scrot"):
        res = subprocess.run(
            ["scrot", "-o", str(out_png)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
        )
        if res.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
            return True
    return False


def capture_screen_jpeg(*, focus: bool = False) -> bytes:
    """Capture active desktop (KDE Plasma, wlroots, GNOME Wayland extension, or X11) into a compact JPEG."""
    max_width = 1280 if focus else 800
    quality = 80 if focus else 68

    tmp_dir = Path(tempfile.mkdtemp(prefix="lw_cap_"))
    try:
        raw_path = tmp_dir / "screen.jpg"
        png_path = tmp_dir / "screen.png"
        captured = False

        if shutil.which("spectacle"):
            res = subprocess.run(
                ["spectacle", "-b", "-n", "-f", "-o", str(raw_path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
            )
            captured = res.returncode == 0 and raw_path.is_file() and raw_path.stat().st_size > 0

        if not captured and shutil.which("grim"):
            res = subprocess.run(
                ["grim", "-t", "jpeg", "-q", str(quality), str(raw_path)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
            )
            if res.returncode == 0 and raw_path.is_file() and raw_path.stat().st_size > 0:
                captured = True
            else:
                res2 = subprocess.run(["grim", str(png_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
                if res2.returncode == 0 and png_path.is_file():
                    raw_path = png_path
                    captured = True

        if not captured and _capture_gnome_dbus(png_path):
            raw_path = png_path
            captured = True

        if not captured and _capture_x11(png_path):
            raw_path = png_path
            captured = True

        if not captured:
            return b""

        blob = _resize_jpeg_if_available(raw_path, max_width=max_width, quality=quality)
        if not blob.startswith(b"\xff\xd8\xff"):
            return b""
        if len(blob) > MAX_UPLOAD_BYTES:
            blob = _resize_jpeg_if_available(raw_path, max_width=480, quality=40)
        return blob if len(blob) <= MAX_UPLOAD_BYTES else b""
    finally:
        for p in tmp_dir.glob("*"):
            p.unlink(missing_ok=True)
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass
