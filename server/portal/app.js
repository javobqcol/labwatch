/* SPDX-License-Identifier: GPL-3.0-or-later */
(() => {
  "use strict";

  const SUPPORTED_LANGS = ["en", "es"];
  let I18N = {};
  let LANG_PREF = localStorage.getItem("labwatch_lang") || "auto";
  let USER = null;
  let CSRF = "";
  let ROOMS = [];
  let CURRENT_ROOM_ID = localStorage.getItem("labwatch_room") || "";
  let GRID_COLS = Number(localStorage.getItem("labwatch_cols") || "4");
  if (![2, 3, 4, 5].includes(GRID_COLS)) GRID_COLS = 4;
  const SELECTED_HOSTS = new Set();
  let POLL_TIMER = null;
  let ZOOM_STATE = null; // { roomId, host, imgTimer, focusTimer }
  let REMOTE_STATE = null; // { roomId, host, rfb, keepTimer }

  const $ = (id) => document.getElementById(id);

  function t(key, vars = {}) {
    let s = I18N[key] || key;
    for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, String(v));
    return s;
  }

  function detectLang() {
    const raw = (navigator.language || "en").toLowerCase().split(/[-_]/)[0];
    return SUPPORTED_LANGS.includes(raw) ? raw : "en";
  }

  function isEs() {
    return (LANG_PREF === "auto" ? detectLang() : LANG_PREF) === "es";
  }

  async function loadLang(pref) {
    LANG_PREF = (pref === "auto" || SUPPORTED_LANGS.includes(pref)) ? pref : "auto";
    localStorage.setItem("labwatch_lang", LANG_PREF);
    const lang = LANG_PREF === "auto" ? detectLang() : LANG_PREF;
    document.documentElement.lang = lang;
    try {
      const resp = await fetch(`i18n/${lang}.json`, { cache: "no-cache" });
      if (resp.ok) I18N = await resp.json();
    } catch (_) { I18N = {}; }
    document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
    document.querySelectorAll("[data-i18n-ph]").forEach((n) => { n.placeholder = t(n.dataset.i18nPh); });
    document.querySelectorAll("[data-i18n-tip]").forEach((n) => {
      const label = t(n.dataset.i18nTip);
      n.title = label;
      n.setAttribute("aria-label", label);
    });
    if ($("login_lang")) $("login_lang").value = LANG_PREF;
    if ($("portal_lang")) $("portal_lang").value = LANG_PREF;
    if (USER) renderRoom();
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    children.forEach((c) => {
      if (typeof c === "string") node.appendChild(document.createTextNode(c));
      else if (c) node.appendChild(c);
    });
    return node;
  }

  function showToast(msg, isErr = false) {
    const box = $("toast");
    box.textContent = msg;
    box.className = `toast show${isErr ? " err" : ""}`;
    clearTimeout(showToast._tmr);
    showToast._tmr = setTimeout(() => { box.className = "toast"; }, 3200);
  }

  async function api(path, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
    if (opts.method && opts.method !== "GET" && CSRF) headers["X-CSRF-Token"] = CSRF;
    const resp = await fetch(path, { ...opts, headers, credentials: "same-origin" });
    const data = await resp.json().catch(() => ({ ok: false, error: `HTTP ${resp.status}` }));
    if (!resp.ok || data.ok === false) {
      const err = new Error(data.error || `HTTP ${resp.status}`);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function stopZoomFocus() {
    if (!ZOOM_STATE) return;
    const { roomId, host, imgTimer, focusTimer } = ZOOM_STATE;
    clearInterval(imgTimer);
    clearInterval(focusTimer);
    ZOOM_STATE = null;
    api(`/api/v1/rooms/${encodeURIComponent(roomId)}/focus`, {
      method: "POST",
      body: JSON.stringify({ host, active: false }),
    }).catch(() => {});
  }

  function stopRemoteSession() {
    if (!REMOTE_STATE) return;
    const { roomId, host, rfb, guac, cleanup, keepTimer } = REMOTE_STATE;
    REMOTE_STATE = null;
    clearInterval(keepTimer);
    try { if (cleanup) cleanup(); } catch (_) {}
    try { if (rfb) rfb.disconnect(); } catch (_) {}
    try { if (guac) guac.disconnect(); } catch (_) {}
    api(`/api/v1/rooms/${encodeURIComponent(roomId)}/remote/stop`, {
      method: "POST",
      body: JSON.stringify({ host }),
    }).catch(() => {});
  }

  function closeModal() {
    stopZoomFocus();
    stopRemoteSession();
    const modalEl = document.querySelector("#modal_backdrop .modal");
    if (modalEl) modalEl.classList.remove("modal-zoom");
    $("modal_backdrop").classList.add("is-hidden");
    $("modal_body").innerHTML = "";
    $("modal_foot").innerHTML = "";
  }

  function openZoomModal(room, h) {
    stopZoomFocus();
    stopRemoteSession();
    const modalEl = document.querySelector("#modal_backdrop .modal");
    if (modalEl) modalEl.classList.add("modal-zoom");
    const imgEl = el("img", {
      class: "zoom-img",
      src: `/api/v1/screens/${encodeURIComponent(h.host)}.jpg?t=${Date.now()}`,
      alt: h.host,
    });
    const badgeEl = el("span", { class: "badge ok", text: t("zoom_live_badge") });
    const footerBtns = [];
    if (h.online && h.active_user) {
      footerBtns.push({ label: t("btn_remote_control"), cls: "primary", onClick: () => openRemoteModal(room, h) });
    }
    footerBtns.push({ label: t("btn_cancel"), onClick: closeModal });
    openModal(`${h.host} · ${h.active_user || t("status_sddm")}`, [badgeEl, imgEl], footerBtns);
    const pingFocus = () => api(`/api/v1/rooms/${encodeURIComponent(room.id)}/focus`, {
      method: "POST",
      body: JSON.stringify({ host: h.host, active: true }),
    }).catch(() => {});
    pingFocus();
    const imgTimer = setInterval(() => {
      imgEl.src = `/api/v1/screens/${encodeURIComponent(h.host)}.jpg?t=${Date.now()}`;
    }, 1000);
    const focusTimer = setInterval(pingFocus, 10000);
    ZOOM_STATE = { roomId: room.id, host: h.host, imgTimer, focusTimer };
  }

  let START_DEMO_FN = null;
  let STOP_DEMO_FN = null;
  let IS_DEMO_ACTIVE_FN = () => false;
  let IS_DEMO_AVAIL_FN = () => false;

  async function openRemoteModal(room, h) {
    stopZoomFocus();
    stopRemoteSession();
    const modalEl = document.querySelector("#modal_backdrop .modal");
    if (modalEl) modalEl.classList.add("modal-zoom");

    const statusBadge = el("span", { class: "badge warn", text: t("remote_connecting") });
    let viewOnly = false;
    const btnMode = el("button", { type: "button", class: "btn sm", text: t("btn_remote_view_only"), disabled: "true" });
    const btnShare = el("button", {
      type: "button",
      class: IS_DEMO_ACTIVE_FN() ? "btn sm danger" : "btn sm accent",
      text: IS_DEMO_ACTIVE_FN() ? t("btn_demo_stop") : t("btn_demo_start"),
    });
    btnShare.disabled = !IS_DEMO_AVAIL_FN();
    const btnFs = el("button", { type: "button", class: "btn sm", text: t("btn_remote_fullscreen") });
    const stage = el("div", { class: "remote-stage" });

    btnShare.addEventListener("click", async () => {
      if (IS_DEMO_ACTIVE_FN() && STOP_DEMO_FN) {
        await STOP_DEMO_FN(true);
      } else if (START_DEMO_FN) {
        await START_DEMO_FN([h.host]);
      }
      const active = IS_DEMO_ACTIVE_FN();
      btnShare.className = active ? "btn sm danger" : "btn sm accent";
      btnShare.textContent = active ? t("btn_demo_stop") : t("btn_demo_start");
    });

    btnFs.addEventListener("click", () => {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else stage.requestFullscreen?.().catch(() => {});
    });

    const toolbar = el("div", { class: "remote-toolbar" }, [
      statusBadge,
      el("div", { class: "action-group" }, [btnMode, btnShare, btnFs]),
    ]);

    openModal(`${t("btn_remote_control")} · ${h.host} (${h.active_user || "-"})`, [toolbar, stage], [
      { label: t("btn_remote_disconnect"), cls: "danger", onClick: closeModal },
    ]);

    let info;
    try {
      info = await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/remote/start`, {
        method: "POST",
        body: JSON.stringify({ host: h.host, view_only: false }),
      });
    } catch (err) {
      statusBadge.className = "badge err";
      statusBadge.textContent = err.message;
      showToast(err.message, true);
      return;
    }

    const updateModeUI = () => {
      statusBadge.className = viewOnly ? "badge" : "badge ok";
      statusBadge.textContent = viewOnly ? t("remote_connected_view") : t("remote_connected_ctrl");
      btnMode.textContent = viewOnly ? t("btn_remote_interactive") : t("btn_remote_view_only");
    };

    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";

    if (info.protocol === "rdp") {
      if (!info.rdp_available) {
        statusBadge.className = "badge err";
        statusBadge.textContent = t("remote_err_guac");
        return;
      }
      let Guacamole;
      try {
        const mod = await import("/vendor/guacamole-common.min.js");
        Guacamole = mod.default;
      } catch (_) {
        statusBadge.className = "badge err";
        statusBadge.textContent = t("remote_err_guac");
        return;
      }
      const [rdpPath, rdpQuery = ""] = String(info.rdp_ws_path || "").split("?");
      const wsUrl = `${wsProto}//${window.location.host}${rdpPath}`;
      const tunnel = new Guacamole.WebSocketTunnel(wsUrl);
      const guac = new Guacamole.Client(tunnel);
      const display = guac.getDisplay();
      const dispEl = display.getElement();
      dispEl.style.maxWidth = "100%";
      dispEl.style.maxHeight = "100%";
      dispEl.style.cursor = "none";
      stage.appendChild(dispEl);

      const fitDisplay = () => {
        const dw = display.getWidth() || 1;
        const dh = display.getHeight() || 1;
        const sw = stage.clientWidth || dw;
        const sh = stage.clientHeight || dh;
        display.scale(Math.min(sw / dw, sh / dh));
      };
      display.onresize = fitDisplay;
      window.addEventListener("resize", fitDisplay);
      stage.addEventListener("fullscreenchange", fitDisplay);

      const mouse = new Guacamole.Mouse(dispEl);
      const handleMouse = (state) => {
        if (viewOnly) return;
        const s = display.getScale() || 1;
        guac.sendMouseState(new Guacamole.Mouse.State(
          Math.round(state.x / s),
          Math.round(state.y / s),
          state.left, state.middle, state.right, state.up, state.down,
        ));
      };
      mouse.onmousedown = mouse.onmouseup = mouse.onmousemove = handleMouse;

      const keyboard = new Guacamole.Keyboard(window);
      keyboard.onkeydown = (keysym) => { if (!viewOnly) guac.sendKeyEvent(1, keysym); };
      keyboard.onkeyup = (keysym) => { if (!viewOnly) guac.sendKeyEvent(0, keysym); };

      btnMode.addEventListener("click", () => {
        viewOnly = !viewOnly;
        updateModeUI();
      });

      guac.onstatechange = (st) => {
        if (st === 3) { // CONNECTED
          btnMode.removeAttribute("disabled");
          updateModeUI();
          fitDisplay();
        } else if (st === 5 && REMOTE_STATE && REMOTE_STATE.guac === guac) { // DISCONNECTED
          btnMode.setAttribute("disabled", "true");
          statusBadge.className = "badge";
          statusBadge.textContent = t("remote_disconnected");
        }
      };
      guac.onerror = () => {
        btnMode.setAttribute("disabled", "true");
        if (REMOTE_STATE && REMOTE_STATE.guac === guac) {
          statusBadge.className = "badge err";
          statusBadge.textContent = t("remote_err_rdp");
        }
      };

      guac.connect(rdpQuery);
      const keepTimer = setInterval(() => {
        api(`/api/v1/rooms/${encodeURIComponent(room.id)}/remote/start`, {
          method: "POST",
          body: JSON.stringify({ host: h.host, view_only: viewOnly, protocol: "rdp" }),
        }).catch(() => {});
      }, 25000);

      REMOTE_STATE = {
        roomId: room.id,
        host: h.host,
        guac,
        keepTimer,
        cleanup: () => {
          window.removeEventListener("resize", fitDisplay);
          keyboard.reset();
          keyboard.onkeydown = keyboard.onkeyup = null;
          mouse.onmousedown = mouse.onmouseup = mouse.onmousemove = null;
        },
      };
      return;
    }

    if (!info.novnc_available) {
      statusBadge.className = "badge err";
      statusBadge.textContent = t("remote_err_novnc");
      return;
    }

    let RFB;
    try {
      const mod = await import("/novnc/core/rfb.js");
      RFB = mod.default;
    } catch (_) {
      statusBadge.className = "badge err";
      statusBadge.textContent = t("remote_err_novnc");
      return;
    }

    const wsUrl = `${wsProto}//${window.location.host}${info.ws_path}`;
    const rfb = new RFB(stage, wsUrl, {
      credentials: { password: info.password },
      wsProtocols: ["binary"],
    });
    rfb.scaleViewport = true;
    rfb.resizeSession = false;
    rfb.viewOnly = false;
    rfb.focusOnClick = true;

    // Workaround for upstream KDE krfb Wayland fractional-scaling offset:
    // krfb streams physical PipeWire pixels (e.g. 1920x954 @ 1.2x) while KWin
    // RemoteDesktop.NotifyPointerMotionAbsolute expects logical coordinates (1600x795).
    const displayScale = Number(info.display_scale || 1.0);
    if (displayScale > 1.01 && rfb._display) {
      const origAbsX = rfb._display.absX.bind(rfb._display);
      const origAbsY = rfb._display.absY.bind(rfb._display);
      rfb._display.absX = (x) => Math.max(0, Math.round(origAbsX(x) / displayScale));
      rfb._display.absY = (y) => Math.max(0, Math.round(origAbsY(y) / displayScale));
    }

    btnMode.addEventListener("click", () => {
      viewOnly = !viewOnly;
      rfb.viewOnly = viewOnly;
      updateModeUI();
    });

    rfb.addEventListener("connect", () => {
      btnMode.removeAttribute("disabled");
      updateModeUI();
      rfb.focus();
    });

    rfb.addEventListener("disconnect", (ev) => {
      btnMode.setAttribute("disabled", "true");
      if (REMOTE_STATE && REMOTE_STATE.rfb === rfb) {
        statusBadge.className = ev?.detail?.clean ? "badge" : "badge err";
        statusBadge.textContent = ev?.detail?.clean ? t("remote_disconnected") : t("remote_err_connect");
      }
    });

    const keepTimer = setInterval(() => {
      api(`/api/v1/rooms/${encodeURIComponent(room.id)}/remote/start`, {
        method: "POST",
        body: JSON.stringify({ host: h.host, view_only: viewOnly }),
      }).catch(() => {});
    }, 25000);

    REMOTE_STATE = { roomId: room.id, host: h.host, rfb, keepTimer };
  }

  function applyGridCols(n) {
    GRID_COLS = [2, 3, 4, 5].includes(Number(n)) ? Number(n) : 4;
    localStorage.setItem("labwatch_cols", String(GRID_COLS));
    const grid = $("hosts_grid");
    grid.className = `hosts-grid cols-${GRID_COLS}`;
    document.querySelectorAll(".col-btn").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.cols) === GRID_COLS);
    });
  }

  function updateBatchBar() {
    const bar = $("batch_bar");
    if (SELECTED_HOSTS.size === 0) {
      bar.classList.add("is-hidden");
    } else {
      bar.classList.remove("is-hidden");
      $("batch_count").textContent = t("batch_selected", { n: SELECTED_HOSTS.size });
    }
  }

  function openModal(title, bodyNodes, buttons) {
    $("modal_title").textContent = title;
    const body = $("modal_body");
    const foot = $("modal_foot");
    body.innerHTML = "";
    foot.innerHTML = "";
    bodyNodes.forEach((n) => body.appendChild(n));
    buttons.forEach((b) => {
      foot.appendChild(el("button", { class: `btn ${b.cls || ""}`.trim(), type: "button", text: b.label, onclick: b.onClick }));
    });
    $("modal_backdrop").classList.remove("is-hidden");
  }

  function getCurrentRoom() {
    return ROOMS.find((r) => r.id === CURRENT_ROOM_ID) || ROOMS[0] || null;
  }

  function modeLabel(m) {
    if (m === "exam") return t("mode_exam");
    if (m === "attention") return t("mode_attention");
    return t("mode_normal");
  }

  function renderRoom() {
    const sel = $("room_select");
    sel.innerHTML = "";
    ROOMS.forEach((r) => sel.appendChild(el("option", { value: r.id, text: r.name })));
    const room = getCurrentRoom();
    if (!room) {
      $("hosts_grid").innerHTML = "";
      return;
    }
    CURRENT_ROOM_ID = room.id;
    sel.value = room.id;

    // Mode buttons & sub-panels
    document.querySelectorAll(".mode-btn").forEach((b) => {
      b.classList.remove("active-normal", "active-exam", "active-attention");
      if (b.dataset.mode === room.mode) b.classList.add(`active-${room.mode}`);
    });
    $("exam_panel").classList.toggle("is-hidden", room.mode !== "exam");
    $("attention_panel").classList.toggle("is-hidden", room.mode !== "attention");
    if (document.activeElement !== $("txt_allowlist")) {
      $("txt_allowlist").value = (room.exam_allowlist || []).join("\n");
    }
    if (document.activeElement !== $("txt_attention_msg")) {
      $("txt_attention_msg").value = room.message || "";
    }
    $("chk_mute").checked = Boolean(room.mute_speakers);
    if ($("btn_mute_toggle")) $("btn_mute_toggle").classList.toggle("active-mute", Boolean(room.mute_speakers));

    const rawHosts = room.hosts || [];
    const orderKey = `labwatch:card_order:${room.id}`;
    let savedOrder = [];
    try {
      const parsed = JSON.parse(localStorage.getItem(orderKey) || "[]");
      if (Array.isArray(parsed)) savedOrder = parsed;
    } catch (_) {}
    const orderMap = new Map(savedOrder.map((name, idx) => [name, idx]));
    const hosts = rawHosts.slice().sort((a, b) => {
      const ai = orderMap.has(a.host) ? orderMap.get(a.host) : Number.MAX_SAFE_INTEGER;
      const bi = orderMap.has(b.host) ? orderMap.get(b.host) : Number.MAX_SAFE_INTEGER;
      if (ai !== bi) return ai - bi;
      return String(a.host).localeCompare(String(b.host));
    });
    const onlineCount = hosts.filter((h) => h.online).length;
    $("room_stats").textContent = t("stats_tpl", { online: onlineCount, total: hosts.length, room: room.name });
    const mb = $("room_mode_badge");
    mb.textContent = modeLabel(room.mode);
    mb.className = `badge ${room.mode === "normal" ? "ok" : (room.mode === "exam" ? "warn" : "err")}`;

    const grid = $("hosts_grid");
    if (!hosts.length) {
      grid.dataset.roomSig = "";
      grid.innerHTML = "";
      grid.appendChild(el("p", { class: "muted", text: t("no_hosts") }));
      return;
    }

    const roomHostSet = new Set(hosts.map((h) => h.host));
    Array.from(SELECTED_HOSTS).forEach((sh) => { if (!roomHostSet.has(sh)) SELECTED_HOSTS.delete(sh); });

    const roomSig = `${room.id}|${document.documentElement.lang}|` + JSON.stringify(hosts.map((h) => [
      h.host, !!h.online, h.active_user || "", h.ip || "", !!h.has_screen,
      !!h.pending_poweroff, h.effective_mode || "", !!h.effective_mute, !!h.mac,
    ]));

    // Fast path: keep DOM intact and only preload-swap thumbnails whose timestamp changed (zero flicker)
    if (grid.dataset.roomSig === roomSig) {
      hosts.forEach((h) => {
        if (!h.has_screen || !h.last_screen_ts) return;
        const img = grid.querySelector(`.host-card[data-host="${CSS.escape(h.host)}"] .screen-box img`);
        if (!img) return;
        const nextTs = String(h.last_screen_ts);
        if (img.dataset.screenTs === nextTs) return;
        img.dataset.screenTs = nextTs;
        const nextUrl = `/api/v1/screens/${encodeURIComponent(h.host)}.jpg?t=${nextTs}`;
        const pre = new Image();
        pre.onload = () => {
          if (img.dataset.screenTs === nextTs) img.src = nextUrl;
        };
        pre.src = nextUrl;
      });
      updateBatchBar();
      return;
    }

    grid.dataset.roomSig = roomSig;
    grid.innerHTML = "";
    const bust = Date.now();

    hosts.forEach((h) => {
      const screenBox = el("div", { class: "screen-box" });
      if (h.has_screen) {
        const tsVal = String(h.last_screen_ts || bust);
        const imgUrl = `/api/v1/screens/${encodeURIComponent(h.host)}.jpg?t=${tsVal}`;
        const imgEl = el("img", { src: imgUrl, alt: h.host });
        imgEl.dataset.screenTs = tsVal;
        screenBox.appendChild(imgEl);
        screenBox.addEventListener("click", () => openZoomModal(room, h));
      } else {
        screenBox.appendChild(el("div", { class: "screen-ph", text: h.online ? t("no_screen") : t("status_offline") }));
      }

      const stText = h.pending_poweroff
        ? t("status_poweroff")
        : (!h.online ? t("status_offline") : (h.active_user ? t("status_online") : t("status_sddm")));
      const stCls = h.pending_poweroff ? "warn" : (h.online ? "ok" : "err");

      const SVG_LOCK = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>';
      const SVG_UNLOCK = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>';
      const SVG_WOL = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>';
      const SVG_PWR = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v10"/><path d="M18.36 6.64a9 9 0 1 1-12.73 0"/></svg>';
      const SVG_REMOTE = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>';
      const SVG_MUTE = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>';
      const SVG_UNMUTE = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';

      const makeIconBtn = (cls, svgMarkup, tip, onClick) => {
        const b = el("button", { class: `icon-btn sm ${cls}`.trim(), type: "button", title: tip, "aria-label": tip, onclick: onClick });
        b.innerHTML = svgMarkup;
        return b;
      };

      const acts = el("div", { class: "host-actions" });
      if (h.online) {
        if (h.active_user) {
          acts.appendChild(makeIconBtn(
            "accent",
            SVG_REMOTE,
            t("btn_remote_control"),
            () => openRemoteModal(room, h),
          ));
        }
        const isMuted = Boolean(h.effective_mute);
        acts.appendChild(makeIconBtn(
          isMuted ? "active-mute" : "",
          isMuted ? SVG_MUTE : SVG_UNMUTE,
          isMuted ? t("btn_unmute_host") : t("btn_mute_host"),
          async () => {
            try {
              const nextMute = !isMuted;
              const val = nextMute === Boolean(room.mute_speakers) ? "inherit" : nextMute;
              await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/hosts/${encodeURIComponent(h.host)}/override`, {
                method: "POST",
                body: JSON.stringify({ mute_speakers: val }),
              });
              await refreshRooms();
            } catch (err) { showToast(err.message, true); }
          },
        ));
        const isLocked = h.effective_mode === "attention";
        acts.appendChild(makeIconBtn(
          isLocked ? "accent" : "danger",
          isLocked ? SVG_UNLOCK : SVG_LOCK,
          isLocked ? t("btn_unlock_host") : t("btn_lock_host"),
          async () => {
            try {
              await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/hosts/${encodeURIComponent(h.host)}/override`, {
                method: "POST",
                body: JSON.stringify({ mode: isLocked ? "inherit" : "attention" }),
              });
              await refreshRooms();
            } catch (err) { showToast(err.message, true); }
          },
        ));
        acts.appendChild(makeIconBtn(
          "danger",
          SVG_PWR,
          t("btn_poweroff_host"),
          () => openPoweroffModal(room, [h.host], h.host),
        ));
      } else if (h.mac) {
        acts.appendChild(makeIconBtn(
          "accent",
          SVG_WOL,
          t("btn_wol_host"),
          async () => {
            try {
              const res = await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/wol`, {
                method: "POST",
                body: JSON.stringify({ hosts: [h.host] }),
              });
              showToast(t("msg_wol_sent", { n: (res.sent || []).length }));
            } catch (err) { showToast(err.message, true); }
          },
        ));
      }

      const chk = el("input", { type: "checkbox" });
      chk.checked = SELECTED_HOSTS.has(h.host);
      const card = el("article", { class: `host-card${h.online ? "" : " offline"}${chk.checked ? " selected" : ""}`, draggable: "true", "data-host": h.host }, [
        screenBox,
        el("div", { class: "host-body" }, [
          el("div", { class: "host-row" }, [
            el("label", { class: "host-select-wrap" }, [chk, el("span", { class: "host-name", text: h.host })]),
            el("span", { class: `badge ${stCls}`, text: stText }),
          ]),
          el("div", { class: "host-meta", text: `${h.active_user || "-"} · ${h.ip || "-"}` }),
          acts,
        ]),
      ]);
      card.addEventListener("dragstart", (ev) => {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", h.host);
        card.classList.add("dragging");
      });
      card.addEventListener("dragend", () => {
        card.classList.remove("dragging");
        grid.querySelectorAll(".host-card.drag-over").forEach((c) => c.classList.remove("drag-over"));
      });
      card.addEventListener("dragover", (ev) => {
        ev.preventDefault();
        ev.dataTransfer.dropEffect = "move";
        card.classList.add("drag-over");
      });
      card.addEventListener("dragleave", () => card.classList.remove("drag-over"));
      card.addEventListener("drop", (ev) => {
        ev.preventDefault();
        card.classList.remove("drag-over");
        const srcHost = ev.dataTransfer.getData("text/plain");
        if (!srcHost || srcHost === h.host) return;
        const currentOrder = Array.from(grid.querySelectorAll(".host-card[data-host]")).map((c) => c.dataset.host);
        const fromIdx = currentOrder.indexOf(srcHost);
        const toIdx = currentOrder.indexOf(h.host);
        if (fromIdx < 0 || toIdx < 0) return;
        currentOrder.splice(fromIdx, 1);
        currentOrder.splice(toIdx, 0, srcHost);
        try { localStorage.setItem(orderKey, JSON.stringify(currentOrder)); } catch (_) {}
        const srcEl = grid.querySelector(`.host-card[data-host="${CSS.escape(srcHost)}"]`);
        if (srcEl) {
          if (fromIdx < toIdx) card.after(srcEl);
          else card.before(srcEl);
        }
      });
      chk.addEventListener("change", () => {
        if (chk.checked) SELECTED_HOSTS.add(h.host);
        else SELECTED_HOSTS.delete(h.host);
        card.classList.toggle("selected", chk.checked);
        updateBatchBar();
      });
      grid.appendChild(card);
    });
    updateBatchBar();
  }

  function openPoweroffModal(room, hostsList, label) {
    const inpPw = el("input", { type: "password", placeholder: "••••••••" });
    openModal(t("modal_poweroff_title", { target: label }), [
      el("p", { class: "muted", text: t("modal_poweroff_hint") }),
      el("label", {}, [t("fld_password"), inpPw]),
    ], [
      { label: t("btn_cancel"), onClick: closeModal },
      {
        label: t("btn_confirm"), cls: "danger",
        onClick: async () => {
          try {
            const res = await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/poweroff`, {
              method: "POST",
              body: JSON.stringify({ hosts: hostsList, password: inpPw.value }),
            });
            closeModal();
            showToast(t("msg_poweroff_queued", { n: (res.queued || []).length }));
            await refreshRooms();
          } catch (err) {
            showToast(err.message === "password_verification_failed" ? t("err_bad_password") : err.message, true);
          }
        },
      },
    ]);
    inpPw.focus();
  }

  function createGroupChipPicker({ availableGroups = [], initialGroups = [], placeholder = "" } = {}) {
    const selected = [];
    const addInitial = (arr) => {
      selected.length = 0;
      (Array.isArray(arr) ? arr : []).forEach((g) => {
        const clean = String(g || "").trim().toLowerCase();
        if (clean && !selected.includes(clean)) selected.push(clean);
      });
    };
    addInitial(initialGroups);

    const wrap = el("div", { class: "group-picker" });
    const chipsEl = el("div", { class: "chip-list" });
    const inp = el("input", { type: "text", placeholder: placeholder || t("ph_group_picker"), autocomplete: "off" });
    const drop = el("div", { class: "picker-dropdown is-hidden" });

    const renderChips = () => {
      chipsEl.innerHTML = "";
      if (!selected.length) {
        chipsEl.appendChild(el("span", { class: "muted", text: t("picker_empty_selected") }));
        return;
      }
      selected.forEach((g, idx) => {
        const rm = el("button", {
          type: "button", text: "×", title: t("btn_delete"),
          onclick: () => { selected.splice(idx, 1); renderChips(); renderDropdown(); },
        });
        chipsEl.appendChild(el("span", { class: "chip" }, [el("span", { text: g }), rm]));
      });
    };

    const addValue = (raw) => {
      const clean = String(raw || "").trim().toLowerCase();
      if (!clean) return;
      if (!selected.includes(clean)) selected.push(clean);
      inp.value = "";
      renderChips();
      renderDropdown();
    };

    const renderDropdown = () => {
      const q = inp.value.trim().toLowerCase();
      drop.innerHTML = "";
      const hits = availableGroups.filter((g) => {
        const name = String(g?.name || g || "").trim();
        const desc = String(g?.description || "").trim();
        if (!name || selected.includes(name.toLowerCase())) return false;
        if (!q) return true;
        return name.toLowerCase().includes(q) || desc.toLowerCase().includes(q);
      }).slice(0, 30);

      if (!hits.length) {
        drop.appendChild(el("div", {
          class: "picker-empty",
          text: q ? t("picker_press_enter_custom", { val: inp.value.trim() }) : t("picker_no_groups"),
        }));
        return;
      }
      hits.forEach((g) => {
        const name = String(g?.name || g || "").trim();
        const desc = String(g?.description || "").trim();
        const row = el("div", { class: "picker-item" }, [
          el("span", { text: name }),
          desc ? el("span", { class: "picker-item-desc", text: desc }) : null,
        ]);
        row.addEventListener("mousedown", (ev) => {
          ev.preventDefault();
          addValue(name);
        });
        drop.appendChild(row);
      });
    };

    inp.addEventListener("focus", () => { renderDropdown(); drop.classList.remove("is-hidden"); });
    inp.addEventListener("input", () => { renderDropdown(); drop.classList.remove("is-hidden"); });
    inp.addEventListener("blur", () => setTimeout(() => drop.classList.add("is-hidden"), 150));
    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === ",") {
        ev.preventDefault();
        const q = inp.value.trim();
        if (!q) return;
        const firstHit = availableGroups.find((g) => {
          const name = String(g?.name || g || "").trim();
          return name && !selected.includes(name.toLowerCase()) && name.toLowerCase() === q.toLowerCase();
        });
        addValue(firstHit ? (firstHit.name || firstHit) : q);
      } else if (ev.key === "Backspace" && !inp.value && selected.length) {
        selected.pop();
        renderChips();
        renderDropdown();
      } else if (ev.key === "Escape") {
        drop.classList.add("is-hidden");
      }
    });

    renderChips();
    wrap.append(chipsEl, inp, drop);
    return {
      el: wrap,
      getValues: () => [...selected],
      setValues: (arr) => { addInitial(arr); renderChips(); renderDropdown(); },
    };
  }

  async function openAccessGroupsModal() {
    let settings = { admin_groups: [], teacher_groups: [], source: "server.conf" };
    let adGroups = [];
    try {
      const [sRes, gRes] = await Promise.all([
        api("/api/v1/settings/access"),
        api("/api/v1/core/groups").catch(() => ({ groups: [] })),
      ]);
      settings = sRes;
      adGroups = gRes.groups || [];
    } catch (err) {
      showToast(err.message, true);
      return;
    }

    const adminPicker = createGroupChipPicker({
      availableGroups: adGroups,
      initialGroups: settings.admin_groups || [],
      placeholder: t("ph_group_picker"),
    });
    const teacherPicker = createGroupChipPicker({
      availableGroups: adGroups,
      initialGroups: settings.teacher_groups || [],
      placeholder: t("ph_group_picker"),
    });

    openModal(t("modal_access_title"), [
      el("div", { class: "access-note", text: t("access_hint") }),
      el("label", {}, [t("fld_admin_groups"), adminPicker.el]),
      el("label", {}, [t("fld_teacher_groups"), teacherPicker.el]),
    ], [
      { label: t("btn_cancel"), onClick: closeModal },
      {
        label: t("btn_save"), cls: "primary",
        onClick: async () => {
          const admins = adminPicker.getValues();
          const teachers = teacherPicker.getValues();
          if (!admins.length) {
            showToast(t("err_admin_groups_required"), true);
            return;
          }
          try {
            await api("/api/v1/settings/access", {
              method: "POST",
              body: JSON.stringify({ admin_groups: admins, teacher_groups: teachers }),
            });
            showToast(t("msg_access_saved"));
            closeModal();
          } catch (err) {
            showToast(err.message === "admin_groups_required" ? t("err_admin_groups_required") : err.message, true);
          }
        },
      },
    ]);
  }

  async function openManageRoomsModal() {
    let ous = [];
    let adGroups = [];
    try {
      const [ouRes, grpRes] = await Promise.all([
        api("/api/v1/core/ous").catch(() => ({ ous: [] })),
        api("/api/v1/core/groups").catch(() => ({ groups: [] })),
      ]);
      ous = ouRes.ous || [];
      adGroups = grpRes.groups || [];
    } catch (_) {}

    let editingId = "";
    const inName = el("input", { type: "text", placeholder: "Computer Lab 1" });
    const selType = el("select", {}, [
      el("option", { value: "ou", text: t("match_ou") }),
      el("option", { value: "prefix", text: t("match_prefix") }),
      el("option", { value: "all", text: t("match_all") }),
    ]);
    const inVal = el("input", { type: "text", list: "core_ou_list", placeholder: "OU=Lab1,OU=Workstations" });
    const dl = el("datalist", { id: "core_ou_list" }, ous.map((o) => el("option", { value: o.rel_dn || o.name })));
    const grpPicker = createGroupChipPicker({
      availableGroups: adGroups,
      initialGroups: [],
      placeholder: t("ph_group_picker"),
    });
    const inBcast = el("input", { type: "text", placeholder: "255.255.255.255" });

    const listEl = el("div", { class: "stack" });
    const renderList = () => {
      listEl.innerHTML = "";
      ROOMS.forEach((r) => {
        listEl.appendChild(el("div", { class: "room-list-item" }, [
          el("div", {}, [
            el("strong", { text: r.name }),
            el("div", { class: "muted", text: `${r.match_type}: ${r.match_value || "*"} · groups: ${(r.allowed_groups || []).join(", ") || "*"}` }),
          ]),
          el("div", { class: "room-list-actions" }, [
            el("button", {
              class: "btn sm", type: "button", text: t("btn_edit"),
              onclick: () => {
                editingId = r.id;
                inName.value = r.name || "";
                selType.value = r.match_type || "prefix";
                inVal.value = r.match_value || "";
                grpPicker.setValues(r.allowed_groups || []);
                inBcast.value = r.wol_broadcast || "";
                inName.focus();
              },
            }),
            el("button", {
              class: "btn danger sm", type: "button", text: t("btn_delete"),
              onclick: async () => {
                await api(`/api/v1/rooms/${encodeURIComponent(r.id)}`, { method: "DELETE" });
                showToast(t("msg_room_deleted"));
                await refreshRooms();
                renderList();
              },
            }),
          ]),
        ]));
      });
    };
    renderList();

    openModal(t("modal_rooms_title"), [
      listEl,
      dl,
      el("label", {}, [t("fld_room_name"), inName]),
      el("label", {}, [t("fld_match_type"), selType]),
      el("label", {}, [t("fld_match_value"), inVal]),
      el("label", {}, [t("fld_allowed_groups"), grpPicker.el]),
      el("label", {}, [t("fld_wol_bcast"), inBcast]),
    ], [
      { label: t("btn_cancel"), onClick: closeModal },
      {
        label: t("btn_save"), cls: "primary",
        onClick: async () => {
          try {
            const payload = {
              name: inName.value.trim(),
              match_type: selType.value,
              match_value: inVal.value.trim(),
              allowed_groups: grpPicker.getValues(),
              wol_broadcast: inBcast.value.trim(),
            };
            if (editingId) payload.id = editingId;
            await api("/api/v1/rooms", {
              method: "POST",
              body: JSON.stringify(payload),
            });
            showToast(t("msg_room_saved"));
            closeModal();
            await refreshRooms();
          } catch (err) { showToast(err.message, true); }
        },
      },
    ]);
  }

  async function refreshRooms() {
    try {
      const res = await api("/api/v1/rooms");
      ROOMS = res.rooms || [];
      renderRoom();
    } catch (err) {
      if (err.status === 401) showLogin();
    }
  }

  function showLogin() {
    USER = null;
    CSRF = "";
    clearInterval(POLL_TIMER);
    $("portal_view").classList.add("is-hidden");
    $("login_view").classList.remove("is-hidden");
  }

  async function enterPortal(me) {
    USER = me.user;
    CSRF = me.csrf_token || "";
    $("portal_title").textContent = `${me.org_name || "LabWatch"} · LabWatch`;
    $("portal_domain").textContent = me.domain || "";
    const isAdmin = USER.role === "admin";
    $("user_pill").textContent = `${USER.display_name} (${USER.role}) ▾`;
    $("btn_manage_rooms").classList.toggle("is-hidden", !isAdmin);
    $("btn_access_groups").classList.toggle("is-hidden", !isAdmin);
    if ($("user_menu_admin_sep")) $("user_menu_admin_sep").classList.toggle("is-hidden", !isAdmin);
    if ($("btn_bg_picker")) $("btn_bg_picker").classList.remove("is-hidden");
    $("login_view").classList.add("is-hidden");
    $("portal_view").classList.remove("is-hidden");
    await refreshRooms();
    clearInterval(POLL_TIMER);
    POLL_TIMER = setInterval(refreshRooms, 4000);
  }

  async function setMode(mode, extras = {}) {
    const room = getCurrentRoom();
    if (!room) return;
    try {
      await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/mode`, {
        method: "POST",
        body: JSON.stringify({ mode, mute_speakers: $("chk_mute").checked, ...extras }),
      });
      showToast(t("msg_mode_updated", { mode: modeLabel(mode) }));
      await refreshRooms();
    } catch (err) { showToast(err.message, true); }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    await loadLang(LANG_PREF);

    $("login_lang").addEventListener("change", (ev) => loadLang(ev.target.value));
    $("portal_lang").addEventListener("change", (ev) => loadLang(ev.target.value));
    $("modal_close").addEventListener("click", closeModal);

    // Populate org name on login screen
    let DEMO_AVAILABLE = false;
    try {
      const h = await fetch("/api/v1/health").then((r) => r.json());
      if (h.org_name) $("login_org").textContent = `${h.org_name} · LabWatch`;
      DEMO_AVAILABLE = !!h.demo_available;
    } catch (_) {}

    const EYE_OPEN = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>';
    const EYE_OFF = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.94 10.94 0 0 1 12 19c-7 0-11-7-11-7a21.8 21.8 0 0 1 5.06-5.94"/><path d="M9.9 4.24A10.94 10.94 0 0 1 12 5c7 0 11 7 11 7a21.8 21.8 0 0 1-3.17 4.26"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
    const pwBtn = $("btn_login_pw_toggle");
    if (pwBtn) {
      pwBtn.addEventListener("click", () => {
        const inp = $("login_pass");
        const show = inp.type === "password";
        inp.type = show ? "text" : "password";
        pwBtn.setAttribute("aria-pressed", show ? "true" : "false");
        const lbl = show ? (isEs() ? "Ocultar contraseña" : "Hide password") : (isEs() ? "Mostrar contraseña" : "Show password");
        pwBtn.setAttribute("aria-label", lbl);
        pwBtn.title = lbl;
        pwBtn.innerHTML = show ? EYE_OFF : EYE_OPEN;
        inp.focus();
      });
    }

    $("login_form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      $("login_err").classList.add("is-hidden");
      try {
        await api("/api/v1/auth/login", {
          method: "POST",
          body: JSON.stringify({ username: $("login_user").value.trim(), password: $("login_pass").value }),
        });
        $("login_pass").value = "";
        const me = await api("/api/v1/auth/me");
        await enterPortal(me);
      } catch (err) {
        const key = `err_${err.message}`;
        $("login_err").textContent = I18N[key] ? t(key) : err.message;
        $("login_err").classList.remove("is-hidden");
      }
    });

    const applySavedAppearance = () => {
      try {
        const bg = localStorage.getItem("labwatch:portal_bg") || "";
        if (bg) {
          document.body.style.backgroundImage = bg;
          document.body.classList.add("has-custom-bg");
        } else {
          document.body.style.backgroundImage = "";
          document.body.classList.remove("has-custom-bg");
        }
        const theme = localStorage.getItem("labwatch:theme") || "dark";
        document.body.classList.toggle("theme-light", theme === "light");
        const layout = localStorage.getItem("labwatch:login_layout") || "center";
        const loginWrap = $("login_view");
        if (loginWrap) loginWrap.classList.toggle("layout-split", layout === "split");
      } catch (_) {}
    };
    applySavedAppearance();

    const openAppearanceModal = ({ allowBg = false } = {}) => {
      const body = el("div", { class: "stack" });

      const curTheme = (() => {
        try { return localStorage.getItem("labwatch:theme") || "dark"; } catch (_) { return "dark"; }
      })();
      const btnDark = el("button", { type: "button", class: `btn sm${curTheme !== "light" ? " active" : ""}`, text: isEs() ? "Oscuro" : "Dark" });
      const btnLight = el("button", { type: "button", class: `btn sm${curTheme === "light" ? " active" : ""}`, text: isEs() ? "Claro" : "Light" });
      const setTheme = (val) => {
        try { localStorage.setItem("labwatch:theme", val); } catch (_) {}
        btnDark.classList.toggle("active", val !== "light");
        btnLight.classList.toggle("active", val === "light");
        applySavedAppearance();
      };
      btnDark.addEventListener("click", () => setTheme("dark"));
      btnLight.addEventListener("click", () => setTheme("light"));

      const curLayout = (() => {
        try { return localStorage.getItem("labwatch:login_layout") || "center"; } catch (_) { return "center"; }
      })();
      const btnCenter = el("button", { type: "button", class: `btn sm${curLayout !== "split" ? " active" : ""}`, text: isEs() ? "Centro" : "Center" });
      const btnSplit = el("button", { type: "button", class: `btn sm${curLayout === "split" ? " active" : ""}`, text: isEs() ? "Izquierda (Split)" : "Left (Split)" });
      const setLayout = (val) => {
        try { localStorage.setItem("labwatch:login_layout", val); } catch (_) {}
        btnCenter.classList.toggle("active", val !== "split");
        btnSplit.classList.toggle("active", val === "split");
        applySavedAppearance();
      };
      btnCenter.addEventListener("click", () => setLayout("center"));
      btnSplit.addEventListener("click", () => setLayout("split"));

      body.append(
        el("div", { class: "stack" }, [
          el("span", { class: "muted", text: isEs() ? "Tema" : "Theme" }),
          el("div", { class: "appearance-row" }, [btnDark, btnLight]),
        ]),
        el("div", { class: "stack" }, [
          el("span", { class: "muted", text: isEs() ? "Posición del login" : "Login Layout" }),
          el("div", { class: "appearance-row" }, [btnCenter, btnSplit]),
        ]),
      );

      if (allowBg && USER && USER.role === "admin") {
        const presets = [
          { label: isEs() ? "Predeterminado" : "Default", val: "", swatch: "var(--surface2)" },
          { label: "Ocean", val: "linear-gradient(135deg, #0f172a 0%, #1e3a5f 55%, #0c4a6e 100%)", swatch: "linear-gradient(135deg, #0f172a, #0c4a6e)" },
          { label: "Forest", val: "linear-gradient(135deg, #0f172a 0%, #14532d 60%, #1e293b 100%)", swatch: "linear-gradient(135deg, #0f172a, #14532d)" },
          { label: "Dusk", val: "linear-gradient(135deg, #1e1b4b 0%, #312e81 50%, #4c1d95 100%)", swatch: "linear-gradient(135deg, #1e1b4b, #4c1d95)" },
          { label: "Graphite", val: "linear-gradient(135deg, #09090b 0%, #27272a 100%)", swatch: "linear-gradient(135deg, #09090b, #27272a)" },
        ];
        const gridP = el("div", { class: "bg-preset-grid" });
        presets.forEach((p) => {
          const sw = el("button", { type: "button", class: "bg-swatch", text: p.label });
          sw.style.background = p.swatch;
          if (!p.val) sw.style.color = "var(--fg)";
          sw.addEventListener("click", () => {
            try {
              if (p.val) localStorage.setItem("labwatch:portal_bg", p.val);
              else localStorage.removeItem("labwatch:portal_bg");
            } catch (_) {}
            applySavedAppearance();
          });
          gridP.appendChild(sw);
        });
        const fileIn = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
        const errP = el("p", { class: "err-text is-hidden" });
        fileIn.addEventListener("change", () => {
          errP.classList.add("is-hidden");
          const f = fileIn.files && fileIn.files[0];
          if (!f) return;
          if (f.size > 2 * 1024 * 1024) {
            errP.textContent = isEs() ? "La imagen debe pesar ≤ 2 MB." : "Image must be ≤ 2 MB.";
            errP.classList.remove("is-hidden");
            return;
          }
          const rd = new FileReader();
          rd.onload = () => {
            try {
              const cssVal = `linear-gradient(rgba(15,23,42,0.55), rgba(15,23,42,0.55)), url("${String(rd.result)}")`;
              localStorage.setItem("labwatch:portal_bg", cssVal);
              applySavedAppearance();
            } catch (_) {
              errP.textContent = isEs() ? "No se pudo guardar la imagen en el navegador." : "Could not save image in browser storage.";
              errP.classList.remove("is-hidden");
            }
          };
          rd.readAsDataURL(f);
        });
        body.append(
          el("div", { class: "stack" }, [
            el("span", { class: "muted", text: isEs() ? "Fondo" : "Background" }),
            gridP,
          ]),
          el("label", {}, [isEs() ? "Imagen personalizada (≤ 2 MB)" : "Custom image (≤ 2 MB)", fileIn]),
          errP,
        );
      }

      openModal(isEs() ? "Apariencia de LabWatch" : "LabWatch Appearance", [body], [
        { label: isEs() ? "Cerrar" : "Close", cls: "primary", onClick: closeModal },
      ]);
    };

    const closeUserMenu = () => {
      const m = $("user_menu");
      if (m) m.classList.add("is-hidden");
      if ($("user_pill")) $("user_pill").setAttribute("aria-expanded", "false");
    };
    if ($("user_pill") && $("user_menu")) {
      $("user_pill").addEventListener("click", (ev) => {
        ev.stopPropagation();
        const open = $("user_menu").classList.toggle("is-hidden") === false;
        $("user_pill").setAttribute("aria-expanded", open ? "true" : "false");
      });
      document.addEventListener("click", (ev) => {
        const wrap = $("user_menu_wrap");
        if (wrap && !wrap.contains(ev.target)) closeUserMenu();
      });
      document.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") closeUserMenu();
      });
    }

    const bgBtn = $("btn_bg_picker");
    if (bgBtn) bgBtn.addEventListener("click", () => {
      closeUserMenu();
      openAppearanceModal({ allowBg: !!(USER && USER.role === "admin") });
    });
    const loginApBtn = $("btn_login_appearance");
    if (loginApBtn) loginApBtn.addEventListener("click", () => openAppearanceModal({ allowBg: false }));

    $("btn_logout").addEventListener("click", async () => {
      closeUserMenu();
      await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
      showLogin();
    });

    $("room_select").addEventListener("change", () => {
      CURRENT_ROOM_ID = $("room_select").value;
      localStorage.setItem("labwatch_room", CURRENT_ROOM_ID);
      renderRoom();
    });

    $("btn_manage_rooms").addEventListener("click", () => { closeUserMenu(); openManageRoomsModal(); });
    $("btn_access_groups").addEventListener("click", () => { closeUserMenu(); openAccessGroupsModal(); });
    $("btn_mode_normal").addEventListener("click", () => setMode("normal"));

    const bcBtn = $("btn_broadcast_room");
    if (bcBtn) {
      bcBtn.addEventListener("click", () => {
        if (!CURRENT_ROOM_ID) return;
        const targets = Array.from(SELECTED_HOSTS);
        const sel = el("select", {}, [
          el("option", { value: "message", text: t("bc_kind_message") }),
          el("option", { value: "url", text: t("bc_kind_url") }),
        ]);
        const inp = el("input", { type: "text", placeholder: t("bc_ph_message") });
        const errP = el("div", { class: "err-box is-hidden" });
        sel.addEventListener("change", () => {
          inp.placeholder = sel.value === "url" ? t("bc_ph_url") : t("bc_ph_message");
        });
        const targetLabel = targets.length > 0 ? `${targets.length} PC` : (isEs() ? "toda la sala" : "whole room");
        openModal(`${t("modal_broadcast_title")} (${targetLabel})`, [
          el("label", {}, [sel]),
          el("label", {}, [inp]),
          errP,
        ], [
          { label: t("btn_cancel"), onClick: closeModal },
          {
            label: t("bc_send"),
            cls: "primary",
            onClick: async () => {
              errP.classList.add("is-hidden");
              const val = inp.value.trim();
              if (!val) return;
              try {
                await api(`/api/v1/rooms/${encodeURIComponent(CURRENT_ROOM_ID)}/broadcast`, {
                  method: "POST",
                  body: JSON.stringify({ kind: sel.value, value: val, hosts: targets }),
                });
                closeModal();
                showToast(t("msg_broadcast_sent", { target: targetLabel }));
              } catch (err) {
                errP.textContent = err.message;
                errP.classList.remove("is-hidden");
              }
            },
          },
        ]);
      });
    }

    // Classroom Demo Mode (1-to-N screen broadcast via MediaMTX WHIP)
    let DEMO_PC = null;
    let DEMO_STREAM = null;
    let DEMO_ROOM_ID = "";
    const demoBtn = $("btn_demo_toggle");
    function setDemoUi(active) {
      if (!demoBtn) return;
      demoBtn.classList.toggle("danger", active);
      demoBtn.classList.toggle("accent", !active);
      const lbl = active ? t("btn_demo_stop") : t("btn_demo_start");
      demoBtn.title = lbl;
      demoBtn.setAttribute("aria-label", lbl);
    }
    async function stopDemoBroadcast(notify = true) {
      const rid = DEMO_ROOM_ID;
      DEMO_ROOM_ID = "";
      if (DEMO_PC) {
        try { DEMO_PC.close(); } catch (_) {}
        DEMO_PC = null;
      }
      if (DEMO_STREAM) {
        DEMO_STREAM.getTracks().forEach((tr) => tr.stop());
        DEMO_STREAM = null;
      }
      setDemoUi(false);
      if (rid) {
        try {
          await api(`/api/v1/rooms/${encodeURIComponent(rid)}/demo/stop`, { method: "POST", body: "{}" });
        } catch (_) {}
      }
      if (notify) showToast(t("msg_demo_stopped"));
    }
    async function startDemoBroadcast(excludeHosts) {
      if (!CURRENT_ROOM_ID) return;
      let media = null;
      try {
        media = await navigator.mediaDevices.getDisplayMedia({
          video: { frameRate: { ideal: 15, max: 30 } },
          audio: false,
        });
      } catch (_) {
        return;
      }
      try {
        const exclHosts = Array.isArray(excludeHosts) ? excludeHosts : Array.from(SELECTED_HOSTS);
        const started = await api(`/api/v1/rooms/${encodeURIComponent(CURRENT_ROOM_ID)}/demo/start`, {
          method: "POST",
          body: JSON.stringify({ exclude_hosts: exclHosts }),
        });
        DEMO_ROOM_ID = CURRENT_ROOM_ID;
        DEMO_STREAM = media;
        const pc = new RTCPeerConnection({ iceServers: [] });
        DEMO_PC = pc;
        media.getTracks().forEach((tr) => {
          pc.addTrack(tr, media);
          tr.onended = () => { stopDemoBroadcast(true); };
        });
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        await new Promise((resolve) => {
          if (pc.iceGatheringState === "complete") return resolve();
          const onState = () => {
            if (pc.iceGatheringState === "complete") {
              pc.removeEventListener("icegatheringstatechange", onState);
              resolve();
            }
          };
          pc.addEventListener("icegatheringstatechange", onState);
          setTimeout(resolve, 2500);
        });
        const res = await fetch(started.whip_path, {
          method: "POST",
          headers: {
            "Content-Type": "application/sdp",
            "X-Demo-Token": started.publish_token,
          },
          body: pc.localDescription ? pc.localDescription.sdp : offer.sdp,
        });
        if (!res.ok) throw new Error(`WHIP HTTP ${res.status}`);
        const answerSdp = await res.text();
        await pc.setRemoteDescription({ type: "answer", sdp: answerSdp });
        setDemoUi(true);
        showToast(t("msg_demo_started"));
      } catch (err) {
        media.getTracks().forEach((tr) => tr.stop());
        await stopDemoBroadcast(false);
        const key = `err_${err.message}`;
        showToast(I18N[key] ? t(key) : err.message, true);
      }
    }
    START_DEMO_FN = startDemoBroadcast;
    STOP_DEMO_FN = stopDemoBroadcast;
    IS_DEMO_ACTIVE_FN = () => !!(DEMO_PC || DEMO_STREAM);
    IS_DEMO_AVAIL_FN = () => !!DEMO_AVAILABLE;
    if (demoBtn) {
      demoBtn.disabled = !DEMO_AVAILABLE;
      if (!DEMO_AVAILABLE) {
        demoBtn.title = t("err_demo_not_installed");
        demoBtn.style.opacity = "0.45";
      }
      demoBtn.addEventListener("click", async () => {
        if (DEMO_PC || DEMO_STREAM) {
          await stopDemoBroadcast(true);
          return;
        }
        await startDemoBroadcast(Array.from(SELECTED_HOSTS));
      });
    }
    $("btn_mode_exam").addEventListener("click", () => {
      $("exam_panel").classList.remove("is-hidden");
      $("attention_panel").classList.add("is-hidden");
      setMode("exam", { exam_allowlist: $("txt_allowlist").value });
    });
    $("btn_apply_exam").addEventListener("click", () => setMode("exam", { exam_allowlist: $("txt_allowlist").value }));
    $("btn_mode_attention").addEventListener("click", () => {
      $("attention_panel").classList.remove("is-hidden");
      $("exam_panel").classList.add("is-hidden");
      setMode("attention", { message: $("txt_attention_msg").value });
    });
    $("btn_apply_attention").addEventListener("click", () => setMode("attention", { message: $("txt_attention_msg").value }));
    $("btn_mute_toggle").addEventListener("click", () => {
      $("chk_mute").checked = !$("chk_mute").checked;
      const room = getCurrentRoom();
      if (room) setMode(room.mode);
    });

    $("btn_wol_room").addEventListener("click", async () => {
      const room = getCurrentRoom();
      if (!room) return;
      try {
        const res = await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/wol`, { method: "POST", body: "{}" });
        showToast(t("msg_wol_sent", { n: (res.sent || []).length }));
      } catch (err) { showToast(err.message, true); }
    });

    $("btn_poweroff_room").addEventListener("click", () => {
      const room = getCurrentRoom();
      if (room) openPoweroffModal(room, [], room.name);
    });

    // Column switcher & batch selection actions
    applyGridCols(GRID_COLS);
    document.querySelectorAll(".col-btn").forEach((btn) => {
      btn.addEventListener("click", () => applyGridCols(btn.dataset.cols));
    });
    $("btn_sel_all").addEventListener("click", () => {
      const room = getCurrentRoom();
      if (!room) return;
      (room.hosts || []).forEach((h) => SELECTED_HOSTS.add(h.host));
      renderRoom();
    });
    $("btn_sel_clear").addEventListener("click", () => {
      SELECTED_HOSTS.clear();
      renderRoom();
    });
    const runBatchOverride = async (mode) => {
      const room = getCurrentRoom();
      if (!room || !SELECTED_HOSTS.size) return;
      for (const h of SELECTED_HOSTS) {
        await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/hosts/${encodeURIComponent(h)}/override`, {
          method: "POST",
          body: JSON.stringify({ mode }),
        }).catch(() => {});
      }
      SELECTED_HOSTS.clear();
      await refreshRooms();
    };
    $("btn_batch_lock").addEventListener("click", () => runBatchOverride("attention"));
    $("btn_batch_unlock").addEventListener("click", () => runBatchOverride("inherit"));
    $("btn_batch_wol").addEventListener("click", async () => {
      const room = getCurrentRoom();
      if (!room || !SELECTED_HOSTS.size) return;
      const hosts = Array.from(SELECTED_HOSTS);
      try {
        const res = await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/wol`, {
          method: "POST",
          body: JSON.stringify({ hosts }),
        });
        showToast(t("msg_wol_sent", { n: (res.sent || []).length }));
        SELECTED_HOSTS.clear();
        renderRoom();
      } catch (err) { showToast(err.message, true); }
    });
    $("btn_batch_poweroff").addEventListener("click", () => {
      const room = getCurrentRoom();
      if (!room || !SELECTED_HOSTS.size) return;
      const hosts = Array.from(SELECTED_HOSTS);
      openPoweroffModal(room, hosts, t("batch_selected", { n: hosts.length }));
    });

    // Resume active session if cookie already present
    try {
      const me = await api("/api/v1/auth/me");
      await enterPortal(me);
    } catch (_) {
      showLogin();
    }
  });
})();
