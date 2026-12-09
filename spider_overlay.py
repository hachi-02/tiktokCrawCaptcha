"""Procedural Inverse-Kinematics (IK) Wireframe Spider & Neon DOM Highlighter (@rybinfx style) for Playwright."""

from __future__ import annotations

import asyncio
from typing import Any

from playwright.async_api import BrowserContext, Locator, Page

SPIDER_INIT_SCRIPT = r"""
(() => {
  if (window.__foodkolSpiderBooted) return;
  window.__foodkolSpiderBooted = true;

  const STORAGE_KEY = "__foodkol_ik_spider_v2";

  function loadState() {
    try {
      const raw = window.sessionStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") return parsed;
      }
    } catch (_) {}
    return {
      x: 180,
      y: 130,
      heading: 0.4,
      text: "Nhện FoodKOL sẵn sàng bò săn dữ liệu...",
      mood: "info",
      caught: [],
      targetTotal: 5,
      parked: false,
    };
  }

  function saveState(st) {
    try {
      window.sessionStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          x: Math.round(st.x),
          y: Math.round(st.y),
          heading: Number((st.heading || 0).toFixed(2)),
          text: st.text,
          mood: st.mood,
          caught: st.caught || [],
          targetTotal: st.targetTotal || 5,
          parked: Boolean(st.parked),
        })
      );
    } catch (_) {}
  }

  const state = loadState();

  // Body physics & kinematics state (viewport coordinates for body, document coordinates for planted feet)
  const body = {
    x: Number(state.x) || 180,
    y: Number(state.y) || 130,
    vx: 0,
    vy: 0,
    goalX: Number(state.x) || 180,
    goalY: Number(state.y) || 130,
    heading: Number(state.heading) || 0.4,
    speedFactor: 1.0,
  };

  // 8 legs: 4 left (side = -1), 4 right (side = +1), alternating tetrapod groups (0 or 1)
  const LEG_SPECS = [
    { side: -1, angleOff: -0.62, reach: 84, sockFwd: 12, sockSide: 7, group: 0, footColor: "#38bdf8", kneeColor: "#f43f5e" },
    { side:  1, angleOff:  0.62, reach: 84, sockFwd: 12, sockSide: 7, group: 1, footColor: "#ec4899", kneeColor: "#38bdf8" },
    { side: -1, angleOff: -1.18, reach: 98, sockFwd:  4, sockSide: 9, group: 1, footColor: "#22c55e", kneeColor: "#38bdf8" },
    { side:  1, angleOff:  1.18, reach: 98, sockFwd:  4, sockSide: 9, group: 0, footColor: "#facc15", kneeColor: "#f43f5e" },
    { side: -1, angleOff: -1.82, reach: 102, sockFwd: -4, sockSide: 9, group: 0, footColor: "#ec4899", kneeColor: "#e2e8f0" },
    { side:  1, angleOff:  1.82, reach: 102, sockFwd: -4, sockSide: 9, group: 1, footColor: "#fb923c", kneeColor: "#38bdf8" },
    { side: -1, angleOff: -2.42, reach: 90, sockFwd: -12, sockSide: 7, group: 1, footColor: "#38bdf8", kneeColor: "#f43f5e" },
    { side:  1, angleOff:  2.42, reach: 90, sockFwd: -12, sockSide: 7, group: 0, footColor: "#22c55e", kneeColor: "#e2e8f0" },
  ];

  const UPPER_LEN = 54;
  const LOWER_LEN = 62;

  const legs = LEG_SPECS.map((spec) => {
    const a = body.heading + spec.angleOff;
    const fx = body.x + Math.cos(a) * spec.reach;
    const fy = body.y + Math.sin(a) * spec.reach;
    return {
      spec,
      docX: fx + (window.scrollX || 0),
      docY: fy + (window.scrollY || 0),
      startDocX: fx + (window.scrollX || 0),
      startDocY: fy + (window.scrollY || 0),
      targetDocX: fx + (window.scrollX || 0),
      targetDocY: fy + (window.scrollY || 0),
      stepProgress: 1.0,
      stepDuration: 170,
      stepStartAt: 0,
      flashUntil: 0,
      snapElement: null,
    };
  });

  // Track touched DOM nodes for automatic clean restoration
  const touchedRecords = new Map();
  const TOUCH_VARIANTS = [
    "fk-dom-cyan",
    "fk-dom-magenta",
    "fk-dom-green",
    "fk-dom-orange",
    "fk-dom-tilt-left",
    "fk-dom-tilt-right",
  ];

  function htmlEl(tag, attrs = {}, text = "") {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "className") node.className = String(v);
      else node.setAttribute(k, String(v));
    }
    if (text) node.textContent = text;
    return node;
  }

  function buildStyles() {
    const style = document.createElement("style");
    style.id = "foodkol-spider-styles";
    style.textContent = `
      #foodkol-spider-layer {
        position: fixed !important;
        inset: 0 !important;
        width: 100vw !important;
        height: 100vh !important;
        pointer-events: none !important;
        z-index: 2147483646 !important;
        overflow: hidden !important;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif !important;
      }
      #foodkol-ik-canvas {
        position: absolute !important;
        inset: 0 !important;
        width: 100% !important;
        height: 100% !important;
        pointer-events: none !important;
      }
      #foodkol-spider-target {
        position: fixed;
        left: 0;
        top: 0;
        width: 0;
        height: 0;
        opacity: 0;
        border-radius: 6px;
        border: 1.8px solid #38bdf8;
        box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.2), inset 0 0 12px rgba(56, 189, 248, 0.12);
        transition: transform 280ms cubic-bezier(0.22, 1, 0.36, 1), width 220ms ease, height 220ms ease, opacity 200ms ease, border-color 180ms ease;
        pointer-events: none;
      }
      #foodkol-spider-target.mood-success {
        border-color: #22c55e;
        box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.28), inset 0 0 16px rgba(34, 197, 94, 0.16);
      }
      #foodkol-spider-target.mood-skip {
        border-color: #94a3b8;
      }
      #foodkol-spider-bubble {
        position: fixed;
        left: 0;
        top: 0;
        white-space: nowrap;
        max-width: 320px;
        overflow: hidden;
        text-overflow: ellipsis;
        padding: 5px 11px;
        border-radius: 999px;
        font-size: 11.5px;
        font-weight: 700;
        background: rgba(15, 23, 42, 0.9);
        color: #f8fafc;
        border: 1.5px solid #38bdf8;
        box-shadow: 0 6px 18px rgba(15, 23, 42, 0.4);
        pointer-events: none;
        will-change: transform;
      }
      #foodkol-spider-bubble.mood-success {
        border-color: #22c55e;
        color: #dcfce7;
        background: rgba(6, 78, 59, 0.92);
      }
      #foodkol-spider-bubble.mood-warn {
        border-color: #f59e0b;
        color: #fef3c7;
        background: rgba(120, 53, 15, 0.95);
      }
      #foodkol-spider-bubble.mood-skip {
        border-color: #94a3b8;
        color: #cbd5e1;
      }
      #foodkol-spider-hud {
        position: fixed;
        right: 16px;
        bottom: 16px;
        width: 276px;
        padding: 10px 13px;
        border-radius: 10px;
        background: rgba(15, 23, 42, 0.88);
        color: #f8fafc;
        border: 1px solid rgba(56, 189, 248, 0.45);
        box-shadow: 0 12px 28px rgba(15, 23, 42, 0.45);
        pointer-events: none;
      }
      .fk-hud-title {
        display: flex;
        align-items: center;
        justify-content: space-between;
        font-size: 10.5px;
        font-weight: 800;
        letter-spacing: 0.06em;
        color: #38bdf8;
        text-transform: uppercase;
        margin-bottom: 4px;
      }
      .fk-hud-count {
        font-size: 13.5px;
        font-weight: 800;
        color: #ffffff;
        margin-bottom: 3px;
      }
      .fk-hud-status {
        font-size: 11px;
        color: #cbd5e1;
        line-height: 1.35;
        margin-bottom: 6px;
      }
      .fk-hud-chips {
        display: flex;
        flex-wrap: wrap;
        gap: 4px;
      }
      .fk-chip {
        padding: 2px 7px;
        border-radius: 999px;
        font-size: 10.5px;
        font-weight: 700;
        background: rgba(34, 197, 94, 0.2);
        color: #86efac;
        border: 1px solid rgba(34, 197, 94, 0.45);
      }

      /* @rybinfx-style interactive DOM highlight, magnification & subtle leg-kick tilt */
      [data-fk-touched] {
        transition: transform 220ms cubic-bezier(0.22, 1, 0.36, 1),
                    background-color 180ms ease,
                    outline-color 180ms ease,
                    color 180ms ease !important;
        border-radius: 3px !important;
      }
      .fk-dom-cyan {
        outline: 1.6px solid #38bdf8 !important;
        outline-offset: 2px !important;
        background-color: rgba(56, 189, 248, 0.16) !important;
        transform: scale(1.13) !important;
      }
      .fk-dom-magenta {
        background-color: rgba(236, 72, 153, 0.85) !important;
        color: #ffffff !important;
        outline: 1.5px solid #f472b6 !important;
        outline-offset: 1px !important;
        transform: scale(1.16) !important;
      }
      .fk-dom-green {
        outline: 1.6px solid #22c55e !important;
        outline-offset: 2px !important;
        background-color: rgba(34, 197, 94, 0.16) !important;
        transform: scale(1.12) !important;
      }
      .fk-dom-orange {
        background-color: rgba(249, 115, 22, 0.86) !important;
        color: #ffffff !important;
        outline: 1.5px solid #fb923c !important;
        outline-offset: 1px !important;
        transform: scale(1.15) !important;
      }
      .fk-dom-tilt-left {
        outline: 1.6px solid #e879f9 !important;
        outline-offset: 2px !important;
        background-color: rgba(217, 70, 239, 0.2) !important;
        transform: scale(1.12) rotate(-5.5deg) !important;
      }
      .fk-dom-tilt-right {
        outline: 1.6px solid #38bdf8 !important;
        outline-offset: 2px !important;
        background-color: rgba(56, 189, 248, 0.2) !important;
        transform: scale(1.12) rotate(5.5deg) !important;
      }
    `;
    return style;
  }

  let layer = null;
  let canvas = null;
  let ctx = null;
  let targetBox = null;
  let bubble = null;
  let hudCount = null;
  let hudStatus = null;
  let hudChips = null;
  let dpr = 1;

  function resizeCanvas() {
    if (!canvas) return;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = window.innerWidth;
    const h = window.innerHeight;
    if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
      canvas.width = Math.floor(w * dpr);
      canvas.height = Math.floor(h * dpr);
      ctx = canvas.getContext("2d");
    }
  }

  function ensureMounted() {
    const root = document.documentElement;
    if (!root) return false;

    if (!document.getElementById("foodkol-spider-styles")) {
      (document.head || root).appendChild(buildStyles());
    }

    const existing = document.getElementById("foodkol-spider-layer");
    if (existing && layer && canvas) {
      resizeCanvas();
      return true;
    }

    layer = htmlEl("div", { id: "foodkol-spider-layer", "aria-hidden": "true" });
    canvas = htmlEl("canvas", { id: "foodkol-ik-canvas" });
    layer.appendChild(canvas);

    targetBox = htmlEl("div", { id: "foodkol-spider-target" });
    layer.appendChild(targetBox);

    bubble = htmlEl("div", { id: "foodkol-spider-bubble" }, state.text);
    layer.appendChild(bubble);

    const hud = htmlEl("div", { id: "foodkol-spider-hud" });
    const titleRow = htmlEl("div", { className: "fk-hud-title" });
    titleRow.appendChild(htmlEl("span", {}, "Web Crawler /[·]\\ · TikTok"));
    titleRow.appendChild(htmlEl("span", {}, "IK LIVE"));
    hudCount = htmlEl("div", { className: "fk-hud-count" });
    hudStatus = htmlEl("div", { className: "fk-hud-status" });
    hudChips = htmlEl("div", { className: "fk-hud-chips" });
    hud.appendChild(titleRow);
    hud.appendChild(hudCount);
    hud.appendChild(hudStatus);
    hud.appendChild(hudChips);
    layer.appendChild(hud);

    root.appendChild(layer);
    resizeCanvas();
    refreshHud();
    return true;
  }

  function refreshHud() {
    if (bubble) {
      bubble.textContent = state.text || "";
      bubble.className = "";
      if (state.mood === "success") bubble.classList.add("mood-success");
      else if (state.mood === "warn") bubble.classList.add("mood-warn");
      else if (state.mood === "skip") bubble.classList.add("mood-skip");
    }
    if (hudCount) {
      const cLen = Array.isArray(state.caught) ? state.caught.length : 0;
      hudCount.textContent = `Giỏ chiến lợi phẩm: ${cLen} / ${state.targetTotal || cLen} KOL mới`;
    }
    if (hudStatus) {
      hudStatus.textContent = state.text || "Đang bò...";
    }
    if (hudChips) {
      while (hudChips.firstChild) hudChips.removeChild(hudChips.firstChild);
      const recent = (state.caught || []).slice(-5);
      for (const u of recent) {
        hudChips.appendChild(htmlEl("span", { className: "fk-chip" }, `@${u}`));
      }
    }
  }

  // Safely check if a DOM node is eligible for foot-touch highlight/scale/tilt
  function isSafeTouchElement(el) {
    if (!el || el.nodeType !== 1) return false;
    if (layer && layer.contains(el)) return false;
    const tag = el.tagName;
    if (
      tag === "HTML" || tag === "BODY" || tag === "MAIN" || tag === "SECTION" ||
      tag === "INPUT" || tag === "TEXTAREA" || tag === "BUTTON" || tag === "SELECT" ||
      tag === "VIDEO" || tag === "CANVAS" || tag === "IFRAME" || tag === "SVG" || tag === "PATH" || tag === "IMG"
    ) {
      return false;
    }
    if (el.closest("#captcha_container, .captcha-verify-container, .secsdk-captcha-wrapper, #tiktok-verify-ele, #foodkol-spider-layer")) {
      return false;
    }
    if (el.childElementCount > 4) return false;
    const txt = (el.textContent || "").trim();
    if (txt.length < 2 || txt.length > 160) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 16 || r.width > 430 || r.height < 10 || r.height > 76) return false;
    return true;
  }

  function restoreElement(el) {
    const rec = touchedRecords.get(el);
    if (!rec) return;
    clearTimeout(rec.timer);
    el.classList.remove(...TOUCH_VARIANTS);
    el.removeAttribute("data-fk-touched");
    touchedRecords.delete(el);
  }

  function restoreAllTouched() {
    for (const el of Array.from(touchedRecords.keys())) {
      restoreElement(el);
    }
  }

  function touchDomElement(el) {
    if (state.parked || !isSafeTouchElement(el)) return;

    if (touchedRecords.has(el)) {
      const existing = touchedRecords.get(el);
      clearTimeout(existing.timer);
      existing.timer = setTimeout(() => restoreElement(el), 1650);
      return;
    }

    // Cap simultaneous active DOM mutations for 60fps cleanliness
    if (touchedRecords.size >= 14) {
      const oldest = touchedRecords.keys().next().value;
      if (oldest) restoreElement(oldest);
    }

    const cls = TOUCH_VARIANTS[Math.floor(Math.random() * TOUCH_VARIANTS.length)];
    el.setAttribute("data-fk-touched", "1");
    el.classList.add(cls);
    const timer = setTimeout(() => restoreElement(el), 1650 + Math.random() * 650);
    touchedRecords.set(el, { cls, timer });
  }

  // Probe near ideal foot landing screen coordinate for a real text/link foothold
  function findDomFoothold(idealClientX, idealClientY) {
    if (state.parked) return null;
    const w = window.innerWidth;
    const h = window.innerHeight;
    const cx = Math.max(8, Math.min(w - 8, idealClientX));
    const cy = Math.max(8, Math.min(h - 8, idealClientY));

    const offsets = [
      [0, 0],
      [14, -10],
      [-14, 10],
      [0, 16],
    ];
    for (const [ox, oy] of offsets) {
      const px = Math.max(6, Math.min(w - 6, cx + ox));
      const py = Math.max(6, Math.min(h - 6, cy + oy));
      let stack = [];
      try {
        stack = document.elementsFromPoint(px, py) || [];
      } catch (_) {
        stack = [];
      }
      for (const candidate of stack) {
        let cur = candidate;
        for (let depth = 0; depth < 3 && cur; depth++) {
          if (isSafeTouchElement(cur)) {
            const r = cur.getBoundingClientRect();
            const anchorX = Math.max(r.left + 6, Math.min(r.right - 6, px));
            const anchorY = Math.max(r.top + 4, Math.min(r.bottom - 4, py));
            return { el: cur, clientX: anchorX, clientY: anchorY };
          }
          cur = cur.parentElement;
        }
      }
    }
    return null;
  }

  // Solve 2-segment arachnid IK in screen space with elevated knee arch
  function solveKnee(sx, sy, fx, fy, side) {
    const dx = fx - sx;
    const dy = fy - sy;
    const distRaw = Math.hypot(dx, dy) || 1;
    const maxReach = UPPER_LEN + LOWER_LEN - 2;
    const d = Math.min(Math.max(distRaw, 14), maxReach);

    const cosA = Math.min(
      1,
      Math.max(-1, (d * d + UPPER_LEN * UPPER_LEN - LOWER_LEN * LOWER_LEN) / (2 * d * UPPER_LEN))
    );
    const angleBase = Math.atan2(dy, dx);
    const bend = Math.acos(cosA);

    // Choose the knee solution that arches upward (negative screen Y) & splays naturally outward
    const cand1Angle = angleBase - bend;
    const cand2Angle = angleBase + bend;
    const k1x = sx + Math.cos(cand1Angle) * UPPER_LEN;
    const k1y = sy + Math.sin(cand1Angle) * UPPER_LEN - 14;
    const k2x = sx + Math.cos(cand2Angle) * UPPER_LEN;
    const k2y = sy + Math.sin(cand2Angle) * UPPER_LEN - 14;

    if (k1y <= k2y) {
      return { kx: k1x + side * 4, ky: k1y };
    }
    return { kx: k2x + side * 4, ky: k2y };
  }

  function bodyToScreen(localFwd, localSide, cosH, sinH) {
    return {
      x: body.x + localFwd * cosH - localSide * sinH,
      y: body.y + localFwd * sinH + localSide * cosH,
    };
  }

  let lastTs = performance.now();

  function tick(now) {
    requestAnimationFrame(tick);
    if (!canvas || !ctx) {
      ensureMounted();
      return;
    }

    const dt = Math.min((now - lastTs) / 1000, 0.05);
    lastTs = now;

    // Subtle idle micro-probing when standing still and not parked
    let targetX = body.goalX;
    let targetY = body.goalY;
    if (!state.parked) {
      targetX += Math.cos(now * 0.0017) * 9;
      targetY += Math.sin(now * 0.0023) * 7;
    }

    const toX = targetX - body.x;
    const toY = targetY - body.y;
    const distToGoal = Math.hypot(toX, toY);

    // Smooth critically-damped spring toward goal
    const stiffness = 13.5 * body.speedFactor;
    const damping = 6.8;
    body.vx += (toX * stiffness - body.vx * damping) * dt;
    body.vy += (toY * stiffness - body.vy * damping) * dt;
    body.x += body.vx * dt;
    body.y += body.vy * dt;

    const speed = Math.hypot(body.vx, body.vy);
    if (speed > 12) {
      const desiredHeading = Math.atan2(body.vy, body.vx);
      let diff = desiredHeading - body.heading;
      while (diff > Math.PI) diff -= Math.PI * 2;
      while (diff < -Math.PI) diff += Math.PI * 2;
      body.heading += diff * Math.min(1, dt * 8.5);
    }

    const scrollX = window.scrollX || 0;
    const scrollY = window.scrollY || 0;
    const scale = state.parked ? 0.52 : 1.0;
    const cosH = Math.cos(body.heading);
    const sinH = Math.sin(body.heading);

    // Count how many legs in each tetrapod group are currently airborne
    const steppingGroup = [0, 0];
    for (const leg of legs) {
      if (leg.stepProgress < 1.0) steppingGroup[leg.spec.group]++;
    }

    // Update leg stepping & IK
    for (const leg of legs) {
      const sp = leg.spec;
      const idealAngle = body.heading + sp.angleOff;
      const reach = sp.reach * scale;
      const leadX = Math.max(-28, Math.min(28, body.vx * 0.11));
      const leadY = Math.max(-28, Math.min(28, body.vy * 0.11));
      const idealClientX = body.x + Math.cos(idealAngle) * reach + leadX;
      const idealClientY = body.y + Math.sin(idealAngle) * reach + leadY;

      if (leg.stepProgress < 1.0) {
        const elapsed = now - leg.stepStartAt;
        const t = Math.min(1.0, elapsed / leg.stepDuration);
        const smooth = t * t * (3 - 2 * t);
        const lift = Math.sin(Math.PI * t) * (22 * scale);
        leg.docX = leg.startDocX + (leg.targetDocX - leg.startDocX) * smooth;
        leg.docY = leg.startDocY + (leg.targetDocY - leg.startDocY) * smooth - lift;
        leg.stepProgress = t;

        if (t >= 1.0) {
          leg.docX = leg.targetDocX;
          leg.docY = leg.targetDocY;
          leg.flashUntil = now + 380;
          if (leg.snapElement) {
            touchDomElement(leg.snapElement);
            leg.snapElement = null;
          }
        }
      } else {
        const curClientX = leg.docX - scrollX;
        const curClientY = leg.docY - scrollY;
        const drift = Math.hypot(idealClientX - curClientX, idealClientY - curClientY);
        const otherGroup = 1 - sp.group;
        const maxDrift = (state.parked ? 34 : 62) * scale;

        if (drift > maxDrift && (steppingGroup[otherGroup] === 0 || drift > maxDrift * 1.65)) {
          steppingGroup[sp.group]++;
          leg.startDocX = leg.docX;
          leg.startDocY = leg.docY;

          const foothold = findDomFoothold(idealClientX, idealClientY);
          if (foothold) {
            leg.targetDocX = foothold.clientX + scrollX;
            leg.targetDocY = foothold.clientY + scrollY;
            leg.snapElement = foothold.el;
          } else {
            leg.targetDocX = idealClientX + scrollX + (Math.random() - 0.5) * 10;
            leg.targetDocY = idealClientY + scrollY + (Math.random() - 0.5) * 10;
            leg.snapElement = null;
          }
          leg.stepDuration = distToGoal > 120 ? 135 : 185;
          leg.stepStartAt = now;
          leg.stepProgress = 0.01;
        }
      }
    }

    // Position floating speech bubble cleanly near spider body without going off-screen
    if (bubble) {
      const bw = bubble.offsetWidth || 220;
      let bx = body.x + 42;
      if (bx + bw > window.innerWidth - 16) {
        bx = Math.max(12, body.x - bw - 42);
      }
      const by = Math.max(12, Math.min(window.innerHeight - 44, body.y - 46));
      bubble.style.transform = `translate3d(${Math.round(bx)}px, ${Math.round(by)}px, 0)`;
    }

    // Render crisp procedural wireframe spider on Canvas
    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);

    // Subtle silk thread from top viewport edge
    ctx.beginPath();
    ctx.setLineDash([4, 4]);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.35)";
    ctx.lineWidth = 1.1;
    ctx.moveTo(body.x, 0);
    ctx.lineTo(body.x, body.y);
    ctx.stroke();
    ctx.setLineDash([]);

    const solvedJoints = [];
    for (const leg of legs) {
      const sp = leg.spec;
      const sock = bodyToScreen(sp.sockFwd * scale, sp.sockSide * sp.side * scale, cosH, sinH);
      const fx = leg.docX - scrollX;
      const fy = leg.docY - scrollY;
      const knee = solveKnee(sock.x, sock.y, fx, fy, sp.side);
      solvedJoints.push({ leg, sock, knee, fx, fy });
    }

    // Secondary geometric cross-webbing between adjacent knees (signature @rybinfx wireframe mesh feel)
    ctx.lineWidth = 0.9;
    for (let i = 0; i < solvedJoints.length - 2; i++) {
      const a = solvedJoints[i];
      const b = solvedJoints[i + 2];
      ctx.beginPath();
      ctx.strokeStyle = i % 2 === 0 ? "rgba(56, 189, 248, 0.26)" : "rgba(244, 63, 94, 0.28)";
      ctx.moveTo(a.knee.kx, a.knee.ky);
      ctx.lineTo(b.knee.kx, b.knee.ky);
      ctx.stroke();
    }

    // Draw 8 articulated 2-bone wireframe legs
    for (const j of solvedJoints) {
      const sp = j.leg.spec;
      const isFlashing = now < j.leg.flashUntil;

      // Upper femur segment (cyan/blue wireframe)
      ctx.beginPath();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.55;
      ctx.moveTo(j.sock.x, j.sock.y);
      ctx.lineTo(j.knee.kx, j.knee.ky);
      ctx.stroke();

      // Lower tibia/tarsus segment (crisp white-cyan or red-accent wireframe)
      ctx.beginPath();
      ctx.strokeStyle = sp.group === 0 ? "#e2e8f0" : "#60a5fa";
      ctx.lineWidth = 1.35;
      ctx.moveTo(j.knee.kx, j.knee.ky);
      ctx.lineTo(j.fx, j.fy);
      ctx.stroke();

      // Red geometric tendon line from abdomen center to knee
      const rearHub = bodyToScreen(-12 * scale, 0, cosH, sinH);
      ctx.beginPath();
      ctx.strokeStyle = "rgba(239, 68, 68, 0.48)";
      ctx.lineWidth = 0.95;
      ctx.moveTo(rearHub.x, rearHub.y);
      ctx.lineTo(j.knee.kx, j.knee.ky);
      ctx.stroke();

      // Touchdown ripple ring
      if (isFlashing) {
        const prog = 1 - (j.leg.flashUntil - now) / 380;
        ctx.beginPath();
        ctx.strokeStyle = sp.footColor;
        ctx.globalAlpha = Math.max(0, 0.85 - prog * 0.85);
        ctx.lineWidth = 1.5;
        ctx.arc(j.fx, j.fy, 4 + prog * 13, 0, Math.PI * 2);
        ctx.stroke();
        ctx.globalAlpha = 1;
      }

      // Shoulder dot
      ctx.beginPath();
      ctx.fillStyle = "#f8fafc";
      ctx.arc(j.sock.x, j.sock.y, 2.0, 0, Math.PI * 2);
      ctx.fill();

      // Knee neon joint dot
      ctx.beginPath();
      ctx.fillStyle = sp.kneeColor;
      ctx.arc(j.knee.kx, j.knee.ky, 2.8, 0, Math.PI * 2);
      ctx.fill();

      // Foot neon tip dot
      ctx.beginPath();
      ctx.fillStyle = sp.footColor;
      ctx.arc(j.fx, j.fy, isFlashing ? 4.3 : 3.3, 0, Math.PI * 2);
      ctx.fill();
    }

    // Draw polyhedral wireframe body (Cephalothorax + Abdomen)
    const nose = bodyToScreen(20 * scale, 0, cosH, sinH);
    const headL = bodyToScreen(9 * scale, -9 * scale, cosH, sinH);
    const headR = bodyToScreen(9 * scale, 9 * scale, cosH, sinH);
    const waist = bodyToScreen(-2 * scale, 0, cosH, sinH);
    const abdL = bodyToScreen(-14 * scale, -13 * scale, cosH, sinH);
    const abdR = bodyToScreen(-14 * scale, 13 * scale, cosH, sinH);
    const tail = bodyToScreen(-28 * scale, 0, cosH, sinH);

    // Subtle dark translucent core fill so wireframe pops over both dark & light TikTok themes
    ctx.beginPath();
    ctx.fillStyle = "rgba(15, 23, 42, 0.55)";
    ctx.moveTo(nose.x, nose.y);
    ctx.lineTo(headR.x, headR.y);
    ctx.lineTo(waist.x, waist.y);
    ctx.lineTo(abdR.x, abdR.y);
    ctx.lineTo(tail.x, tail.y);
    ctx.lineTo(abdL.x, abdL.y);
    ctx.lineTo(waist.x, waist.y);
    ctx.lineTo(headL.x, headL.y);
    ctx.closePath();
    ctx.fill();

    // Cyan outer wireframe perimeter
    ctx.beginPath();
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.6;
    ctx.moveTo(nose.x, nose.y);
    ctx.lineTo(headR.x, headR.y);
    ctx.lineTo(waist.x, waist.y);
    ctx.lineTo(abdR.x, abdR.y);
    ctx.lineTo(tail.x, tail.y);
    ctx.lineTo(abdL.x, abdL.y);
    ctx.lineTo(waist.x, waist.y);
    ctx.lineTo(headL.x, headL.y);
    ctx.closePath();
    ctx.stroke();

    // Internal white & red structural wireframe ribs
    ctx.beginPath();
    ctx.strokeStyle = "#f8fafc";
    ctx.lineWidth = 1.25;
    ctx.moveTo(nose.x, nose.y);
    ctx.lineTo(tail.x, tail.y);
    ctx.moveTo(headL.x, headL.y);
    ctx.lineTo(headR.x, headR.y);
    ctx.stroke();

    ctx.beginPath();
    ctx.strokeStyle = "#f43f5e";
    ctx.lineWidth = 1.2;
    ctx.moveTo(abdL.x, abdL.y);
    ctx.lineTo(abdR.x, abdR.y);
    ctx.moveTo(waist.x, waist.y);
    ctx.lineTo(abdL.x, abdL.y);
    ctx.moveTo(waist.x, waist.y);
    ctx.lineTo(abdR.x, abdR.y);
    ctx.stroke();

    // Glowing arachnid eyes at nose
    const eyeL = bodyToScreen(17 * scale, -3.5 * scale, cosH, sinH);
    const eyeR = bodyToScreen(17 * scale, 3.5 * scale, cosH, sinH);
    for (const eye of [eyeL, eyeR]) {
      ctx.beginPath();
      ctx.fillStyle = "#ec4899";
      ctx.arc(eye.x, eye.y, 2.3, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.restore();
  }

  window.addEventListener("resize", resizeCanvas);

  window.__foodkolSpider = {
    moveTo(x, y, text = "", mood = "info", durationMs = 580) {
      ensureMounted();
      state.parked = false;
      const nx = Math.max(48, Math.min(window.innerWidth - 48, Number(x) || body.goalX));
      const ny = Math.max(48, Math.min(window.innerHeight - 48, Number(y) || body.goalY));
      body.goalX = nx;
      body.goalY = ny;
      body.speedFactor = durationMs < 380 ? 1.45 : 1.0;

      state.x = nx;
      state.y = ny;
      state.heading = body.heading;
      if (text) state.text = text;
      if (mood) state.mood = mood;
      saveState(state);
      refreshHud();
    },

    say(text, mood = "info") {
      ensureMounted();
      state.text = text;
      state.mood = mood;
      saveState(state);
      refreshHud();
    },

    highlightRect(x, y, w, h, mood = "scan") {
      ensureMounted();
      if (!targetBox) return;
      targetBox.className = mood ? `mood-${mood}` : "";
      targetBox.style.width = `${Math.max(24, Number(w) || 0)}px`;
      targetBox.style.height = `${Math.max(24, Number(h) || 0)}px`;
      targetBox.style.transform = `translate3d(${Number(x) || 0}px, ${Number(y) || 0}px, 0)`;
      targetBox.style.opacity = "1";
    },

    clearHighlight() {
      if (targetBox) targetBox.style.opacity = "0";
    },

    updateBasket(caughtList, targetTotal, statusText = "") {
      ensureMounted();
      if (Array.isArray(caughtList)) state.caught = caughtList;
      if (targetTotal) state.targetTotal = Number(targetTotal);
      if (statusText) {
        state.text = statusText;
        state.mood = "success";
      }
      saveState(state);
      refreshHud();
    },

    parkCorner(message) {
      ensureMounted();
      state.parked = true;
      restoreAllTouched();
      if (targetBox) targetBox.style.opacity = "0";
      const px = Math.max(120, window.innerWidth - 88);
      const py = 74;
      body.goalX = px;
      body.goalY = py;
      state.x = px;
      state.y = py;
      state.text = message || "Tạm nghỉ chờ sếp xác thực...";
      state.mood = "warn";
      saveState(state);
      refreshHud();
    },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", ensureMounted, { once: true });
  } else {
    ensureMounted();
  }
  setInterval(ensureMounted, 500);
  requestAnimationFrame(tick);
})();
"""


