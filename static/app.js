// Pocket Desk phone client.
//
// Trackpad mode (default): slide one finger anywhere to move the pointer, tap = click,
//   two-finger tap = right click, hold then slide = drag.
// Touch mode: tap where you want to click, long press = right click, drag = mouse drag.
// Both: two-finger drag = scroll, pinch = zoom, 🔍 cycles zoom and follows the pointer.
// From a laptop or desktop browser, a mouse or touchpad points straight at the picture and
// the keyboard types on the PC (see "mouse and touchpad" and "a laptop's own keyboard").
// Text copied on either side can be pasted on the other (see "clipboard"), and the PC's sound
// can play here (see "sound").
"use strict";

const stage = document.getElementById("stage");
const canvas = document.getElementById("screen");
const ctx = canvas.getContext("2d");
const statusEl = document.getElementById("status");
const cursorEl = document.getElementById("cursor");
const kbd = document.getElementById("kbd");
const modeBtn = document.querySelector('[data-act="mode"]');
const zoomBtn = document.querySelector('[data-act="zoom"]');

let ws = null;
let failures = 0;
let mode = localStorage.getItem("pdMode") || "trackpad";
let speed = Math.min(3, Math.max(0.3, parseFloat(localStorage.getItem("pdSpeed")) || 1));
// On a Mac, ⌘ is what Ctrl is on Windows (⌘C copies), so it's sent as Ctrl.
const isMac = /mac|iphone|ipad/i.test(navigator.userAgentData?.platform || navigator.platform || "");

// ---------- status ----------
let statusTimer = null;
function setStatus(text, ms) {
  statusEl.textContent = text;
  statusEl.classList.remove("hidden");
  clearTimeout(statusTimer);
  if (ms) statusTimer = setTimeout(() => statusEl.classList.add("hidden"), ms);
}

// ---------- connection ----------
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  let opened = false;
  ws.onopen = () => {
    opened = true; failures = 0;
    const r = (n) => Math.round(n * 100) / 100;
    send({ t: "hello", sw: screen.width, sh: screen.height, iw: innerWidth, ih: innerHeight,
           cw: document.documentElement.clientWidth, vw: vv ? r(vv.width) : 0,
           vh: vv ? r(vv.height) : 0, vs: vv ? r(vv.scale) : 0, dpr: devicePixelRatio, k: r(pageK) });
    if (/onnecting/.test(statusEl.textContent)) setStatus("Live", 1200);
    if (!clipCard.hidden) send({ t: "clipget" });   // the card opened while offline
    if (sound.on) send({ t: "sound", on: true });
    needSent = 0; reportNeed();
  };
  ws.onmessage = async (e) => {
    if (typeof e.data === "string") {
      try { onText(JSON.parse(e.data)); } catch { /* ignore */ }
      return;
    }
    if (new Uint8Array(e.data, 0, 1)[0] === 1) { playSound(e.data); return; }   // (a frame starts 0xFF)
    try {
      const bmp = await createImageBitmap(new Blob([e.data], { type: "image/jpeg" }));
      if (canvas.width !== bmp.width || canvas.height !== bmp.height) {
        // A sharper (or plainer) frame of the same screen keeps the view as it is; another
        // screen, or the first frame, starts from the whole screen.
        const same = canvas.width && Math.abs(canvas.width / canvas.height - bmp.width / bmp.height) < 0.01;
        canvas.width = bmp.width; canvas.height = bmp.height;
        if (same) { clampView(); apply(); } else { fitNow(); restoreZoom(); }
      }
      ctx.drawImage(bmp, 0, 0);
      bmp.close();
    } catch { /* skip a bad frame */ }
  };
  ws.onclose = () => {
    ws = null;
    if (!opened) failures++;
    // Repeated refusals usually mean the login expired: reload shows the login page.
    if (failures >= 3) { location.reload(); return; }
    setStatus("Reconnecting…");
    setTimeout(connect, Math.min(1000 * 2 ** failures, 8000));
  };
}

function send(msg) {
  if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg));
}

// ---------- pointer (the PC's mouse cursor) ----------
// The phone moves its own copy of the pointer at full frame rate. The PC's reports carry
// "q", the last phone move it has applied; a report older than our latest move is stale
// (our newer moves are still on the way), so it's ignored instead of yanking the pointer back.
const cur = { x: 0.5, y: 0.5, w: 1920, h: 1080, known: false };
let seq = 0;
let mouseOver = false;          // a laptop's own pointer is on the picture: no drawn copy needed

function onText(m) {
  if (m.t === "note") { setStatus(m.s, 1800); return; }
  if (m.t === "clip") { onClip(m); return; }
  if (m.t === "screens") { onScreens(m); return; }
  if (m.t === "sound") { onSound(m); return; }
  if (m.t !== "cursor") return;
  cur.w = m.w || cur.w; cur.h = m.h || cur.h;
  if (m.q !== undefined && m.q < seq) return;
  if (g && g.kind === "one" && g.moved) return;      // finger is steering right now
  cur.x = m.x; cur.y = m.y; cur.known = true;
  drawCursor();
}

function drawCursor() {
  if (!cur.known || !canvas.width || mouseOver) { cursorEl.hidden = true; return; }
  const r = canvas.getBoundingClientRect(), s = stage.getBoundingClientRect();
  cursorEl.hidden = false;
  cursorEl.style.transform =
    `translate(${r.left - s.left + cur.x * r.width}px, ${r.top - s.top + cur.y * r.height}px)`;
}

// ---------- view (zoom / pan) ----------
const view = { zoom: 1, tx: 0, ty: 0 };

function baseScale() {
  if (!canvas.width) return 1;
  return Math.min(stage.clientWidth / canvas.width, stage.clientHeight / canvas.height);
}

function apply() {
  const s = baseScale() * view.zoom;
  canvas.style.transform = `translate(${view.tx}px, ${view.ty}px) scale(${s})`;
  drawCursor();
  zoomBtn.textContent = `🔍 ${Math.round(view.zoom * 10) / 10}x`;
  if (typeof rememberZoom === "function" && zoomRestored) rememberZoom();
  reportNeed();
}

// The PC sends the screen as sharp as this device shows it: 1280 pixels across normally,
// more (up to the PC screen's own width) when zoomed in or in a laptop's big window. So it's
// told how many real pixels across the whole screen takes here, when that changes.
var needSent = 0, needTimer = 0;      // (var: apply() may run before this line)
function reportNeed() {
  clearTimeout(needTimer);
  needTimer = setTimeout(() => {
    if (!canvas.width) return;
    const need = Math.round(canvas.getBoundingClientRect().width * devicePixelRatio);
    if (Math.abs(need - needSent) <= needSent * 0.05) return;
    needSent = need;
    send({ t: "view", need });
  }, 300);
}

function clampView() {
  const s = baseScale() * view.zoom;
  const w = canvas.width * s, h = canvas.height * s;
  const W = stage.clientWidth, H = stage.clientHeight;
  view.tx = w <= W ? (W - w) / 2 : Math.min(0, Math.max(W - w, view.tx));
  view.ty = h <= H ? (H - h) / 2 : Math.min(0, Math.max(H - h, view.ty));
}

function fitNow() { view.zoom = 1; view.tx = 0; view.ty = 0; clampView(); apply(); }
function fit() { animateZoom(1, 0.5, 0.5, stage.clientWidth / 2, stage.clientHeight / 2); }

// Place PC point (nx, ny) at stage point (sx, sy) at zoom z.
function zoomTo(z, nx, ny, sx, sy) {
  const s = baseScale() * z;
  view.zoom = z;
  view.tx = sx - nx * canvas.width * s;
  view.ty = sy - ny * canvas.height * s;
  clampView(); apply();
}

// Smooth zoom (like macOS smart zoom), ~220 ms ease-out.
let zoomAnim = 0;
function animateZoom(z1, nx, ny, sx, sy) {
  cancelAnimationFrame(zoomAnim);
  const z0 = view.zoom, s0 = baseScale() * z0, t0 = performance.now();
  // where (nx, ny) currently sits on screen
  const fx0 = view.tx + nx * canvas.width * s0, fy0 = view.ty + ny * canvas.height * s0;
  const step = (now) => {
    const k = Math.min(1, (now - t0) / 220), e = 1 - Math.pow(1 - k, 3);
    zoomTo(z0 + (z1 - z0) * e, nx, ny, fx0 + (sx - fx0) * e, fy0 + (sy - fy0) * e);
    if (k < 1) zoomAnim = requestAnimationFrame(step);
  };
  zoomAnim = requestAnimationFrame(step);
}

// When zoomed in, the view glides to keep the pointer in the middle part of the screen
// (macOS zoom "when the pointer nears an edge"), instead of jumping.
let followRaf = 0;
function followCursor() {
  if (view.zoom > 1.01 && cur.known && !followRaf) followRaf = requestAnimationFrame(followStep);
}
function followStep() {
  followRaf = 0;
  if (view.zoom <= 1.01) return;
  const s = baseScale() * view.zoom;
  const px = view.tx + cur.x * canvas.width * s, py = view.ty + cur.y * canvas.height * s;
  const W = stage.clientWidth, H = stage.clientHeight, mx = W * 0.28, my = H * 0.28;
  const dx = px < mx ? mx - px : px > W - mx ? (W - mx) - px : 0;
  const dy = py < my ? my - py : py > H - my ? (H - my) - py : 0;
  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return;
  // ease in proportion to how far out it is; faster when the pointer is about to leave
  const kx = Math.min(0.6, 0.16 + Math.abs(dx) / W), ky = Math.min(0.6, 0.16 + Math.abs(dy) / H);
  const tx0 = view.tx, ty0 = view.ty;
  view.tx += dx * kx; view.ty += dy * ky;
  clampView(); apply();
  if (Math.abs(view.tx - tx0) > 0.2 || Math.abs(view.ty - ty0) > 0.2) {
    followRaf = requestAnimationFrame(followStep);
  }
}

// ---------- keep Pocket Desk on the visible part of the phone screen ----------
// Phone browsers can still zoom or shift the whole page (a double tap, a pinch the page
// didn't catch, the keyboard opening), and some keep that zoom across reloads. So: pin the
// page to whatever is visible (with the keyboard open the toolbar sits right above it), and
// cancel out any browser zoom (pageK) so buttons look and the trackpad feels the same.
const vv = window.visualViewport;
let pageK = 1;                    // how far the browser has zoomed the page; 1 = not at all

