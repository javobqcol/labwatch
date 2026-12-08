# SPDX-License-Identifier: GPL-3.0-or-later
"""Fullscreen Attention Mode lock overlay for KDE Plasma 6 user sessions."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def run_overlay(state_file: str, default_msg: str = "Attention Mode — Please look at the front of the classroom.") -> int:
    st_path = Path(state_file)

    def _still_attention() -> tuple[bool, str]:
        try:
            data = json.loads(st_path.read_text(encoding="utf-8"))
            mode = str(data.get("mode") or "normal").lower()
            msg = str(data.get("message") or "").strip() or default_msg
            return mode == "attention", msg
        except Exception:
            return False, default_msg

    try:
        import tkinter as tk
    except Exception:
        return 1

    root = tk.Tk()
    root.title("LabWatch — Attention Mode")
    root.configure(bg="#0b1120")
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.protocol("WM_DELETE_WINDOW", lambda: None)

    frame = tk.Frame(root, bg="#0b1120")
    frame.place(relx=0.5, rely=0.5, anchor="center")

    tk.Label(
        frame, text="LABWATCH · ATTENTION", font=("Sans", 18, "bold"), fg="#f87171", bg="#0b1120",
    ).pack(pady=(0, 14))
    lbl_msg = tk.Label(
        frame, text=default_msg, font=("Sans", 24, "bold"), fg="#f8fafc", bg="#0b1120", wraplength=900, justify="center",
    )
    lbl_msg.pack()

    def _poll() -> None:
        active, msg = _still_attention()
        if not active:
            root.destroy()
            return
        lbl_msg.config(text=msg)
        root.lift()
        root.after(1500, _poll)

    _poll()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sf = sys.argv[1] if len(sys.argv) > 1 else "/run/labwatch/state.json"
    raise SystemExit(run_overlay(sf))
