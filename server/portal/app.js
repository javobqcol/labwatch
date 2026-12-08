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
  let POLL_TIMER = null;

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

  function closeModal() {
    $("modal_backdrop").classList.add("is-hidden");
    $("modal_body").innerHTML = "";
    $("modal_foot").innerHTML = "";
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

    const hosts = room.hosts || [];
    const onlineCount = hosts.filter((h) => h.online).length;
    $("room_stats").textContent = t("stats_tpl", { online: onlineCount, total: hosts.length, room: room.name });
    const mb = $("room_mode_badge");
    mb.textContent = modeLabel(room.mode);
    mb.className = `badge ${room.mode === "normal" ? "ok" : (room.mode === "exam" ? "warn" : "err")}`;

    const grid = $("hosts_grid");
    grid.innerHTML = "";
    if (!hosts.length) {
      grid.appendChild(el("p", { class: "muted", text: t("no_hosts") }));
      return;
    }

    const bust = Date.now();
    hosts.forEach((h) => {
      const screenBox = el("div", { class: "screen-box" });
      if (h.has_screen) {
        const imgUrl = `/api/v1/screens/${encodeURIComponent(h.host)}.jpg?t=${h.last_screen_ts || bust}`;
        screenBox.appendChild(el("img", { src: imgUrl, alt: h.host }));
        screenBox.addEventListener("click", () => {
          openModal(`${h.host} · ${h.active_user || t("status_sddm")}`, [
            el("img", { class: "zoom-img", src: `/api/v1/screens/${encodeURIComponent(h.host)}.jpg?t=${Date.now()}`, alt: h.host }),
          ], [{ label: t("btn_cancel"), onClick: closeModal }]);
        });
      } else {
        screenBox.appendChild(el("div", { class: "screen-ph", text: h.online ? t("no_screen") : t("status_offline") }));
      }

      const stText = h.pending_poweroff
        ? t("status_poweroff")
        : (!h.online ? t("status_offline") : (h.active_user ? t("status_online") : t("status_sddm")));
      const stCls = h.pending_poweroff ? "warn" : (h.online ? "ok" : "err");

      const acts = el("div", { class: "host-actions" });
      if (h.online) {
        const isLocked = h.effective_mode === "attention";
        acts.appendChild(el("button", {
          class: `btn sm ${isLocked ? "" : "danger"}`.trim(), type: "button",
          text: isLocked ? t("btn_unlock_host") : t("btn_lock_host"),
          onclick: async () => {
            try {
              await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/hosts/${encodeURIComponent(h.host)}/override`, {
                method: "POST",
                body: JSON.stringify({ mode: isLocked ? "inherit" : "attention" }),
              });
              await refreshRooms();
            } catch (err) { showToast(err.message, true); }
          },
        }));
        acts.appendChild(el("button", {
          class: "btn danger sm", type: "button", text: t("btn_poweroff_host"),
          onclick: () => openPoweroffModal(room, [h.host], h.host),
        }));
      } else if (h.mac) {
        acts.appendChild(el("button", {
          class: "btn sm", type: "button", text: t("btn_wol_host"),
          onclick: async () => {
            try {
              const res = await api(`/api/v1/rooms/${encodeURIComponent(room.id)}/wol`, {
                method: "POST",
                body: JSON.stringify({ hosts: [h.host] }),
              });
              showToast(t("msg_wol_sent", { n: (res.sent || []).length }));
            } catch (err) { showToast(err.message, true); }
          },
        }));
      }

      const card = el("article", { class: `host-card${h.online ? "" : " offline"}` }, [
        screenBox,
        el("div", { class: "host-body" }, [
          el("div", { class: "host-row" }, [
            el("span", { class: "host-name", text: h.host }),
            el("span", { class: `badge ${stCls}`, text: stText }),
          ]),
          el("div", { class: "host-meta", text: `${h.active_user || "-"} · ${h.ip || "-"}` }),
          acts,
        ]),
      ]);
      grid.appendChild(card);
    });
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

  async function openManageRoomsModal() {
    let ous = [];
    try {
      const res = await api("/api/v1/core/ous");
      ous = res.ous || [];
    } catch (_) {}

    const listEl = el("div", { class: "stack" });
    const renderList = () => {
      listEl.innerHTML = "";
      ROOMS.forEach((r) => {
        listEl.appendChild(el("div", { class: "room-list-item" }, [
          el("div", {}, [
            el("strong", { text: r.name }),
            el("div", { class: "muted", text: `${r.match_type}: ${r.match_value || "*"} · groups: ${(r.allowed_groups || []).join(", ") || "*"}` }),
          ]),
          el("button", {
            class: "btn danger sm", type: "button", text: t("btn_delete"),
            onclick: async () => {
              await api(`/api/v1/rooms/${encodeURIComponent(r.id)}`, { method: "DELETE" });
              showToast(t("msg_room_deleted"));
              await refreshRooms();
              renderList();
            },
          }),
        ]));
      });
    };
    renderList();

    const inName = el("input", { type: "text", placeholder: "Computer Lab 1" });
    const selType = el("select", {}, [
      el("option", { value: "ou", text: t("match_ou") }),
      el("option", { value: "prefix", text: t("match_prefix") }),
      el("option", { value: "all", text: t("match_all") }),
    ]);
    const inVal = el("input", { type: "text", list: "core_ou_list", placeholder: "OU=Lab1,OU=Workstations" });
    const dl = el("datalist", { id: "core_ou_list" }, ous.map((o) => el("option", { value: o.rel_dn || o.name })));
    const inGrps = el("input", { type: "text", placeholder: "teachers-lab1, docentes" });
    const inBcast = el("input", { type: "text", placeholder: "255.255.255.255" });

    openModal(t("modal_rooms_title"), [
      listEl,
      dl,
      el("label", {}, [t("fld_room_name"), inName]),
      el("label", {}, [t("fld_match_type"), selType]),
      el("label", {}, [t("fld_match_value"), inVal]),
      el("label", {}, [t("fld_allowed_groups"), inGrps]),
      el("label", {}, [t("fld_wol_bcast"), inBcast]),
    ], [
      { label: t("btn_cancel"), onClick: closeModal },
      {
        label: t("btn_save"), cls: "primary",
        onClick: async () => {
          try {
            await api("/api/v1/rooms", {
              method: "POST",
              body: JSON.stringify({
                name: inName.value.trim(),
                match_type: selType.value,
                match_value: inVal.value.trim(),
                allowed_groups: inGrps.value.trim(),
                wol_broadcast: inBcast.value.trim(),
              }),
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
    $("user_pill").textContent = `${USER.display_name} (${USER.role})`;
    $("btn_manage_rooms").classList.toggle("is-hidden", USER.role !== "admin");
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
    try {
      const h = await fetch("/api/v1/health").then((r) => r.json());
      if (h.org_name) $("login_org").textContent = `${h.org_name} · LabWatch`;
    } catch (_) {}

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

    $("btn_logout").addEventListener("click", async () => {
      await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
      showLogin();
    });

    $("room_select").addEventListener("change", () => {
      CURRENT_ROOM_ID = $("room_select").value;
      localStorage.setItem("labwatch_room", CURRENT_ROOM_ID);
      renderRoom();
    });

    $("btn_manage_rooms").addEventListener("click", openManageRoomsModal);
    $("btn_mode_normal").addEventListener("click", () => setMode("normal"));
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
    $("chk_mute").addEventListener("change", () => {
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

    // Resume active session if cookie already present
    try {
      const me = await api("/api/v1/auth/me");
      await enterPortal(me);
    } catch (_) {
      showLogin();
    }
  });
})();