// A browser's page-zoom setting (Brave's "Page Zoom", Safari's aA menu) can't be read
// directly, and unlike a pinch it doesn't show in visualViewport.scale. But on a phone held
// upright the page should be exactly as wide as the screen, so screen width / page width
// says how far it's zoomed. Measured upright, remembered for landscape.
let zoomSetting = parseFloat(localStorage.getItem("pdPageZoom")) || 1;
function pageZoomSetting() {
  const sw = Math.min(screen.width, screen.height);
  if (!(navigator.maxTouchPoints > 0) || sw >= 500) return 1;       // phones only
  if (window.innerHeight > window.innerWidth) {
    const z = sw / document.documentElement.clientWidth;
    zoomSetting = z > 0.5 && z < 3 && Math.abs(z - 1) > 0.04 ? Math.round(z * 100) / 100 : 1;
    localStorage.setItem("pdPageZoom", String(zoomSetting));
  }
  return zoomSetting;
}

function pinToVisible() {
  const b = document.body.style;
  if (vv) {
    b.left = `${vv.offsetLeft}px`; b.top = `${vv.offsetTop}px`;
    b.width = `${vv.width}px`; b.height = `${vv.height}px`;
  } else {
    b.height = `${window.innerHeight}px`;
  }
  let k = pageZoomSetting() * (vv ? vv.scale : 1);
  if (Math.abs(k - 1) <= 0.02) k = 1;
  if (k !== pageK) {
    pageK = k;
    document.body.style.setProperty("--k", String(k));
  }
  if (canvas.width) { clampView(); apply(); }
  placeFloating();
}
window.addEventListener("resize", pinToVisible);
if (vv) { vv.addEventListener("resize", pinToVisible); vv.addEventListener("scroll", pinToVisible); }
// Safari / WebKit pinch-to-zoom of the page itself.
for (const type of ["gesturestart", "gesturechange"]) {
  document.addEventListener(type, (e) => e.preventDefault(), { passive: false });
}

// Phone screen point -> 0..1 position on the PC screen.
function toNorm(px, py) {
  const r = canvas.getBoundingClientRect();
  return {
    x: Math.min(1, Math.max(0, (px - r.left) / r.width)),
    y: Math.min(1, Math.max(0, (py - r.top) / r.height)),
  };
}

// ---------- sending (batched once per animation frame) ----------
let pendAbs = null, pendRel = null, pendWheel = null, flushQueued = false;
function queueFlush() {
  if (!flushQueued) { flushQueued = true; requestAnimationFrame(flushMoves); }
}
function flushMoves() {
  flushQueued = false;
  if (pendAbs) { pendAbs.q = ++seq; send(pendAbs); }
  if (pendRel && (pendRel.dx || pendRel.dy)) { pendRel.q = ++seq; send(pendRel); }
  if (pendWheel) {
    const wy = Math.trunc(pendWheel.y), wx = Math.trunc(pendWheel.x);
    if (wy || wx) {
      send({ t: "wheel", dy: wy, dx: wx, ...pendWheel.at });
      pendWheel.y -= wy; pendWheel.x -= wx;       // keep the fractions for next time
    }
  }
  pendAbs = pendRel = null;
}
function queueAbs(p) {
  pendAbs = { t: "move", ...toNorm(p.x, p.y) };
  cur.x = pendAbs.x; cur.y = pendAbs.y; cur.known = true;
  drawCursor(); queueFlush();
}
function queueRel(dx, dy) {
  pendRel = pendRel || { t: "moveby", dx: 0, dy: 0 };
  pendRel.dx += dx; pendRel.dy += dy;
  cur.x = Math.min(1, Math.max(0, cur.x + dx / cur.w));
  cur.y = Math.min(1, Math.max(0, cur.y + dy / cur.h));
  cur.known = true;
  drawCursor(); followCursor(); queueFlush();
}

// Two-finger scroll, macOS style: the content follows your fingers, then glides.
// Windows counts 120 wheel units per notch; apps that scroll smoothly use the small steps.
const SCROLL_GAIN = 2.4;          // wheel units per phone pixel
function queueWheel(dxPx, dyPx, at) {
  // fingers up -> content up (natural scrolling)
  addWheel(-dxPx * SCROLL_GAIN * pageK, dyPx * SCROLL_GAIN * pageK, at);
}
// Windows wheel units: up / right are positive.
function addWheel(ux, uy, at) {
  if (!pendWheel || pendWheel.atKey !== JSON.stringify(at)) {
    pendWheel = { x: 0, y: 0, at, atKey: JSON.stringify(at) };
  }
  pendWheel.x += ux; pendWheel.y += uy;
  queueFlush();
}

let glide = null;                 // scrolling momentum after the fingers lift
function startGlide(vx, vy, at) {
  if (Math.hypot(vx, vy) < 0.12) return;           // px per ms: too slow to glide
  glide = { vx, vy, t: performance.now(), at };
  requestAnimationFrame(glideStep);
}
function glideStep(now) {
  if (!glide) return;
  const dt = Math.min(48, Math.max(0, now - glide.t)); glide.t = now;
  const f = Math.pow(0.95, dt / 16.7);              // friction
  glide.vx *= f; glide.vy *= f;
  queueWheel(glide.vx * dt, glide.vy * dt, glide.at);
  if (Math.hypot(glide.vx, glide.vy) < 0.02) { glide = null; return; }
  requestAnimationFrame(glideStep);
}

// ---------- gestures ----------
const pts = new Map();          // pointerId -> {x, y}
let g = null;                   // current gesture state
const TAP_MOVE = 8, LONG_MS = 400, TAP_MS = 280, DOUBLE_MS = 300;
let lastTwoTap = 0, rightClickTimer = 0;

function dist(a, b) { return Math.hypot(a.x - b.x, a.y - b.y); }
function mid(a, b) { return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }; }
function buzz() { if (navigator.vibrate) navigator.vibrate(15); }

// Finger speed -> pointer speed, a smooth curve like macOS: slow and careful moves are
// fine-grained, quick flicks cross the screen. Speed is smoothed so touch-sample jitter
// doesn't make the pointer stutter.
let vEma = 0;
function pointerGain(d, dt) {
  const v = d / Math.max(dt, 4);                       // px per ms
  vEma = vEma * 0.6 + v * 0.4;
  const gain = 0.45 + 2.6 * (1 - Math.exp(-vEma / 0.9));
  return speed * gain / Math.sqrt(view.zoom);           // finer when zoomed in
}

stage.addEventListener("pointerdown", (e) => {
  if (e.pointerType === "mouse") { onMouse(e); return; }
  try { stage.setPointerCapture(e.pointerId); } catch { /* pointer already gone */ }
  pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
  const now = performance.now();
  glide = null;                                         // touching stops scroll momentum

  if (pts.size === 1) {
    const start = { x: e.clientX, y: e.clientY };
    vEma = 0;
    g = { kind: "one", start, last: start, lastT: e.timeStamp, t0: now,
          moved: false, dragging: false, held: false };
    g.timer = setTimeout(() => {
      if (!g || g.kind !== "one" || g.moved) return;
      g.held = true; buzz();
      if (mode === "touch") {           // touch mode: long press = right click now
        g.done = true;
        send({ t: "click", b: "right", ...toNorm(start.x, start.y) });
      }
    }, LONG_MS);
  } else if (pts.size === 2) {
    if (g && g.timer) clearTimeout(g.timer);
    if (g && g.dragging) { flushMoves(); send({ t: "up", b: "left" }); }
    const [a, b] = [...pts.values()];
    g = { kind: "two", mode: null, t0: now, d0: dist(a, b), m0: mid(a, b), lastMid: mid(a, b),
          lastT: now, svx: 0, svy: 0, vAcc: { x: 0, y: 0 }, vT: now,
          zoom0: view.zoom, tx0: view.tx, ty0: view.ty };
  }
});

stage.addEventListener("pointermove", (e) => {
  if (e.pointerType === "mouse") { onMouse(e); return; }
  if (!pts.has(e.pointerId) || !g) return;
  pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
  const p = pts.get(e.pointerId), now = performance.now();

  if (g.kind === "one" && pts.size === 1) {
    if (g.done) return;
    if (!g.moved && dist(p, g.start) > TAP_MOVE) {
      g.moved = true;
      clearTimeout(g.timer);
      if (mode === "touch") {
        g.dragging = true;
        send({ t: "down", b: "left", ...toNorm(g.start.x, g.start.y) });
      } else if (g.held) {               // trackpad: hold, then slide = drag
        g.dragging = true;
        send({ t: "down", b: "left" });
      }
    }
    if (!g.moved) return;
    if (mode === "touch") { queueAbs(p); g.last = p; return; }
    // Use every touch sample the browser collected, not just the latest, for smoothness.
    const samples = (e.getCoalescedEvents && e.getCoalescedEvents().length)
      ? e.getCoalescedEvents() : [e];
    for (const s of samples) {
      const dx = (s.clientX - g.last.x) * pageK, dy = (s.clientY - g.last.y) * pageK;
      if (!dx && !dy) continue;
      const k = pointerGain(Math.hypot(dx, dy), s.timeStamp - g.lastT);
      queueRel(dx * k, dy * k);
      g.last = { x: s.clientX, y: s.clientY }; g.lastT = s.timeStamp;
    }
  } else if (g.kind === "two" && pts.size === 2) {
    const [a, b] = [...pts.values()];
    const d = dist(a, b), m = mid(a, b);
    if (!g.mode) {
      // Pinch or scroll? Compare how much the fingers spread apart with how far they moved
      // together. A two-finger drag always wobbles the spacing a little, so a fixed
      // "spacing changed by x%" test mistook drags for zooms.
      const spread = Math.abs(d - g.d0), pan = dist(m, g.m0);
      if (spread < 14 && pan < 10) return;          // not decided yet
      if (spread > pan) g.mode = "zoom";
      else { g.mode = "scroll"; g.lastMid = m; g.lastT = g.vT = now; }
    }
    if (g.mode === "zoom") {
      const base = baseScale(), sr = stage.getBoundingClientRect();
      const newZoom = Math.min(6, Math.max(1, g.zoom0 * d / g.d0));
      // keep the content under the starting midpoint under the fingers
      const sx = (g.m0.x - sr.left - g.tx0) / (base * g.zoom0);
      const sy = (g.m0.y - sr.top - g.ty0) / (base * g.zoom0);
      view.zoom = newZoom;
      view.tx = m.x - sr.left - sx * base * newZoom;
      view.ty = m.y - sr.top - sy * base * newZoom;
      clampView(); apply();
    } else if (g.mode === "scroll") {
      const dx = m.x - g.lastMid.x, dy = m.y - g.lastMid.y;
      queueWheel(dx, dy, mode === "touch" ? toNorm(g.m0.x, g.m0.y) : {});
      // Speed for the glide, measured over >= 12 ms: both fingers report separately in
      // the same instant, and timing each half alone would wildly overstate the speed.
      g.vAcc.x += dx; g.vAcc.y += dy;
      if (now - g.vT >= 12) {
        const dt = now - g.vT;
        g.svx = g.svx * 0.4 + (g.vAcc.x / dt) * 0.6;
        g.svy = g.svy * 0.4 + (g.vAcc.y / dt) * 0.6;
        g.vAcc.x = g.vAcc.y = 0; g.vT = now;
      }
      g.lastMid = m; g.lastT = now;
    }
  }
});