async def install_spider(context: BrowserContext) -> None:
    """Register the IK Wireframe Spider Overlay init script on a Playwright BrowserContext."""
    await context.add_init_script(SPIDER_INIT_SCRIPT)


async def ensure_spider(page: Page) -> None:
    """Ensure the Spider Overlay is mounted on the active page."""
    try:
        exists = await page.evaluate("() => Boolean(window.__foodkolSpider)")
        if not exists:
            await page.evaluate(SPIDER_INIT_SCRIPT)
    except Exception:
        pass


async def spider_say(page: Page, text: str, mood: str = "info") -> None:
    try:
        await ensure_spider(page)
        await page.evaluate(
            "([t, m]) => window.__foodkolSpider && window.__foodkolSpider.say(t, m)",
            [text, mood],
        )
    except Exception:
        pass


async def spider_update_basket(
    page: Page,
    caught: list[str],
    target_total: int,
    status_text: str = "",
) -> None:
    try:
        await ensure_spider(page)
        await page.evaluate(
            "([c, tot, txt]) => window.__foodkolSpider && window.__foodkolSpider.updateBasket(c, tot, txt)",
            [caught, target_total, status_text],
        )
    except Exception:
        pass


async def spider_move_to(
    page: Page,
    x: float,
    y: float,
    text: str = "",
    mood: str = "info",
    duration_ms: int = 580,
) -> None:
    try:
        await ensure_spider(page)
        await page.evaluate(
            "([px, py, txt, md, dur]) => window.__foodkolSpider && window.__foodkolSpider.moveTo(px, py, txt, md, dur)",
            [x, y, text, mood, duration_ms],
        )
        await asyncio.sleep(duration_ms / 1000.0 + 0.08)
    except Exception:
        pass


