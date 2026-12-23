/* Douyin Dub — Tiện ích dùng chung: chọn phần tử, gọi API, thông báo, biểu tượng, lưu tạm, dọn dẹp khi đổi trang. */
"use strict";

// ------------------------------------------------------------------ tiện ích
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const SPK = ["#5B7BD5", "#C2577A", "#2F948A", "#8C6BD1", "#C97F2E", "#5E8F3E", "#B0574A", "#3F86B5"];
const spkColor = (i) => SPK[i % SPK.length];
const fmtTime = (s) => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const ago = (ts) => {
  const d = (Date.now() / 1000 - ts);
  if (d < 60) return "vừa xong";
  if (d < 3600) return `${Math.floor(d / 60)} phút trước`;
  if (d < 86400) return `${Math.floor(d / 3600)} giờ trước`;
  return new Date(ts * 1000).toLocaleDateString("vi-VN");
};
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* bỏ qua */ } },
};
const ICON = {
  play: '<svg viewBox="0 0 12 12"><path d="M3 1.5v9l7.5-4.5z"/></svg>',
  stop: '<svg viewBox="0 0 12 12"><rect x="2.5" y="2.5" width="7" height="7" rx="1"/></svg>',
  down: '<svg viewBox="0 0 24 24"><path d="M12 4v12m0 0-5-5m5 5 5-5M5 20h14"/></svg>',
  film: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/></svg>',
  x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>',
};

async function api(path, opts = {}) {
  const isForm = opts.body instanceof FormData;
  const r = await fetch("/api" + path, {
    method: opts.method || (opts.body ? "POST" : "GET"),
    headers: opts.body && !isForm ? { "Content-Type": "application/json" } : {},
    body: opts.body && !isForm ? JSON.stringify(opts.body) : opts.body,
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch { /* không phải JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

function toast(msg, isErr = false) {
  const t = el(`<div class="toast${isErr ? " err" : ""}">${esc(msg)}</div>`);
  $("#toasts").append(t);
  setTimeout(() => t.remove(), isErr ? 6000 : 3000);
}

// Dọn timer / kết nối khi đổi trang
let cleanups = [];
const onCleanup = (fn) => cleanups.push(fn);
function runCleanups() { cleanups.forEach((f) => { try { f(); } catch { /* bỏ qua */ } }); cleanups = []; }

function follow(taskId, { onState, onLog, onEnd, since = 0 } = {}) {
  const es = new EventSource(`/api/tasks/${taskId}/events?since=${since}`);
  es.addEventListener("state", (e) => onState && onState(JSON.parse(e.data)));
  es.addEventListener("log", (e) => onLog && onLog(JSON.parse(e.data)));
  es.addEventListener("end", () => { es.close(); onEnd && onEnd(); });
  es.onerror = () => { /* trình duyệt tự kết nối lại */ };
  onCleanup(() => es.close());
  return es;
}