function endPointer(e) {
  if (e.pointerType === "mouse") { onMouse(e); return; }
  if (!pts.has(e.pointerId)) return;
  const p = pts.get(e.pointerId);
  pts.delete(e.pointerId);
  if (!g) return;
  const now = performance.now();
  const quick = now - g.t0 < TAP_MS;
  const cancelled = e.type !== "pointerup";

  if (g.kind === "one") {
    clearTimeout(g.timer);
    if (g.dragging) {
      flushMoves();
      send(mode === "touch" ? { t: "up", b: "left", ...toNorm(p.x, p.y) } : { t: "up", b: "left" });
    } else if (!g.done && !g.moved && !cancelled) {
      if (mode === "touch") send({ t: "click", b: "left", ...toNorm(g.start.x, g.start.y) });
      else if (g.held) send({ t: "click", b: "right" });     // trackpad: hold + release
      else if (quick) send({ t: "click", b: "left" });
    }
    g = null;
    return;
  }

  // two-finger gesture: the first finger to lift decides what it was
  if (!g.ended) {
    g.ended = true;
    if (g.mode === "scroll" && !cancelled && now - g.lastT < 80) {
      startGlide(g.svx, g.svy, mode === "touch" ? toNorm(g.m0.x, g.m0.y) : {});
    } else if (!g.mode && quick && !cancelled) {
      // Two-finger tap = right click; two-finger double-tap = smart zoom (like a Mac).
      const at = mode === "touch" ? toNorm(g.m0.x, g.m0.y) : null;
      if (now - lastTwoTap < DOUBLE_MS) {
        clearTimeout(rightClickTimer);
        lastTwoTap = 0;
        smartZoom(at);
      } else {
        lastTwoTap = now;
        rightClickTimer = setTimeout(
          () => send(at ? { t: "click", b: "right", ...at } : { t: "click", b: "right" }),
          DOUBLE_MS);
      }
    }
  }
  if (pts.size === 0) g = null;
}
stage.addEventListener("pointerup", endPointer);
stage.addEventListener("pointercancel", endPointer);
stage.addEventListener("contextmenu", (e) => e.preventDefault());

// ---------- scroll strip (right edge): one-finger swipe scrolls, like a phone ----------
const strip = document.getElementById("scrollstrip");
let sg = null;
strip.addEventListener("pointerdown", (e) => {
  e.stopPropagation();                         // not a trackpad / touch gesture
  try { strip.setPointerCapture(e.pointerId); } catch { /* ignore */ }
  glide = null;
  sg = { id: e.pointerId, y: e.clientY, t: performance.now(), vy: 0, acc: 0, vT: performance.now() };
  strip.classList.add("active");
});
strip.addEventListener("pointermove", (e) => {
  if (!sg || e.pointerId !== sg.id) return;
  e.stopPropagation();
  const now = performance.now(), dy = e.clientY - sg.y;
  queueWheel(0, dy, {});                       // swipe up -> page goes down (as on a phone)
  sg.acc += dy;
  if (now - sg.vT >= 12) { sg.vy = sg.vy * 0.4 + (sg.acc / (now - sg.vT)) * 0.6; sg.acc = 0; sg.vT = now; }
  sg.y = e.clientY; sg.t = now;
});
function endStrip(e) {
  if (!sg || e.pointerId !== sg.id) return;
  e.stopPropagation();
  if (e.type === "pointerup" && performance.now() - sg.t < 80) startGlide(0, sg.vy, {});
  sg = null;
  strip.classList.remove("active");
}
strip.addEventListener("pointerup", endStrip);
strip.addEventListener("pointercancel", endStrip);

// ---------- mouse and touchpad (laptop / desktop browsers) ----------
// A mouse points straight at the picture in either mode: moving it moves the PC's pointer,
// and its buttons are the PC's buttons (left, right, middle; back / forward act as the
// browser keys). Shift, Ctrl and Alt held during a click go with it (Shift+click selects a
// range). The wheel and two-finger touchpad scrolling scroll the PC; pinching the touchpad
// (browsers report it as Ctrl + wheel) or Ctrl + wheel zooms the picture.
const MOUSE_BUTTONS = [[1, "left"], [2, "right"], [4, "middle"]];
const MOUSE_HELP = "Mouse & keyboard: point, click, scroll and type straight on the PC · pinch or Ctrl + scroll zooms the picture";
let mouseHeld = 0;              // buttons held down on the PC, as a PointerEvent.buttons mask

function mouseMods(e) {
  const mods = [];
  if (e.ctrlKey || (isMac && e.metaKey)) mods.push("ctrl");
  if (e.shiftKey) mods.push("shift");
  if (e.altKey) mods.push("alt");
  return mods;
}
// Press or release whatever changed: a second button can go down while one is held, and the
// browser reports that as a move, not a new press.
function mouseButtons(e) {
  const now = e.buttons & 7;
  if (now === mouseHeld) return;
  flushMoves();
  const at = toNorm(e.clientX, e.clientY), mods = mouseMods(e);
  for (const [bit, b] of MOUSE_BUTTONS) {
    if ((now & bit) && !(mouseHeld & bit)) send({ t: "down", b, ...at, mods });
    else if (!(now & bit) && (mouseHeld & bit)) send({ t: "up", b, ...at });
  }
  mouseHeld = now;
}
// The browser lost track of the mouse (switched away mid-drag): never leave a button down.
function releaseMouse() {
  for (const [bit, b] of MOUSE_BUTTONS) if (mouseHeld & bit) send({ t: "up", b });
  mouseHeld = 0;
}
window.addEventListener("blur", releaseMouse);

function onMouse(e) {
  if (!document.body.classList.contains("mouse")) {
    document.body.classList.add("mouse");          // hides the phone's scroll strip
    if (!localStorage.getItem("pdSeenMouseHelp")) {
      localStorage.setItem("pdSeenMouseHelp", "1");
      setStatus(MOUSE_HELP, 6000);
    }
  }
  if (e.type === "pointerdown") {
    if (e.button === 3 || e.button === 4) {        // the mouse's back / forward buttons
      e.preventDefault();
      send({ t: "key", keys: [e.button === 3 ? "browserback" : "browserforward"] });
      return;
    }
    try { stage.setPointerCapture(e.pointerId); } catch { /* pointer already gone */ }
    glide = null;
  }
  if (e.type === "pointermove" || e.type === "pointerdown") {
    mouseOver = true;
    queueAbs({ x: e.clientX, y: e.clientY });
  }
  if (e.type !== "pointermove" || e.button !== -1) mouseButtons(e);
}
stage.addEventListener("pointerleave", (e) => {
  if (e.pointerType !== "mouse") return;
  mouseOver = false; drawCursor();
});
// Without this, the back / forward buttons would take the browser off this page.
for (const type of ["mouseup", "pointerup", "auxclick"]) {
  stage.addEventListener(type, (e) => { if (e.button === 3 || e.button === 4) e.preventDefault(); });
}

stage.addEventListener("wheel", (e) => {
  e.preventDefault();
  glide = null;
  const unit = e.deltaMode === 1 ? 100 / 3 : e.deltaMode === 2 ? 800 : 1;   // lines, pages -> px
  let dx = e.deltaX * unit, dy = e.deltaY * unit;
  if (e.ctrlKey) {
    const sr = stage.getBoundingClientRect(), at = toNorm(e.clientX, e.clientY);
    const step = Math.max(-50, Math.min(50, dy));  // a wheel notch is ~100: zoom ~1.6x per notch
    const z = Math.min(6, Math.max(1, view.zoom * Math.exp(-step * 0.01)));
    zoomTo(z, at.x, at.y, e.clientX - sr.left, e.clientY - sr.top);
    return;
  }
  if (e.shiftKey && !dx) { dx = dy; dy = 0; }       // Shift + wheel scrolls sideways
  // A wheel notch is ~100 px in a browser and 120 units in Windows, where down is negative.
  addWheel(dx * 1.2, -dy * 1.2, {});
}, { passive: false });

function smartZoom(at) {
  const target = at || { x: cur.x, y: cur.y };
  if (view.zoom > 1.05) fit();
  else animateZoom(2.2, target.x, target.y, stage.clientWidth / 2, stage.clientHeight / 2);
}

// ---------- toolbar ----------
const MODE_HELP = {
  trackpad: "Trackpad: slide to move · tap = click · 2-finger drag or right-edge strip = scroll · 2-finger tap = right click · hold + slide = drag",
  touch: "Touch: tap to click · long press = right click · drag = drag · right-edge strip = scroll",
};
function setMode(m, announce) {
  mode = m;
  localStorage.setItem("pdMode", m);
  modeBtn.textContent = m === "trackpad" ? "🖱 Trackpad" : "👆 Touch";
  if (announce) setStatus(MODE_HELP[m], 4500);
}