async def spider_clear_highlight(page: Page) -> None:
    try:
        await page.evaluate("() => window.__foodkolSpider && window.__foodkolSpider.clearHighlight()")
    except Exception:
        pass


async def spider_park_for_captcha(page: Page, message: str) -> None:
    try:
        await ensure_spider(page)
        await page.evaluate(
            "(msg) => window.__foodkolSpider && window.__foodkolSpider.parkCorner(msg)",
            message,
        )
    except Exception:
        pass


async def spider_crawl_to_locator(
    page: Page,
    locator: Locator,
    text: str = "",
    mood: str = "scan",
    duration_ms: int = 580,
) -> dict[str, Any] | None:
    """Scroll target locator into view if needed, walk the IK spider onto it, and highlight."""
    try:
        target = locator.first
        if await target.count() == 0:
            return None
        try:
            await target.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass
        if not await target.is_visible(timeout=800):
            return None

        box = await target.bounding_box()
        if not box or box["width"] < 6 or box["height"] < 6:
            return None

        await ensure_spider(page)
        dest_x = box["x"] + min(box["width"] * 0.45, 140.0)
        dest_y = box["y"] + min(box["height"] * 0.45, 95.0)
        hl_mood = "success" if mood == "success" else ("skip" if mood == "skip" else "scan")
        await page.evaluate(
            """([dx, dy, txt, md, dur, bx, by, bw, bh, hlm]) => {
                if (!window.__foodkolSpider) return;
                window.__foodkolSpider.highlightRect(bx, by, bw, bh, hlm);
                window.__foodkolSpider.moveTo(dx, dy, txt, md, dur);
            }""",
            [
                dest_x,
                dest_y,
                text,
                "success" if mood == "success" else ("skip" if mood == "skip" else "info"),
                duration_ms,
                box["x"],
                box["y"],
                box["width"],
                box["height"],
                hl_mood,
            ],
        )
        await asyncio.sleep(duration_ms / 1000.0 + 0.12)
        return box
    except Exception:
        return None
