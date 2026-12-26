/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Minimal fullscreen WHEP viewer for LabWatch Demo Mode (MediaMTX relay via :8443). */
(function () {
  "use strict";
  const params = new URLSearchParams(window.location.search);
  const stream = (params.get("stream") || "").trim();
  const token = (params.get("token") || "").trim();
  const by = (params.get("by") || "").trim();
  const video = document.getElementById("demo_video");
  const statusEl = document.getElementById("demo_status");
  const badgeEl = document.getElementById("demo_badge");

  if (by) badgeEl.textContent = `LabWatch · ${by}`;
  if (!stream || !token) {
    statusEl.textContent = "Missing stream parameters.";
    return;
  }

  let pc = null;
  let retryTimer = null;
  let stopped = false;

  function setStatus(text, hide) {
    statusEl.textContent = text || "";
    statusEl.classList.toggle("hidden", !!hide);
  }

  function scheduleRetry() {
    if (stopped || retryTimer) return;
    retryTimer = window.setTimeout(() => {
      retryTimer = null;
      connect();
    }, 2000);
  }

  async function waitIceComplete(peer) {
    if (peer.iceGatheringState === "complete") return;
    await new Promise((resolve) => {
      const done = () => {
        if (peer.iceGatheringState === "complete") {
          peer.removeEventListener("icegatheringstatechange", done);
          resolve();
        }
      };
      peer.addEventListener("icegatheringstatechange", done);
      window.setTimeout(resolve, 2500);
    });
  }

  async function connect() {
    if (stopped) return;
    if (pc) {
      try { pc.close(); } catch (_) {}
      pc = null;
    }
    setStatus("Connecting to teacher screen…", false);
    const peer = new RTCPeerConnection({ iceServers: [] });
    pc = peer;
    peer.addTransceiver("video", { direction: "recvonly" });

    peer.ontrack = (ev) => {
      if (ev.streams && ev.streams[0]) {
        video.srcObject = ev.streams[0];
        video.play().catch(() => {});
        setStatus("", true);
      }
    };
    peer.onconnectionstatechange = () => {
      const st = peer.connectionState;
      if (st === "connected") {
        setStatus("", true);
      } else if (st === "failed" || st === "disconnected" || st === "closed") {
        setStatus("Reconnecting…", false);
        scheduleRetry();
      }
    };

    try {
      const offer = await peer.createOffer();
      await peer.setLocalDescription(offer);
      await waitIceComplete(peer);
      const res = await fetch(`/api/v1/demo/signal/${encodeURIComponent(stream)}/whep`, {
        method: "POST",
        headers: {
          "Content-Type": "application/sdp",
          "X-Demo-Token": token,
        },
        body: peer.localDescription ? peer.localDescription.sdp : offer.sdp,
      });
      if (!res.ok) {
        if (res.status === 403) {
          stopped = true;
          setStatus("Demo session ended.", false);
          return;
        }
        throw new Error(`HTTP ${res.status}`);
      }
      const answerSdp = await res.text();
      await peer.setRemoteDescription({ type: "answer", sdp: answerSdp });
    } catch (_) {
      setStatus("Waiting for teacher broadcast…", false);
      scheduleRetry();
    }
  }

  window.addEventListener("beforeunload", () => {
    stopped = true;
    if (pc) {
      try { pc.close(); } catch (_) {}
    }
  });

  connect();
})();