document.getElementById("bar").addEventListener("click", (e) => {
  if (suppressClick) {                  // the click that ends a long press
    suppressClick = false; e.preventDefault(); return;
  }
  const btn = e.target.closest("button");
  if (!btn) return;
  if (btn.dataset.keys) send({ t: "key", keys: btn.dataset.keys.split(",") });
  else if (btn.dataset.act === "mode") setMode(mode === "trackpad" ? "touch" : "trackpad", true);
  else if (btn.dataset.act === "zoom") {
    const next = view.zoom < 1.9 ? 2 : view.zoom < 2.9 ? 3 : 1;
    if (next === 1) fit();
    else animateZoom(next, cur.x, cur.y, stage.clientWidth / 2, stage.clientHeight / 2);
  }
  else if (btn.dataset.act === "speed") toggleSpeedPanel();
  else if (btn.dataset.act === "nextwin") send({ t: "window", dir: 1 });
  else if (btn.dataset.act === "screen") send({ t: "screen", dir: 1 });
  else if (btn.dataset.act === "kbd") toggleKeyboard();
  else if (btn.dataset.act === "clip") toggleClipCard();
  else if (btn.dataset.act === "files") pickFiles();
  else if (btn.dataset.act === "sound") toggleSound();
});

// ---------- the PC's screens ----------
// 🖥 is on the toolbar only when the PC has more than one screen: it shows the next one
// ("🖥 2/2"). Next app also switches screens when the app it brings up is on the other one.
const screenBtn = document.querySelector('[data-act="screen"]');
function onScreens(m) {
  screenBtn.classList.toggle("absent", m.n < 2);
  screenBtn.textContent = `🖥 ${m.i + 1}/${m.n}`;
  screenBtn.title = m.label ? `${m.label}. Tap for the next screen` : "Show the PC's next screen";
}

// ---------- sound ----------
// 🔇 Sound plays the PC's sound here (off until tapped: browsers only start sound from a tap
// or key press, and it uses about 0.8 Mbit/s). While something plays, the PC sends 24 kHz
// stereo pieces of ~40 ms; each is queued a little ahead of time, so one arriving late
// doesn't cut out. A late one mid-sound makes the queue a bit longer from then on.
const soundBtn = document.querySelector('[data-act="sound"]');
const sound = { on: false, ctx: null, next: 0, lead: 0.15, rate: 24000, last: 0 };
function showSoundButton() {
  soundBtn.textContent = sound.on ? "🔊 Sound" : "🔇 Sound";
  soundBtn.classList.toggle("on", sound.on);
  soundBtn.title = sound.on ? "Playing the PC's sound here: tap to stop" : "Play the PC's sound here";
}
// Must run inside a tap or key press.
function startSoundHere() {
  const AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) return false;
  if (!sound.ctx) {
    try { sound.ctx = new AC({ sampleRate: 24000, latencyHint: "interactive" }); }
    catch { sound.ctx = new AC(); }       // (a browser that won't run at 24 kHz resamples)
  }
  // iPhone: play like a media app, not like a game (which the silent switch mutes).
  try { if (navigator.audioSession) navigator.audioSession.type = "playback"; } catch { /* older iOS */ }
  sound.ctx.resume().catch(() => {});
  const blip = sound.ctx.createBufferSource();           // a silent start unlocks iOS playback
  blip.buffer = sound.ctx.createBuffer(1, 1, sound.ctx.sampleRate);
  blip.connect(sound.ctx.destination); blip.start();
  return true;
}
function toggleSound(on = !sound.on, quiet = false) {
  if (on && !startSoundHere()) { setStatus("This browser can't play sound", 2500); return; }
  sound.on = on; sound.next = 0;
  localStorage.setItem("pdSound", on ? "1" : "");
  if (!on && sound.ctx) sound.ctx.suspend().catch(() => {});
  send({ t: "sound", on });
  showSoundButton();
  if (!quiet) setStatus(on ? "🔊 Playing the PC's sound here" : "🔇 Sound off", 1600);
}
function onSound(m) {
  if (m.rate) sound.rate = m.rate;
  if (m.error && sound.on) setStatus(`🔇 ${m.error}`, 4000);
}
function playSound(buf) {
  const ctx = sound.ctx;
  if (!sound.on || !ctx || ctx.state !== "running") return;
  const pcm = new Int16Array(buf, 2), frames = pcm.length >> 1;
  if (!frames) return;
  const piece = ctx.createBuffer(2, frames, sound.rate);
  const L = piece.getChannelData(0), R = piece.getChannelData(1);
  for (let i = 0, j = 0; i < frames; i++, j += 2) { L[i] = pcm[j] / 32768; R[i] = pcm[j + 1] / 32768; }
  const now = ctx.currentTime, wall = performance.now();
  if (sound.next < now) {
    // Ran dry. After a pause in the sound that's normal (and a chance to shorten the queue
    // again); mid-sound it means the network was late, so queue a little more.
    if (wall - sound.last < 250) sound.lead = Math.min(0.5, sound.lead + 0.05);
    else sound.lead = Math.max(0.15, sound.lead - 0.05);
    sound.next = now + sound.lead;
  } else if (sound.next > now + sound.lead + 0.4) {
    return;                                  // a burst after a stall: skip one to catch up
  }
  sound.last = wall;
  const src = ctx.createBufferSource();
  src.buffer = piece; src.connect(ctx.destination); src.start(sound.next);
  sound.next += piece.duration;
}
// Sound was on before this page was (re)loaded: back on at the first tap or key press.
if (localStorage.getItem("pdSound")) {
  const resume = (e) => {
    for (const t of ["pointerup", "keydown"]) document.removeEventListener(t, resume, true);
    // (A tap on 🔇 Sound itself turns it on by its own click.)
    if (!sound.on && !(e.target.closest && e.target.closest('[data-act="sound"]'))) toggleSound(true, true);
  };
  for (const t of ["pointerup", "keydown"]) document.addEventListener(t, resume, true);
}
// Coming back to the page (the phone was locked, say): the browser may have paused sound.
document.addEventListener("pointerup", () => {
  if (sound.on && sound.ctx && sound.ctx.state !== "running") sound.ctx.resume().catch(() => {});
}, true);
showSoundButton();

// ---------- toolbar order card ----------
// Long-press any toolbar button: a card lists the buttons in toolbar order (top of the list =
// left end), with Hide/Show, ⤒ to send one to the front and ↑ ↓ to move it one step. Every
// change is saved on this phone right away and survives refreshes.
const bar = document.getElementById("bar");
const orderCard = document.getElementById("order-card");
const orderList = document.getElementById("order-list");
const ORDER_KEY = "pdBarOrder", HIDDEN_KEY = "pdBarHidden";
let suppressClick = false, pressTimer = 0, pressStart = null;

const items = () => [...bar.children].filter((el) => el.dataset.id);
for (const el of bar.children) {
  el.dataset.id = el.dataset.act || el.dataset.keys || (el.matches("a") ? "logout" : el.textContent.trim());
}
const DEFAULT_ORDER = items().map((el) => el.dataset.id);

function applyOrder(order) {
  const byId = new Map(items().map((el) => [el.dataset.id, el]));
  for (const id of order) if (byId.has(id)) { bar.appendChild(byId.get(id)); byId.delete(id); }
  for (const el of byId.values()) bar.appendChild(el);     // buttons added in later versions
}
function saveOrder() { localStorage.setItem(ORDER_KEY, JSON.stringify(items().map((el) => el.dataset.id))); }
// A button added in a later version goes in after the button it follows by default, so it
// shows up where it belongs instead of at the far end of a saved order.
function withNewButtons(saved) {
  const order = saved.filter((id) => DEFAULT_ORDER.includes(id));
  DEFAULT_ORDER.forEach((id, i) => {
    if (!order.includes(id)) order.splice(i ? order.indexOf(DEFAULT_ORDER[i - 1]) + 1 : 0, 0, id);
  });
  return order;
}
try { applyOrder(withNewButtons(JSON.parse(localStorage.getItem(ORDER_KEY) || "[]"))); } catch { /* ignore */ }

// Hidden buttons leave the toolbar but stay in the card. At least one always stays visible,
// since long-pressing a toolbar button is the way back to the card.
let hiddenIds = new Set();
try { hiddenIds = new Set(JSON.parse(localStorage.getItem(HIDDEN_KEY) || "[]")); } catch { /* ignore */ }
const visibleCount = () => items().filter((el) => !hiddenIds.has(el.dataset.id) && !el.classList.contains("absent")).length;
function applyHidden() {
  if (!visibleCount()) hiddenIds.clear();
  for (const el of items()) el.hidden = hiddenIds.has(el.dataset.id);
}
function saveHidden() { localStorage.setItem(HIDDEN_KEY, JSON.stringify([...hiddenIds])); }
applyHidden();

// Names in the card for buttons whose label is only a symbol or changes.
const NAMES = { mode: "🖱 Trackpad / Touch", speed: "🎚 Speed", zoom: "🔍 Zoom", kbd: "⌨ Keyboard", clip: "📋 Clipboard", files: "📁 Send files",
  screen: "🖥 Next screen (if the PC has two or more)", sound: "🔊 Sound",
  backspace: "⌫ Backspace", left: "← Left arrow", up: "↑ Up arrow", down: "↓ Down arrow",
  right: "→ Right arrow", "alt,f4": "Close window", logout: "Log out" };
const itemName = (el) => NAMES[el.dataset.id] || el.textContent.trim();

function orderButton(text, move, label, disabled) {
  const b = document.createElement("button");
  b.type = "button"; b.textContent = text; b.dataset.move = move;
  b.setAttribute("aria-label", label); b.disabled = disabled;
  return b;
}
function renderOrder(focusId) {
  const list = items(), lastVisible = visibleCount() === 1;
  orderList.replaceChildren(...list.map((el, i) => {
    const row = document.createElement("li");
    row.dataset.id = el.dataset.id;
    const off = hiddenIds.has(el.dataset.id);
    row.classList.toggle("off", off);
    const name = document.createElement("span");
    name.textContent = itemName(el);
    const vis = document.createElement("button");
    vis.type = "button"; vis.dataset.vis = "1";
    vis.className = off ? "vis show" : "vis";
    vis.textContent = off ? "Show" : "Hide";
    vis.disabled = !off && lastVisible;              // keep one button to long-press
    row.append(name, vis,
      orderButton("⤒", "top", "Move to the front", i === 0),
      orderButton("↑", "up", "Move one step left", i === 0),
      orderButton("↓", "down", "Move one step right", i === list.length - 1));
    return row;
  }));
  if (!focusId) return;
  const row = orderList.querySelector(`li[data-id="${CSS.escape(focusId)}"]`);
  if (!row) return;
  row.classList.add("flash");
  const rr = row.getBoundingClientRect(), lr = orderList.getBoundingClientRect();
  if (rr.top < lr.top) orderList.scrollTop -= lr.top - rr.top;
  else if (rr.bottom > lr.bottom) orderList.scrollTop += rr.bottom - lr.bottom;
}
// Keep the moved button in view on the toolbar too.
function showInBar(id) {
  const el = items().find((x) => x.dataset.id === id);
  if (!el) return;
  const left = el.offsetLeft, right = left + el.offsetWidth, pad = 8 / pageK;
  if (left < bar.scrollLeft) bar.scrollLeft = left - pad;
  else if (right > bar.scrollLeft + bar.clientWidth) bar.scrollLeft = right - bar.clientWidth + pad;
}

function toggleOrderCard(open = orderCard.hidden, focusId) {
  if (open) {
    if (!speedPanel.hidden) toggleSpeedPanel(false);
    toggleClipCard(false);
    orderCard.style.bottom = `${bar.offsetHeight + 10 / pageK}px`;
    orderCard.style.maxHeight = `${stage.clientHeight - 20 / pageK}px`;
    orderCard.hidden = false;
    renderOrder(focusId);
    if (navigator.vibrate) navigator.vibrate(20);
  } else {
    orderCard.hidden = true;
  }
}
orderList.addEventListener("click", (e) => {
  const v = e.target.closest("button[data-vis]");
  if (v && !v.disabled) {
    const id = v.closest("li").dataset.id;
    if (hiddenIds.has(id)) hiddenIds.delete(id); else hiddenIds.add(id);
    applyHidden(); saveHidden(); renderOrder(id);
    if (!hiddenIds.has(id)) showInBar(id);
    return;
  }
  const b = e.target.closest("button[data-move]");
  if (!b || b.disabled) return;
  const id = b.closest("li").dataset.id;
  const order = items().map((el) => el.dataset.id), i = order.indexOf(id);
  order.splice(i, 1);
  order.splice(b.dataset.move === "top" ? 0 : b.dataset.move === "up" ? i - 1 : i + 1, 0, id);
  applyOrder(order); saveOrder(); renderOrder(id); showInBar(id);
});
orderCard.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-order]");
  if (!b) return;
  if (b.dataset.order === "reset") {
    applyOrder(DEFAULT_ORDER); saveOrder();
    hiddenIds.clear(); applyHidden(); saveHidden();
    renderOrder(); bar.scrollLeft = 0;
  }
  else toggleOrderCard(false);
});
// Tapping the screen picture while the card is open just closes it (no click on the PC).
stage.addEventListener("pointerdown", (e) => {
  if (orderCard.hidden) return;
  e.stopImmediatePropagation(); e.preventDefault();
  toggleOrderCard(false);
}, true);

// Long press on a toolbar button -> the card, with that button highlighted.
bar.addEventListener("pointerdown", (e) => {
  const item = e.target.closest("[data-id]");
  if (!item) return;
  suppressClick = false;
  pressStart = { x: e.clientX, y: e.clientY };
  clearTimeout(pressTimer);
  pressTimer = setTimeout(() => { suppressClick = true; toggleOrderCard(true, item.dataset.id); }, 500);
});
bar.addEventListener("pointermove", (e) => {
  if (pressStart && Math.hypot(e.clientX - pressStart.x, e.clientY - pressStart.y) > 10) {
    clearTimeout(pressTimer); pressStart = null;            // they're scrolling the bar
  }
});
function endPress() { clearTimeout(pressTimer); pressStart = null; }
bar.addEventListener("pointerup", endPress);
bar.addEventListener("pointercancel", endPress);
bar.addEventListener("contextmenu", (e) => e.preventDefault());

// Zoom level is remembered too (with mode and speed), so a refresh looks the same.
const ZOOM_KEY = "pdZoom";
let zoomSaveTimer = 0;
function rememberZoom() {
  clearTimeout(zoomSaveTimer);
  zoomSaveTimer = setTimeout(() => {
    const s = baseScale() * view.zoom;
    const cx = (stage.clientWidth / 2 - view.tx) / (canvas.width * s);
    const cy = (stage.clientHeight / 2 - view.ty) / (canvas.height * s);
    localStorage.setItem(ZOOM_KEY, JSON.stringify({ z: view.zoom, cx, cy }));
  }, 400);
}
let zoomRestored = false;
function restoreZoom() {
  if (zoomRestored || !canvas.width) return;
  zoomRestored = true;
  try {
    const z = JSON.parse(localStorage.getItem(ZOOM_KEY) || "null");
    if (z && z.z > 1.01) zoomTo(z.z, z.cx, z.cy, stage.clientWidth / 2, stage.clientHeight / 2);
  } catch { /* ignore */ }
}

// ---------- trackpad speed ----------
const speedBtn = document.querySelector('[data-act="speed"]');
const speedPanel = document.getElementById("speed-panel");
const speedInput = document.getElementById("speed");
const speedVal = document.getElementById("speed-val");

function setSpeed(v) {
  speed = Math.min(3, Math.max(0.3, Math.round(v * 10) / 10));
  localStorage.setItem("pdSpeed", String(speed));
  speedInput.value = speed;
  speedVal.textContent = `${speed.toFixed(1)}x`;
  speedBtn.textContent = `🎚 Speed ${speed.toFixed(1)}x`;
}
function toggleSpeedPanel(open = speedPanel.hidden) {
  if (open && !orderCard.hidden) toggleOrderCard(false);
  if (open) toggleClipCard(false);
  if (open) speedPanel.style.bottom = `${document.getElementById("bar").offsetHeight + 10 / pageK}px`;
  speedPanel.hidden = !open;
  speedBtn.classList.toggle("on", open);
}
speedInput.addEventListener("input", () => setSpeed(parseFloat(speedInput.value)));
speedPanel.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.speed === "done") toggleSpeedPanel(false);
  else setSpeed(parseFloat(b.dataset.speed));
});
// Touching the screen picture closes the panel.
stage.addEventListener("pointerdown", () => { if (!speedPanel.hidden) toggleSpeedPanel(false); }, true);
setSpeed(speed);

// ---------- phone keyboard -> PC typing ----------
// A single space stays in the box so Backspace always has something to delete.
const SENTINEL = " ";
let composing = false;
function resetKbd() { kbd.value = SENTINEL; kbd.setSelectionRange(1, 1); }

function toggleKeyboard() {
  if (document.activeElement === kbd) { kbd.blur(); return; }
  resetKbd(); kbd.focus();
}
kbd.addEventListener("focus", () => document.querySelector('[data-act="kbd"]').classList.add("on"));
kbd.addEventListener("blur", () => document.querySelector('[data-act="kbd"]').classList.remove("on"));

kbd.addEventListener("beforeinput", (e) => {
  if (e.isComposing || composing) return;
  switch (e.inputType) {
    case "insertText": if (e.data) send({ t: "text", s: e.data }); break;
    case "insertLineBreak": case "insertParagraph": send({ t: "key", keys: ["enter"] }); break;
    case "deleteContentBackward": send({ t: "key", keys: ["backspace"] }); break;
    default: return;
  }
  e.preventDefault();
});
kbd.addEventListener("compositionstart", () => { composing = true; });
kbd.addEventListener("compositionend", (e) => {
  composing = false;
  if (e.data) send({ t: "text", s: e.data });
  setTimeout(resetKbd, 0);
});
kbd.addEventListener("input", () => {
  // Fallback for keyboards that skip beforeinput: send anything typed after the sentinel.
  if (composing) return;
  const extra = kbd.value.startsWith(SENTINEL) ? kbd.value.slice(1) : kbd.value;
  if (extra) send({ t: "text", s: extra });
  if (kbd.value !== SENTINEL) resetKbd();
});
kbd.addEventListener("keydown", (e) => {
  // A real keyboard (Bluetooth on a phone, or a laptop's) also reports shortcuts and keys
  // that aren't text; those go as keys. Text, Enter and Backspace go through the typing above.
  if (e.isComposing || composing) return;
  const k = pcKey(e);
  if (!k || k.text) return;
  if (isPasteKey(k.keys)) { startPaste(k.keys); return; }   // see "clipboard"
  const last = k.keys[k.keys.length - 1];
  const shortcut = k.keys.some((n) => n === "ctrl" || n === "alt" || n === "win");
  if (!shortcut && (last === "enter" || last === "backspace" || last === "space")) return;
  e.preventDefault();
  send({ t: "key", keys: k.keys });
});

// ---------- clipboard: text copied on one side, pasted on the other ----------
// The page is plain http (inside Tailscale), where browsers only let a page touch the
// clipboard while you click, tap or press a key. So:
// - Copied on the PC -> the PC sends the text here. A laptop copies it straight away (the key
//   or click that copied is still fresh); a phone shows "Copied on the PC [Copy to phone]",
//   one tap. Files copied in File Explorer pop up the same way, with a Download button, and
//   so does a copied picture (a screenshot, Copy image), with a small preview.
// - Copied here -> a laptop's Ctrl+V / ⌘V hands this computer's text (or copied files) to the
//   page, which puts it on the PC's clipboard and pastes it. On a phone, paste into the 📋
//   card's box (or send files with 📁, see "files").
// The PC skips anything the copying app marked private (passwords).
const CLIP_MAX = 500000, MAX_MESSAGE = 2000000;
const clip = { pc: null, files: null, picture: null, kind: null, at: 0, sent: null };  // PC clipboard as last heard, when
                                                // it changed, and the last text sent from here
let backAt = performance.now();                 // when this page last came back from another app
window.addEventListener("focus", (e) => { if (e.target === window) backAt = performance.now(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) backAt = performance.now(); });

const clipCard = document.getElementById("clip-card");
const clipPcEl = document.getElementById("clip-pc");
const clipCopyBtn = document.getElementById("clip-copy");
const clipOut = document.getElementById("clip-out");
const clipTip = document.getElementById("clip-tip");
const clipToast = document.getElementById("clip-toast");
const clipBtn = document.querySelector('[data-act="clip"]');
const CLIP_EMPTY = {
  none: "Nothing to share: the PC's clipboard is empty, or holds something other than text, files or a picture.",
  private: "Marked private on the PC (like a copied password), so it isn't shared.",
  big: "Too long to share (over 500,000 characters).",
  busy: "The PC's clipboard is busy right now. Close this and open it again.",
};

const norm = (t) => t.replace(/\r\n?/g, "\n");
// What to call this device in buttons ("Copy to phone").
function hereWord() {
  if (document.body.classList.contains("mouse") || matchMedia("(pointer: fine)").matches) return "computer";
  return Math.min(screen.width, screen.height) < 500 ? "phone" : "tablet";
}

// Put text on this device's clipboard. Works inside a click, tap or key press (and, in
// Chromium browsers, for a few seconds after one). Returns whether it worked.
function copyHere(text) {
  const prev = document.activeElement;
  const ta = document.createElement("textarea");
  ta.value = text; ta.readOnly = true; ta.setAttribute("aria-hidden", "true");
  ta.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;" +
    "user-select:text;-webkit-user-select:text;font-size:16px";
  document.body.appendChild(ta);
  let viaEvent = false;
  const onCopy = (e) => { e.clipboardData.setData("text/plain", text); e.preventDefault(); viaEvent = true; };
  document.addEventListener("copy", onCopy, true);
  let ok = false;
  try {
    ta.focus({ preventScroll: true });
    ta.setSelectionRange(0, text.length);
    ok = document.execCommand("copy");
  } catch { ok = false; }
  document.removeEventListener("copy", onCopy, true);
  ta.remove();
  if (prev && prev !== document.body && prev.focus) prev.focus({ preventScroll: true });
  return viaEvent || ok;
}
function canCopyNow() {
  if (document.hidden || !document.hasFocus()) return false;
  const ua = navigator.userActivation;
  return ua ? ua.isActive : true;
}

function onClip(m) {
  clip.kind = m.kind;
  clip.pc = m.kind === "text" ? norm(m.s || "") : null;
  clip.files = m.kind === "files" ? m : null;
  clip.picture = m.kind === "picture" ? m : null;
  if (m.ask) { renderClip(); return; }           // the answer to opening the card: not news
  if (clip.pc && clip.pc === clip.sent) { renderClip(); return; }   // what we just sent over
  clip.at = performance.now();
  renderClip();
  if (clip.files || clip.picture) {               // downloads only start with a tap
    if (clipCard.hidden) showToast();
    return;
  }
  if (!clip.pc) {
    hideToast();
    if (m.kind === "private") setStatus("📋 Copied on the PC, but marked private (like a password), so it stays there", 3500);
    else if (m.kind === "big") setStatus("📋 Copied on the PC, but it's too long to share", 3000);
    return;
  }
  if (hereWord() === "computer" && canCopyNow() && copyHere(clip.pc)) {
    hideToast();
    setStatus("📋 Copied to this computer too", 1500);
  } else if (clipCard.hidden) {
    showToast();
  }
}

// ---- "Copied on the PC" pop-up ----
let toastTimer = 0;
function showToast() {
  const btn = document.getElementById("clip-toast-copy");
  const shown = document.getElementById("clip-toast-preview");
  const thumb = document.getElementById("clip-toast-pic");
  thumb.hidden = !clip.picture;
  if (clip.picture) {
    if (thumb.dataset.id !== clip.picture.id) {
      thumb.dataset.id = clip.picture.id;
      thumb.src = pictureUrl(clip.picture, true);
    }
    shown.textContent = pictureLine(clip.picture);
    btn.textContent = "Download";
  } else if (clip.files) {
    shown.textContent = filesLine(clip.files);
    btn.textContent = "Download";
  } else {
    const first = clip.pc.split("\n").map((l) => l.trim()).find(Boolean) || "(spaces)";
    shown.textContent = `“${first.length > 80 ? first.slice(0, 80) + "…" : first}”`;
    btn.textContent = `Copy to ${hereWord()}`;
  }
  btn.classList.remove("done");
  clipToast.classList.toggle("files", !!(clip.files || clip.picture));
  clipToast.hidden = false;
  placeFloating();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, clip.files || clip.picture ? 20000 : 12000);
}
function hideToast() { clearTimeout(toastTimer); clipToast.hidden = true; placeFloating(); }

// ---- files copied on the PC ----
function fmtSize(n) {
  if (n < 1024) return `${n} bytes`;
  const units = ["KB", "MB", "GB", "TB"];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
  return `${n < 10 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}
const fileIcon = (it) => (it.d ? "📁" : "📄");
// One line: "📄 report.pdf · 2.1 MB", "📁 Photos · 120 files · 1.2 GB", "📄 a.txt and 3 more · 9 KB".
function filesLine(f) {
  const n = f.items.length + f.more, first = f.items[0];
  const what = n === 1 ? `${fileIcon(first)} ${first.n}` : `${fileIcon(first)} ${first.n} and ${n - 1} more`;
  const over = f.over ? "over " : "";
  const count = f.items.some((it) => it.d) ? ` · ${over}${f.count.toLocaleString()} file${f.count === 1 ? "" : "s"}` : "";
  return `${what}${count} · ${over}${fmtSize(f.size)}`;
}
function filesList(f) {
  const box = document.createElement("div");
  box.className = "clip-files";
  for (const it of f.items.slice(0, 8)) {
    const row = document.createElement("div"), name = document.createElement("span"), size = document.createElement("em");
    name.textContent = `${fileIcon(it)} ${it.n}`;
    size.textContent = it.d ? "folder" : fmtSize(it.s);
    row.append(name, size);
    box.append(row);
  }
  const n = f.items.length + f.more, sum = document.createElement("div");
  sum.className = "sum";
  const over = f.over ? "over " : "";
  sum.textContent = (n > 8 ? `and ${n - 8} more · ` : "") +
    `${over}${f.count.toLocaleString()} file${f.count === 1 ? "" : "s"}, ${over}${fmtSize(f.size)}` +
    (f.zip ? " · downloads as one zip" : "");
  if (n > 1 || f.zip) box.append(sum);
  return box;
}
// ---- a picture copied on the PC ----
const pictureUrl = (p, thumb) =>
  `/picture/${encodeURIComponent(p.id)}/${encodeURIComponent(p.name)}${thumb ? "?thumb=1" : ""}`;
const pictureLine = (p) => `🖼 Picture · ${p.w} × ${p.h} · ${fmtSize(p.size).replace(" ", " ")}`;
// The picture itself, in the 📋 card: a phone's touch-and-hold menu copies it or saves it to
// Photos, and a computer's right-click menu has Copy image.
function pictureBox(p) {
  const img = document.createElement("img");
  img.className = "clip-pic"; img.src = pictureUrl(p); img.alt = "Picture copied on the PC";
  img.draggable = true;
  const info = document.createElement("div");
  info.className = "clip-pic-info"; info.textContent = pictureLine(p);
  return [img, info];
}

function downloadFromPc(btn) {
  const f = clip.files || clip.picture;
  if (!f) return;
  const a = document.createElement("a");
  a.href = f === clip.picture ? pictureUrl(f) : `/files/${encodeURIComponent(f.id)}/${encodeURIComponent(f.name)}`;
  a.download = f.name;
  a.hidden = true;
  document.body.append(a);
  a.click();
  a.remove();
  flashDone(btn, "✓ Downloading");
  if (clipToast.contains(btn)) { clearTimeout(toastTimer); toastTimer = setTimeout(hideToast, 900); }
  setStatus(`⬇ ${f.name}: it's in this ${hereWord()}'s downloads`, 3500);
}

// ---- 📋 card ----
function preview(t) {
  return t.length > 3000 ? `${t.slice(0, 3000)}\n…(${t.length.toLocaleString()} characters in all)` : t;
}
function renderClip() {
  if (clipCard.hidden) return;
  const word = hereWord();
  const has = typeof clip.pc === "string" && clip.pc.length > 0;
  const f = clip.files, p = clip.picture;
  clipPcEl.classList.toggle("pic", !!p);
  if (p) {
    if (clipPcEl.dataset.pic !== p.id) {           // (not again for every key typed below)
      clipPcEl.replaceChildren(...pictureBox(p));
      clipPcEl.dataset.pic = p.id;
    }
  } else if (f) clipPcEl.replaceChildren(filesList(f));
  else {
    clipPcEl.textContent = has ? preview(clip.pc)
      : clip.kind === "text" ? "The PC's clipboard is empty."
      : CLIP_EMPTY[clip.kind] || "Checking the PC…";
  }
  if (!p) delete clipPcEl.dataset.pic;
  clipPcEl.classList.toggle("empty", !has && !f && !p);
  if (!clipCopyBtn.classList.contains("done")) {
    clipCopyBtn.textContent = p ? "⬇ Download picture" : f ? (f.zip ? "⬇ Download as one zip" : "⬇ Download") : `Copy to this ${word}`;
  }
  clipCopyBtn.disabled = !has && !f && !p;
  const typed = clipOut.value.length > 0;
  for (const b of clipCard.querySelectorAll('[data-clip="paste"], [data-clip="send"]')) b.disabled = !typed;
  clipTip.textContent = p
    ? (word === "computer" ? "To paste the picture on this computer, right-click it and choose Copy image."
      : "Touch and hold the picture to copy it, or to save it to Photos.")
    : word === "computer"
    ? `Shortcuts work too: ${isMac ? "⌘V" : "Ctrl+V"} pastes this computer's text or copied files on the PC, text you copy on the PC is copied here by itself, and files can be dropped anywhere on the page.`
    : `Text, files and pictures you copy on the PC also pop up at the bottom, with a Copy or Download button.`;
}
function placeFloating() {
  let bottom = document.getElementById("bar").offsetHeight + 10 / pageK;
  const card = document.getElementById("clip-card"), toast = document.getElementById("clip-toast");
  const files = document.getElementById("file-toast");
  if (card && !card.hidden) {
    card.style.bottom = `${bottom}px`;
    card.style.maxHeight = `${document.getElementById("stage").clientHeight - 20 / pageK}px`;
  }
  if (toast && !toast.hidden) {
    toast.style.bottom = `${bottom}px`;
    bottom += toast.offsetHeight + 8 / pageK;     // the sending progress goes above it
  }
  if (files && !files.hidden) files.style.bottom = `${bottom}px`;
}
function toggleClipCard(open = clipCard.hidden) {
  if (open) {
    if (!speedPanel.hidden) toggleSpeedPanel(false);
    if (!orderCard.hidden) toggleOrderCard(false);
    hideToast();
    clipCard.hidden = false;
    placeFloating();
    if (!clip.pc) clip.kind = null;              // "Checking the PC…" until it answers
    renderClip();
    send({ t: "clipget" });
    if (hereWord() === "computer") clipOut.focus({ preventScroll: true });
  } else {
    if (clipCard.contains(document.activeElement)) document.activeElement.blur();
    clipCard.hidden = true;
  }
  clipBtn.classList.toggle("on", !clipCard.hidden);
}

function flashDone(btn, text) {
  const label = btn.textContent;
  btn.textContent = text; btn.classList.add("done");
  setTimeout(() => { btn.classList.remove("done"); btn.textContent = label; renderClip(); }, 1200);
}
function copyFromPc(btn) {
  if (clip.files || clip.picture) { downloadFromPc(btn); return; }
  if (!clip.pc) return;
  if (copyHere(clip.pc)) {
    flashDone(btn, "✓ Copied");
    if (clipToast.contains(btn)) { clearTimeout(toastTimer); toastTimer = setTimeout(hideToast, 900); }
    return;
  }
  // Not allowed by this browser: show the text so it can be copied by hand.
  toggleClipCard(true);
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  const r = document.createRange(); r.selectNodeContents(clipPcEl);
  const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
  setStatus("Couldn't copy by itself here: select the text and copy it", 3500);
}

// Text from this device onto the PC's clipboard, then pressed `keys` (Ctrl+V) to paste it.
function sendPaste(text, keys, note) {
  if (!ws || ws.readyState !== 1) { setStatus("Not connected to the PC", 2000); return false; }
  const msg = JSON.stringify({ t: "paste", s: text, keys });
  if (text.length > CLIP_MAX || new TextEncoder().encode(msg).length > MAX_MESSAGE) {
    setStatus("📋 That's too much text to send at once", 3000);
    return false;
  }
  ws.send(msg);
  clip.pc = clip.sent = text; clip.kind = "text"; clip.files = clip.picture = null; clip.at = performance.now();
  if (note) setStatus(note, 1600);
  renderClip();
  return true;
}

function onClipButton(e) {
  const b = e.target.closest("[data-clip]");
  if (!b || b.disabled) return;
  const act = b.dataset.clip;
  if (act === "copy") copyFromPc(b);
  else if (act === "paste" || act === "send") {
    const text = norm(clipOut.value);
    if (!text) return;
    const pasting = act === "paste";
    if (sendPaste(text, pasting ? ["ctrl", "v"] : [],
        pasting ? "📋 Pasted on the PC" : "📋 Copied to the PC: paste it there with Ctrl+V or the Paste button")) {
      clipOut.value = "";
      toggleClipCard(false);
    }
  }
  else if (act === "files") { toggleClipCard(false); pickFiles(); }
  else if (act === "done") toggleClipCard(false);
  else if (act === "dismiss") hideToast();
  else if (act === "open") toggleClipCard(true);
}
clipCard.addEventListener("click", onClipButton);
clipToast.addEventListener("click", onClipButton);
clipOut.addEventListener("input", renderClip);
clipOut.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.preventDefault(); toggleClipCard(false); }
  else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {   // Ctrl+Enter = Paste on PC
    e.preventDefault();
    clipCard.querySelector('[data-clip="paste"]').click();
  }
});
// Tapping the screen picture closes the card (without clicking on the PC).
stage.addEventListener("pointerdown", (e) => {
  if (clipCard.hidden) return;
  e.stopImmediatePropagation(); e.preventDefault();
  toggleClipCard(false);
}, true);

// ---- paste shortcuts (Ctrl+V, ⌘V, Shift+Insert, Ctrl+Shift+V) ----
// The browser shares this computer's clipboard only in a paste event, so the shortcut is let
// through and the paste event decides: if you've been in another app since the PC last copied,
// this computer's text is what you mean, so it goes onto the PC's clipboard first. Otherwise
// (the text came from the PC, or the PC copied a picture), the PC pastes its own clipboard,
// formatting and all.
const PASTE_KEYS = new Set(["ctrl+v", "ctrl+shift+v", "shift+insert"]);
let pasteWait = null;
// Every browser sends the paste to a focused text box, so for a paste shortcut an invisible
// one is focused just for that key press (the way web spreadsheets catch pastes).
const pasteCatcher = document.createElement("textarea");
pasteCatcher.setAttribute("aria-hidden", "true");
pasteCatcher.tabIndex = -1;
pasteCatcher.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;" +
  "font-size:16px;user-select:text;-webkit-user-select:text";
document.body.appendChild(pasteCatcher);
function endCatch() {
  if (document.activeElement === pasteCatcher) pasteCatcher.blur();
  pasteCatcher.value = "";
}
function isPasteKey(keys) { return PASTE_KEYS.has(keys.join("+")); }
function startPaste(keys) {
  if (pasteWait) clearTimeout(pasteWait.timer);
  const a = document.activeElement;
  if (!a || !a.matches("textarea, input")) pasteCatcher.focus({ preventScroll: true });
  // No paste event at all (the browser kept the shortcut): the PC pastes its own clipboard.
  pasteWait = { keys, timer: setTimeout(() => {
    const w = pasteWait; pasteWait = null;
    endCatch();
    if (w) send({ t: "key", keys: w.keys });
  }, 300) };
}
document.addEventListener("paste", (e) => {
  if (e.target === clipOut) return;               // the card's box: an ordinary paste
  const text = norm((e.clipboardData && e.clipboardData.getData("text/plain")) || "");
  const files = e.clipboardData ? [...e.clipboardData.files] : [];
  // Files copied in this computer's file manager (a Mac also gives their names as text), or
  // a copied picture such as a screenshot.
  const fileCopy = files.length > 0 &&
    (!text || text.split("\n").every((l) => !l.trim() || files.some((f) => f.name === l.trim())));
  const w = pasteWait;
  if (w) {
    clearTimeout(w.timer); pasteWait = null;
    e.preventDefault();
    endCatch();
    const mine = backAt > clip.at;               // been in another app since the PC last copied
    if (fileCopy && mine) pasteFiles(files, w.keys);
    else if (text && text !== clip.pc && mine) sendPaste(text, w.keys, `📋 Pasted from this ${hereWord()}`);
    else send({ t: "key", keys: w.keys });
  } else if (e.target === kbd) {                  // the phone's own Paste in the ⌨ box
    e.preventDefault();
    if (text) sendPaste(text, ["ctrl", "v"], "📋 Pasted on the PC");
  }
}, true);

// ---------- files: sent from here to the PC ----------
// 📁 (or "Send files to the PC…" in the 📋 card) picks files; on a computer they can also be
// dropped anywhere on the page (folders too), or copied in its file manager and pasted with
// Ctrl+V. They go one at a time into the PC's Downloads folder (never over a file already
// there), then they're copied on the PC, so Ctrl+V pastes them into a folder, an email or a
// chat. A Ctrl+V paste is pasted right away instead, and isn't kept in Downloads.
const filePick = document.getElementById("file-pick");
const fileToast = document.getElementById("file-toast");
const fileBar = document.getElementById("file-bar");
const fileAct = document.getElementById("file-act");
let sending = null;               // files on their way: { batch, n, total, base, i, xhr, ... }
let fileToastTimer = 0, onFileAct = null;

function pickFiles() {
  if (sending) { setStatus("Still sending the last files", 2000); return; }
  filePick.value = "";
  filePick.click();
}
filePick.addEventListener("change", () => {
  sendFiles([...filePick.files].map((file) => ({ file, path: file.name })));
  filePick.value = "";
});

function showFileToast({ title, detail = "", progress = null, act = "", onAct = null, ok = false, hideAfter = 0 }) {
  document.getElementById("file-title").textContent = title;
  document.getElementById("file-detail").textContent = detail;
  fileBar.hidden = progress === null;
  if (progress !== null) document.getElementById("file-progress").style.width = `${Math.round(progress * 100)}%`;
  fileAct.textContent = act;
  onFileAct = onAct;
  fileToast.classList.toggle("ok", ok);
  const fresh = fileToast.hidden;
  fileToast.hidden = false;
  if (fresh) placeFloating();
  clearTimeout(fileToastTimer);
  if (hideAfter) fileToastTimer = setTimeout(hideFileToast, hideAfter);
}
function hideFileToast() { clearTimeout(fileToastTimer); fileToast.hidden = true; }
fileToast.addEventListener("click", (e) => {
  const b = e.target.closest("[data-file]");
  if (!b) return;
  if (b.dataset.file === "act" && onFileAct) onFileAct();
  else if (b.dataset.file === "dismiss") {
    if (sending) sending.quiet = true;            // keeps sending, out of the way
    hideFileToast();
  }
});

const baseName = (path) => path.split("/").pop();
function showProgress(s, loaded) {
  if (s.quiet) return;
  const done = s.base + loaded, item = s.list[s.i];
  const sizes = `${fmtSize(done)} of ${fmtSize(s.total)}`;
  showFileToast({
    title: s.paste ? "Sending to the PC to paste…" : s.n === 1 ? `Sending ${baseName(item.path)}` : `Sending ${s.i + 1} of ${s.n}`,
    detail: s.n === 1 ? sizes : `${baseName(item.path)} · ${sizes}`,
    progress: s.total ? done / s.total : s.i / s.n,
    act: "Stop", onAct: () => { s.xhr && s.xhr.abort(); },
  });
}

function uploadOne(s, last) {
  const item = s.list[s.i];
  return new Promise((resolve, reject) => {
    const q = new URLSearchParams({ batch: s.batch, name: item.path, size: String(item.file.size) });
    if (last) q.set("last", "1");
    if (s.paste) q.set("paste", "1");
    if (s.picture) q.set("picture", "1");
    const xhr = s.xhr = new XMLHttpRequest();
    xhr.open("POST", `/upload?${q}`);
    xhr.upload.onprogress = (e) => showProgress(s, e.loaded);
    xhr.onload = () => {
      let r = null;
      try { r = JSON.parse(xhr.responseText); } catch { /* not an answer from Pocket Desk */ }
      if (xhr.status === 200 && r && r.ok) resolve(r);
      else reject(new Error((r && r.error) || `The PC answered ${xhr.status}.`));
    };
    xhr.onerror = () => reject(new Error("The connection to the PC dropped."));
    xhr.onabort = () => reject(new Error("stopped"));
    xhr.send(item.file);
  });
}

// The PC's clipboard now holds what was just sent (the PC doesn't announce its own copies).
function pcCopiedFromHere() {
  clip.pc = null; clip.files = clip.picture = null; clip.kind = null; clip.at = performance.now();
  hideToast();                                    // an older "Copied on the PC" is out of date
  renderClip();
}

async function sendFiles(list, opts = {}) {
  if (!list.length) { setStatus("Nothing to send (an empty folder?)", 2500); return; }
  if (sending) { setStatus("Still sending the last files", 2000); return; }
  const id = [...crypto.getRandomValues(new Uint8Array(12))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const s = sending = { batch: id, list, n: list.length, i: 0, base: 0, xhr: null, quiet: false,
    paste: !!opts.paste, picture: !!opts.picture, total: list.reduce((t, x) => t + x.file.size, 0) };
  const saved = [];
  let error = null, copied = false;
  for (s.i = 0; s.i < s.n; s.i++) {
    showProgress(s, 0);
    try {
      const r = await uploadOne(s, s.i === s.n - 1);
      saved.push(r.name);
      copied = r.copied;
    } catch (err) { error = err; break; }
    s.base += list[s.i].file.size;
  }
  sending = null;
  if (copied) pcCopiedFromHere();
  const show = saved.length && !s.paste ? "Show on PC" : "";
  const showIt = () => { send({ t: "showfiles", batch: id }); hideFileToast(); setStatus("Opening File Explorer on the PC", 1500); };
  if (!error) {
    if (s.paste) {
      hideFileToast();
      send({ t: "key", keys: opts.keys });
      setStatus(`📋 Pasted from this ${hereWord()}`, 1600);
      return;
    }
    const tops = new Set(list.map((x) => x.path.split("/")[0]));
    const folder = tops.size === 1 && list[0].path.includes("/") ? [...tops][0] : null;
    const renamed = s.n === 1 && saved[0] !== list[0].path;
    showFileToast({
      title: `✓ ${folder ? `📁 ${folder}` : s.n === 1 ? saved[0] : `${s.n} files`} sent to the PC`,
      detail: (renamed ? `Saved as ${saved[0]} in Downloads` : "Saved in Downloads") +
        (copied ? `, and copied there: Ctrl+V pastes ${s.n === 1 && !folder ? "it" : "them"}` : ""),
      progress: 1, ok: true, act: show, onAct: showIt, hideAfter: 15000,
    });
  } else if (error.message === "stopped") {
    showFileToast({ title: "Stopped", detail: saved.length && !s.paste
      ? `${saved.length} of ${s.n} sent, in the PC's Downloads folder` : "Nothing more was sent",
      act: show, onAct: showIt, hideAfter: 8000 });
  } else {
    showFileToast({ title: `Couldn't send ${baseName(list[s.i].path)}`,
      detail: error.message + (saved.length && !s.paste ? ` (${saved.length} of ${s.n} sent)` : ""),
      act: show, onAct: showIt });
  }
}
window.addEventListener("beforeunload", (e) => { if (sending) e.preventDefault(); });

function pasteFiles(files, keys) {
  sendFiles(files.map((f) => ({ file: f, path: f.name || "pasted" })),
    { paste: true, keys, picture: files.length === 1 && /^image\/(png|jpeg|gif|bmp|webp)$/.test(files[0].type) });
}

// Dropping files (or folders) anywhere on the page.
const dropZone = document.getElementById("drop-zone");
let dropTimer = 0;
// (Not a picture dragged out of the 📋 card: that's on its way to this computer, not the PC.)
let dragFromPage = false;
document.addEventListener("dragstart", () => { dragFromPage = true; });
document.addEventListener("dragend", () => { dragFromPage = false; });
const draggingFiles = (e) => !dragFromPage && e.dataTransfer && [...e.dataTransfer.types].includes("Files");
function onDragOver(e) {
  if (!draggingFiles(e)) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "copy";
  dropZone.hidden = false;
  clearTimeout(dropTimer);                        // hides once the drag has left the page
  dropTimer = setTimeout(() => { dropZone.hidden = true; }, 300);
}
document.addEventListener("dragenter", onDragOver);
document.addEventListener("dragover", onDragOver);
document.addEventListener("drop", (e) => {
  if (!draggingFiles(e)) return;
  e.preventDefault();
  clearTimeout(dropTimer);
  dropZone.hidden = true;
  if (sending) { setStatus("Still sending the last files", 2000); return; }
  // What was dropped can only be read during this event; folders are read afterwards.
  const entries = [...e.dataTransfer.items].filter((it) => it.kind === "file")
    .map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null));
  const files = [...e.dataTransfer.files];
  if (!entries.length || !entries.every(Boolean)) {
    sendFiles(files.map((file) => ({ file, path: file.name })));
    return;
  }
  const folders = entries.some((en) => en.isDirectory);
  if (folders) setStatus("Reading the folder…");
  readEntries(entries).then((list) => {
    if (folders) setStatus("Reading the folder…", 1);
    sendFiles(list);
  });
});
async function readEntries(entries) {
  const out = [];
  const fileOf = (en) => new Promise((res, rej) => en.file(res, rej));
  async function children(dir) {
    const reader = dir.createReader(), all = [];
    for (;;) {
      const some = await new Promise((res, rej) => reader.readEntries(res, rej));
      if (!some.length) return all;
      all.push(...some);
    }
  }
  async function walk(en, prefix) {
    if (en.isFile) {
      try { out.push({ file: await fileOf(en), path: prefix + en.name }); } catch { /* unreadable: left out */ }
    } else if (en.isDirectory) {
      for (const child of await children(en).catch(() => [])) await walk(child, `${prefix}${en.name}/`);
    }
  }
  for (const en of entries) await walk(en, "");
  return out;
}

// ---------- a laptop's own keyboard -> PC keys ----------
// With no text box focused, every key goes to the PC as it's pressed: characters are typed
// as text (so any keyboard layout works), other keys and shortcuts are pressed as keys, and
// the browser's own shortcuts (Ctrl+S, F5, Space to scroll...) are kept out of the way.
// The laptop's system keeps a few for itself (Alt+Tab, the Windows key, Ctrl+W / T / N):
// the toolbar's Next app, Win and Close buttons cover those. Typing in Chinese or another
// input-method language needs the ⌨ box, where the input method can work.
const NAMED_KEYS = { Enter: "enter", Backspace: "backspace", Tab: "tab", Escape: "esc",
  Delete: "delete", Insert: "insert", Home: "home", End: "end", PageUp: "pageup",
  PageDown: "pagedown", ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up",
  ArrowDown: "down", ContextMenu: "apps", Pause: "pause", PrintScreen: "printscreen", " ": "space" };
for (let i = 1; i <= 12; i++) NAMED_KEYS[`F${i}`] = `f${i}`;
// Where the key is on a US keyboard, for shortcuts whose character isn't plain ASCII
// (Ctrl+Shift+1 reports "!", Option+A on a Mac reports "å").
const CODE_KEYS = { Minus: "-", Equal: "=", BracketLeft: "[", BracketRight: "]", Backslash: "\\",
  Semicolon: ";", Quote: "'", Comma: ",", Period: ".", Slash: "/", Backquote: "`" };
for (const c of "ABCDEFGHIJKLMNOPQRSTUVWXYZ") CODE_KEYS[`Key${c}`] = c.toLowerCase();
for (let d = 0; d <= 9; d++) CODE_KEYS[`Digit${d}`] = String(d);
const NOT_SENT = new Set(["Shift", "Control", "Alt", "AltGraph", "Meta", "OS", "Fn", "CapsLock",
  "NumLock", "ScrollLock", "Process", "Dead", "Unidentified"]);

// What a key press means on the PC: { text } to type, { keys } to press, or null.
function pcKey(e) {
  const key = e.key || "";
  if (e.isComposing || NOT_SENT.has(key)) return null;
  // AltGr (Ctrl+Alt on Windows) makes characters on many layouts: AltGr+Q = @ is text.
  const altGr = e.getModifierState && e.getModifierState("AltGraph");
  const mods = [];
  if ((e.ctrlKey && !altGr) || (isMac && e.metaKey)) mods.push("ctrl");
  if (e.altKey && !altGr) mods.push("alt");
  if (e.metaKey && !isMac) mods.push("win");
  const char = [...key].length === 1;
  if (char && !mods.length) return key === " " ? { keys: ["space"] } : { text: key };
  if (e.shiftKey) mods.push("shift");
  let name = NAMED_KEYS[key];
  if (!name && char) {
    const k = key.toLowerCase();
    name = /^[a-z0-9;=,\-.\/`[\]\\']$/.test(k) ? k : CODE_KEYS[e.code];
  }
  return name ? { keys: [...mods, name] } : null;
}

document.addEventListener("keydown", (e) => {
  // The ⌨ box, the clipboard card's box and the speed slider handle their own keys.
  if (e.target !== pasteCatcher && e.target.closest &&
      e.target.closest("input, textarea, select, [contenteditable]")) return;
  // While the 📋 card is open, keys are for the card (Ctrl+C copies text selected in it).
  if (!clipCard.hidden) {
    if (e.key === "Escape") { toggleClipCard(false); e.preventDefault(); }
    return;
  }
  const k = pcKey(e);
  // A paste shortcut is left to the browser, which hands this computer's clipboard to the page.
  if (k && k.keys && isPasteKey(k.keys)) { startPaste(k.keys); return; }
  if (k && k.text) send({ t: "text", s: k.text });
  else if (k) send({ t: "key", keys: k.keys });
  e.preventDefault();
});

setMode(mode, !localStorage.getItem("pdSeenHelp2"));
localStorage.setItem("pdSeenHelp2", "1");
pinToVisible();          // after everything above is set up
connect();
