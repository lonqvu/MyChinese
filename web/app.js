/* Douyin Dub — frontend (không framework, không build). */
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

// ------------------------------------------------------------------ trạng thái máy (thanh trái)
let STATUS = null;
async function loadStatus() {
  try { STATUS = await api("/status"); } catch { return STATUS; }
  const g = STATUS.gpu;
  const llmName = { anthropic: "Claude API", openai: "GPT", ollama: "Ollama", claude_code: "Claude Pro", codex: "ChatGPT" }[STATUS.llm.provider] || STATUS.llm.provider;
  const run = STATUS.running.filter((t) => t.kind === "job").length;
  const gpuRow = !g ? `<span class="dot warn"></span>Không thấy GPU, sẽ chạy CPU`
    : g.torch_cuda === false ? `<span class="dot err"></span>${esc(g.name)}: PyTorch đang là bản CPU, chạy lại install.bat để dùng GPU`
    : `<span class="dot ok"></span>${esc(g.name)} · ${g.vram} GB`;
  const llm = STATUS.llm;
  const low = (STATUS.disks || []).filter((d) => d.low);
  $("#machine").innerHTML = `
    ${low.map((d) => `<div class="row"><span class="dot err"></span>Ổ ${esc(d.drive)} chỉ còn ${d.free_gb} GB trống${d.which === "system" ? ", chạy DonDepOC.bat để dọn" : ""}</div>`).join("")}
    <div class="row">${gpuRow}</div>
    <div class="row"><span class="dot ${llm.ready ? "ok" : llm.checking ? "warn" : "err"}"></span>Dịch bằng ${esc(llmName)}${llm.ready ? "" : llm.checking ? ": đang kiểm tra…" : ": chưa sẵn sàng"}</div>
    ${run ? `<div class="row"><span class="dot warn"></span>${run} video đang chạy</div>` : ""}`;
  return STATUS;
}

const STEP_NAME_BY_TAG = { "1": "Lấy video", "2": "Tách giọng", "2b": "Dò phụ đề Trung", "3": "Nhận dạng lời thoại", "3e": "Nguồn lời",
  "3c": "Đo ngữ điệu", "3d": "Giọng mẫu", "3b": "Bảng tên riêng", "4": "Dịch", "6": "Đọc tiếng Việt",
  "6b": "Kiểm tra đồng bộ", "5": "Phụ đề", "7": "Trộn âm", "8": "Xuất video", "9": "Tiêu đề, mô tả" };

// ------------------------------------------------------------------ điều hướng
const routes = [
  [/^#?\/?$/, viewProjects, "projects"],
  [/^#\/p\/([^\/?#]+)$/, viewProject, "projects"],
  [/^#\/prompts(?:\/([\w\-]+))?$/, viewPrompts, "prompts"],
  [/^#\/addons$/, viewAddons, "addons"],
  [/^#\/settings$/, viewSettings, "settings"],
];
async function router() {
  runCleanups();
  closeSheet();
  const hash = location.hash || "#/";
  for (const [re, fn, nav] of routes) {
    const m = hash.match(re);
    if (m) {
      $$(".nav").forEach((a) => a.removeAttribute("aria-current"));
      $$(".nav").forEach((a) => { if (a.dataset.route === nav) a.setAttribute("aria-current", "page"); });
      const main = $("#main");
      main.innerHTML = "";
      await fn(main, ...m.slice(1).map((x) => { try { return x && decodeURIComponent(x); } catch { return x; } }));
      return;
    }
  }
  location.hash = "#/";
}
window.addEventListener("hashchange", router);

// ================================================================== DỰ ÁN
const STATUS_BADGE = {
  running: (j) => `<span class="badge run"><span class="spin"></span>${esc(j.task?.step_label || "Đang chạy")}${j.task?.percent != null ? ` · ${Math.round(j.task.percent)}%` : ""}</span>`,
  queued: () => `<span class="badge run">Đang chờ</span>`,
  done: (j) => j.review === "pending" ? `<span class="badge run">Chờ duyệt</span>`
    : j.review === "approved" ? `<span class="badge ok">Đã duyệt</span>`
    : j.review === "rejected" ? `<span class="badge">Đã bỏ</span>` : `<span class="badge ok">Xong</span>`,
  failed: () => `<span class="badge err">Lỗi</span>`,
  stopped: () => `<span class="badge">Đã dừng</span>`,
  idle: () => `<span class="badge">Chưa chạy</span>`,
};

async function viewProjects(main) {
  document.title = "Dự án · Douyin Dub";
  const st = STATUS || await loadStatus();
  const page = el(`<div class="page">
    <div class="page-head"><h1>Dự án</h1></div>
    <div id="ready"></div>
    <section class="drop" id="drop" aria-label="Thêm video">
      <div>
        <h2>Thả video tiếng Trung vào đây</h2>
        <p class="muted">MP4, MOV hoặc MKV. Mỗi video thành một dự án, mở lại để sửa bất cứ lúc nào.</p>
      </div>
      <div><input type="file" id="pick" accept="video/*" hidden><button class="btn dark" id="pickBtn">Chọn video</button></div>
      <form class="or" id="urlForm">
        <span>hoặc</span>
        <input type="url" id="url" placeholder="Dán link Douyin, Bilibili hoặc YouTube" aria-label="Link video">
        <button class="btn" type="submit">Dùng link này</button>
      </form>
    </section>
    <div id="jobs"></div>
  </div>`);
  main.append(page);

  // Ô "Còn 1 bước trước khi dịch": chỉ cập nhật ĐÚNG ô này, không vẽ lại cả trang
  // (vẽ lại trang sẽ đóng bảng tuỳ chọn khi bạn vừa chọn video).
  function renderReady(st) {
    const box = $("#ready", page);
    if (!box) return;
    if (!st || st.llm.ready) { box.innerHTML = ""; return; }
    if (st.llm.checking) {
      box.innerHTML = `<div class="notice"><p><span class="spin"></span> Đang kiểm tra kết nối AI dịch${st.llm.waited ? ` (${st.llm.waited}s, tối đa 60s)` : ""}… Vẫn thêm video được.</p></div>`;
      return;
    }
    box.innerHTML = "";
    const n = el(`<div class="notice"><p><b>Còn 1 bước trước khi dịch:</b> <span id="readyHint">${esc(st.llm.hint)}</span></p>
      <button class="btn" id="recheck">Kiểm tra lại</button><a class="btn dark" href="#/settings">Mở Cài đặt</a></div>`);
    box.append(n);
    $("#recheck", n).onclick = async (e) => {
      e.target.disabled = true; e.target.textContent = "Đang kiểm tra…";
      try {
        const r = await api("/llm/check", { method: "POST" });
        if (r.ready) { n.remove(); toast("Đã kết nối, sẵn sàng dịch"); loadStatus(); }
        else $("#readyHint", n).textContent = r.hint;
      } catch (err) { toast(err.message, true); }
      e.target.disabled = false; e.target.textContent = "Kiểm tra lại";
    };
  }
  renderReady(st);
  if (st?.llm.checking) {                // luồng nền đang kiểm tra → hỏi lại mỗi 4 giây, chỉ cập nhật ô thông báo
    const poll = setInterval(async () => {
      const s2 = await loadStatus().catch(() => null);
      if (!s2) return;
      renderReady(s2);
      if (!s2.llm.checking) clearInterval(poll);
    }, 4000);
    onCleanup(() => clearInterval(poll));
  }

  const drop = $("#drop", page);
  const pick = $("#pick", page);
  $("#pickBtn", page).onclick = () => pick.click();
  pick.onchange = () => pick.files[0] && openNewSheet({ file: pick.files[0] });
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => {
    const f = [...e.dataTransfer.files].find((x) => x.type.startsWith("video/") || /\.(mp4|mov|mkv|webm|flv)$/i.test(x.name));
    f ? openNewSheet({ file: f }) : toast("Chỉ nhận file video (mp4, mov, mkv…)", true);
  });
  $("#urlForm", page).onsubmit = (e) => {
    e.preventDefault();
    const u = $("#url", page).value.trim();
    if (!/^https?:\/\//.test(u)) return toast("Link phải bắt đầu bằng http:// hoặc https://", true);
    openNewSheet({ url: u });
  };

  async function renderJobs() {
    let jobs = [];
    try { jobs = await api("/jobs"); } catch (e) { return toast(e.message, true); }
    const box = $("#jobs", page);
    if (!jobs.length) {
      box.innerHTML = `<div class="empty">Chưa có dự án nào. Video bạn dịch sẽ hiện ở đây.</div>`;
      return false;
    }
    box.innerHTML = `<div class="list-head"><span></span><span>Video</span><span>Trạng thái</span><span>Đồng bộ</span><span>Cập nhật</span></div>
      <div class="job-rows">${jobs.map((j) => `
      <a class="job-row" href="#/p/${encodeURIComponent(j.id)}">
        ${j.has_thumb ? `<img class="thumb" src="/api/jobs/${j.id}/file/thumb.jpg" alt="">` : `<span class="thumb"></span>`}
        <span class="job-title"><span class="job-name">${esc(j.name)}</span>
          <span class="job-meta">${[j.duration ? fmtTime(j.duration) : "", j.lines ? `${j.lines} câu` : "", j.speakers > 1 ? `${j.speakers} người nói` : ""].filter(Boolean).join(", ") || "&nbsp;"}</span></span>
        <span class="job-status">${(STATUS_BADGE[j.status] || STATUS_BADGE.idle)(j)}
          ${j.status === "failed" && j.error ? `<span class="job-err" title="${esc(j.error)}">${esc(j.error)}</span>` : ""}</span>
        <span class="job-meta">${j.sync ? (j.sync.review ? `${j.sync.review} chỗ cần xem` : "Khớp hết") : "—"}</span>
        <span class="job-meta">${ago(j.created)}</span>
      </a>`).join("")}</div>`;
    return jobs.some((j) => j.status === "running" || j.status === "queued");
  }
  const busy = await renderJobs();
  const timer = setInterval(async () => { if (await renderJobs() === false) {} }, busy ? 2500 : 8000);
  onCleanup(() => clearInterval(timer));
}

// ------------------------------------------------------------------ thư viện giọng: danh mục + nghe thử
let VOICES = null;
async function loadVoices() {
  if (!VOICES) VOICES = await api("/voices");
  return VOICES;
}
function voiceName(id) {
  for (const g of VOICES?.groups || []) for (const v of g.voices) if (v.id === id) return v.name;
  return id;
}
let PREVIEW = null;                      // 1 file nghe thử phát tại 1 thời điểm
// Dừng hẳn 1 trình phát: chỉ pause() thì trình duyệt vẫn giữ kết nối tải âm thanh — nghe thử vài lần là đủ
// 6 kết nối tối đa tới máy chủ, mọi thao tác khác (lưu, chạy) phải xếp hàng chờ như bị treo.
function releaseAudio(a) {
  if (!a) return;
  a.pause();
  a.removeAttribute("src");
  a.load();
}
function stopPreview() {
  if (PREVIEW) { releaseAudio(PREVIEW.audio); PREVIEW.btn.innerHTML = ICON.play; PREVIEW.btn.classList.remove("busy"); PREVIEW = null; }
}
async function previewVoice(btn, voice, extra = {}) {
  const same = PREVIEW && PREVIEW.btn === btn;
  stopPreview();
  if (same) return;
  const me = (PREVIEW = { btn });
  btn.classList.add("busy"); btn.innerHTML = ICON.stop;
  btn.setAttribute("aria-label", "Dừng nghe thử");
  try {
    const r = await api("/voices/preview", { method: "POST", body: { voice, ...extra } });
    if (PREVIEW !== me) return;                       // đã bấm nút khác trong lúc chờ
    btn.classList.remove("busy");
    me.audio = new Audio(r.url);
    me.audio.onended = () => { if (PREVIEW === me) stopPreview(); else releaseAudio(me.audio); };
    await me.audio.play();
    if (r.note) toast(r.note);
  } catch (err) {
    if (PREVIEW === me) stopPreview();
    toast(err.message, true);
  } finally { btn.setAttribute("aria-label", "Nghe thử"); }
}
function voiceOptions(selected, { inherit = "" } = {}) {
  return (inherit ? `<option value="">${esc(inherit)}</option>` : "") + (VOICES?.groups || []).map((g) =>
    `<optgroup label="${esc(g.group)}">${g.voices.map((v) => `<option value="${esc(v.id)}" ${v.ok ? "" : "disabled"} ${v.id === selected ? "selected" : ""}>${esc(v.name)}${v.ok ? "" : " — " + esc(v.need || "chưa dùng được")}</option>`).join("")}</optgroup>`).join("");
}

// ------------------------------------------------------------------ bảng tuỳ chọn khi thêm video
function closeSheet() { $$(".scrim, .sheet").forEach((n) => n.remove()); }

function openNewSheet({ file, url, preset }) {
  stopPreview();
  closeSheet();                                            // không bao giờ mở chồng 2 bảng
  const st = STATUS || {};
  const last = preset ? { ...preset.options } : store.get("dd-options", {});   // hồ sơ: dùng đúng tuỳ chọn đã lưu
  const seed = st.addons?.seedvc, eleven = st.eleven, vieneu = st.addons?.vieneu;
  const o = { tts: seed ? "vc" : "edge", voice: "", mode: "narrate", burn_subs: true, review: true, sync: true, orig_vol: 0.12, ...last };
  if (seed && (!last.tts || (last.tts === "edge" && !last.tts_manual))) o.tts = "vc";        // có Seed-VC thì mặc định giọng người gốc
  if ((o.tts === "vc" && !seed) || (o.tts === "eleven" && !eleven) || (o.tts === "clone" && !vieneu)) o.tts = "edge";
  // 1 danh sách giọng duy nhất: "auto" = Microsoft nam/nữ luân phiên theo người nói; vc/eleven/clone = cách đọc riêng
  const ENGINE_OK = { vc: seed, eleven, clone: vieneu };
  let pick = o.voice || (["vc", "eleven", "clone"].includes(o.tts) ? o.tts : seed ? "vc" : "auto");
  if (ENGINE_OK[pick] === false) pick = "auto";
  const llmReady = st.llm?.ready || st.llm?.checking;          // đang kiểm tra: vẫn cho dịch, lỗi thật sẽ báo rõ ở bước dịch

  const scrim = el(`<div class="scrim"></div>`);
  const sheet = el(`<form class="sheet" role="dialog" aria-modal="true" aria-labelledby="sheetTitle">
    <div class="sheet-head">
      <div><h2 id="sheetTitle">Dịch video này</h2><p class="muted">Có thể đổi giọng và sửa lời sau khi dịch xong.</p></div>
      <button type="button" class="btn icon ghost" data-close aria-label="Đóng">${ICON.x}</button>
    </div>
    <div class="sheet-body">
      <div class="file-chip">${ICON.film}<div><b>${esc(file ? file.name : url)}</b>
        <span class="muted">${file ? `${(file.size / 1048576).toFixed(1)} MB` : "Tải từ link khi bắt đầu"}</span></div></div>

      <div class="group"><h3>Hồ sơ cấu hình</h3>
        <p class="muted">Mỗi kênh đăng (vd TikTok A) 1 bộ tuỳ chọn. Chọn hồ sơ để điền sẵn mọi thứ bên dưới; chỉnh xong bấm Lưu để cập nhật / tạo hồ sơ mới.</p>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <select id="profSel" style="flex:1;min-width:200px"><option value="">Không dùng hồ sơ</option>
            ${preset ? `<option value="${esc(preset.name)}" selected>${esc(preset.name)}</option>` : ""}</select>
          <button type="button" class="btn" id="profSave">Lưu thành hồ sơ…</button></div>
      </div>

      <div class="group voice-group"><h3>Giọng đọc tiếng Việt</h3>
        <p class="muted">Bấm ▶ để nghe thử rồi chọn. Đổi giọng riêng cho từng nhân vật được ở tab Người nói sau khi dịch.</p>
        <label class="field sample">Câu nghe thử<input type="text" id="sampleText" maxlength="200"></label>
        <div class="voice-list" id="voiceList" role="radiogroup" aria-label="Giọng đọc"><p class="muted">Đang tải danh sách giọng…</p></div>
        <label class="switch"><input type="checkbox" name="single_speaker" ${o.single_speaker ? "checked" : ""}>Chỉ có 1 người nói — bỏ qua phân tích nhân vật, cả video dùng 1 giọng</label>
      </div>

      <div class="group"><h3>Loại video</h3>
        <div class="segmented" role="radiogroup" aria-label="Loại video">
          <label><input type="radio" name="video_kind" value="normal" ${o.video_kind !== "meme" ? "checked" : ""}>Video thường</label>
          <label><input type="radio" name="video_kind" value="meme" ${o.video_kind === "meme" ? "checked" : ""}>Video meme / toàn chữ</label>
        </div>
        <p class="muted" id="kindHelp"></p>
      </div>

      <div class="group" id="textFromGroup"><h3>Lấy lời để dịch từ</h3>
        <div class="segmented" role="radiogroup" aria-label="Lấy lời để dịch từ">
          <label><input type="radio" name="text_from" value="auto" ${!["speech", "screen"].includes(o.text_from) ? "checked" : ""}>Tự động</label>
          <label><input type="radio" name="text_from" value="speech" ${o.text_from === "speech" ? "checked" : ""}>Giọng nói</label>
          <label><input type="radio" name="text_from" value="screen" ${o.text_from === "screen" ? "checked" : ""}>Chữ trên video</label>
        </div>
        <p class="muted" id="textFromHelp"></p>
      </div>

      <div class="group"><h3>Kiểu âm thanh</h3>
        <div class="segmented" role="radiogroup" aria-label="Kiểu âm thanh">
          <label><input type="radio" name="mode" value="narrate" ${!["dub", "subs"].includes(o.mode) ? "checked" : ""}>Thuyết minh</label>
          <label><input type="radio" name="mode" value="dub" ${o.mode === "dub" ? "checked" : ""}>Lồng tiếng</label>
          <label><input type="radio" name="mode" value="subs" ${o.mode === "subs" ? "checked" : ""}>Chỉ phụ đề</label>
        </div>
        <p class="muted" id="modeHelp"></p>
      </div>

      <div class="group"><h3>Văn phong dịch</h3>
        <select name="style" aria-label="Văn phong dịch">${Object.entries(st.styles || { tu_nhien: "Tự nhiên" }).map(([k, n]) =>
          `<option value="${k}" ${(o.style || "tu_nhien") === k ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
        <label class="field">Ghi chú cho AI <span class="help">Không bắt buộc. Vd: nhân vật chính là Tiểu Quất, khi cãi nhau xưng tao – mày; giữ nguyên tên món ăn.</span>
          <textarea name="notes" rows="2" placeholder="Điều AI cần biết riêng về video này">${preset ? esc(o.notes || "") : ""}</textarea></label>
        <p class="muted small">Sửa sâu hơn ở trang <a href="#/prompts">Prompt AI</a>.</p>
      </div>

      <label class="switch"><input type="checkbox" name="burn_subs" ${o.burn_subs ? "checked" : ""}>In phụ đề tiếng Việt vào video</label>

      <details class="more"><summary>Nâng cao</summary>
        <div class="group" style="margin-top:12px">
          <label class="switch"><input type="checkbox" name="review" ${o.review ? "checked" : ""}>Cho AI soát lại bản dịch (chậm hơn, tự nhiên hơn)</label>
          <label class="switch"><input type="checkbox" name="sync" ${o.sync ? "checked" : ""}>Tự sửa câu đọc lệch thời gian</label>
          <label class="field" id="volField">Âm lượng giọng gốc khi thuyết minh: <output id="volOut">${Math.round(o.orig_vol * 100)}%</output>
            <input type="range" name="orig_vol" min="0" max="0.4" step="0.02" value="${o.orig_vol}"></label>
          ${url ? `<label class="field">Lấy cookie từ trình duyệt (dự phòng)<span class="help">Thường không cần: app tự tải Douyin, và dùng cookie đã dán ở Cài đặt nếu có. Chrome/Edge phải tắt hẳn trình duyệt mới đọc được; Firefox ổn nhất.</span>
            <select name="cookies"><option value="">Không dùng</option><option value="firefox">Firefox</option><option value="chrome">Chrome</option><option value="edge">Edge</option></select></label>` : ""}
          <label class="field">Tên riêng và xưng hô<span class="help">Mỗi dòng một cặp, ví dụ: 师父 = sư phụ</span>
            <textarea name="glossary" rows="3" placeholder="师父 = sư phụ&#10;小李 = Tiểu Lý">${preset ? esc(o.glossary || "") : ""}</textarea></label>
        </div>
      </details>
    </div>
    <div class="sheet-foot">
      ${llmReady ? "" : `<span class="muted" style="margin-right:auto">${esc(st.llm?.hint || "Chưa kết nối AI dịch")}</span>`}
      <button type="button" class="btn" data-close>Huỷ</button>
      <button type="submit" class="btn primary" ${llmReady ? "" : "disabled"}>Bắt đầu dịch</button>
    </div>
  </form>`);
  document.body.append(scrim, sheet);
  const close = () => { stopPreview(); closeSheet(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  scrim.onclick = close;
  $$("[data-close]", sheet).forEach((b) => (b.onclick = close));
  $("[data-close]", sheet)?.focus();

  // danh sách giọng (tải từ server, kèm nút nghe thử)
  (async () => {
    try {
      const v = await loadVoices();
      $("#sampleText", sheet).value = v.sample;
      const row = (x) => `
        <label class="vrow${x.ok ? "" : " off"}"><input type="radio" name="voice" value="${esc(x.id)}" ${x.id === pick ? "checked" : ""} ${x.ok ? "" : 'disabled data-off="1"'}>
          <span class="vtext"><b>${esc(x.name)}</b><span class="muted">${esc(x.ok ? x.desc : x.need)}</span></span>
          ${x.id === "auto" || ["vc", "eleven", "clone"].includes(x.id) ? "<span></span>"
            : `<button type="button" class="play" data-try="${esc(x.id)}" aria-label="Nghe thử ${esc(x.name)}" ${x.ok ? "" : "disabled"}>${ICON.play}</button>`}
        </label>`;
      const auto = { id: "auto", name: "Tự động (Microsoft)", desc: "Giọng nữ HoaiMy và nam NamMinh luân phiên theo từng nhân vật", ok: true };
      const groups = v.groups.map((g) => g.group === "Giống người gốc" ? { ...g, group: "Gợi ý", voices: [auto, ...g.voices] } : g);
      $("#voiceList", sheet).innerHTML = groups.map((g) => `<div class="vgroup"><h4>${esc(g.group)}</h4><div class="vgrid">${g.voices.map(row).join("")}</div></div>`).join("");
      $$("[data-try]", sheet).forEach((b) => (b.onclick = (e) => {
        e.preventDefault();
        const r = b.closest(".vrow").querySelector("input");
        if (!r.disabled) r.checked = true;
        previewVoice(b, b.dataset.try, { text: $("#sampleText", sheet).value });
      }));
      textFromHelp();                              // chọn "Chữ trên video" thì khoá các giọng bắt chước người gốc
    } catch (err) { $("#voiceList", sheet).innerHTML = `<p class="muted">Không tải được danh sách giọng: ${esc(err.message)}</p>`; }
  })();

  const modeHelp = () => {
    const mode = $("input[name=mode]:checked", sheet).value;
    $("#modeHelp", sheet).textContent = {
      dub: "Bỏ hẳn giọng gốc, chỉ còn giọng Việt và nhạc nền.",
      subs: "Không lồng tiếng: giữ nguyên tiếng gốc, chỉ in phụ đề tiếng Việt vào video. Video có sẵn phụ đề Trung thì chữ Việt dịch theo đúng từng dòng đó, hiện / tắt cùng lúc chữ gốc. Nhanh hơn nhiều, không cần GPU cho giọng.",
    }[mode] || "Giữ giọng gốc rất nhỏ phía sau giọng Việt, như phim thuyết minh.";
    $("#volField", sheet).hidden = mode !== "narrate";
    $(".voice-group", sheet).hidden = mode === "subs";
    const burn = $("input[name=burn_subs]", sheet);
    if (mode === "subs") { burn.dataset.was = burn.checked ? "1" : ""; burn.checked = true; burn.disabled = true; }
    else if (burn.disabled) { burn.disabled = false; burn.checked = burn.dataset.was !== ""; }
  };
  $$("input[name=mode]", sheet).forEach((r) => (r.onchange = modeHelp));
  modeHelp();
  const textFromHelp = () => {
    const tf = $("input[name=text_from]:checked", sheet).value;
    $("#textFromHelp", sheet).textContent = {
      speech: "Nghe lời người nói trong video. Chữ Trung in sẵn (nếu có) chỉ dùng để sửa lỗi nghe nhầm và được che đi.",
      screen: "Video không có người nói, chỉ có chữ Trung: đọc chữ trên video làm lời, dịch rồi in tiếng Việt đè lên chỗ chữ Trung đã che. Lồng tiếng thì đọc bằng giọng trong thư viện (không có giọng người gốc để bắt chước).",
    }[tf] || "Nghe lời người nói; video gần như không có lời nói mà có chữ Trung thì tự chuyển sang đọc chữ trên video.";
    const noOrig = tf === "screen";                // không có giọng người gốc → bỏ các cách đọc bắt chước giọng
    $$("#voiceList input[name=voice]", sheet).forEach((r) => {
      if (!["vc", "eleven", "clone"].includes(r.value)) return;
      r.disabled = noOrig || r.dataset.off === "1";
      if (noOrig && r.checked) { const a = $("#voiceList input[name=voice][value=auto]", sheet); if (a) a.checked = true; }
    });
  };
  $$("input[name=text_from]", sheet).forEach((r) => (r.onchange = textFromHelp));
  textFromHelp();
  const kindHelp = (changed) => {
    const meme = $("input[name=video_kind]:checked", sheet).value === "meme";
    $("#kindHelp", sheet).textContent = meme
      ? "Video chủ yếu là chữ (meme, ảnh chế, chữ chú thích): đọc toàn bộ chữ Trung trên hình, dịch kiểu meme, làm mờ chữ Trung và in chữ Việt đè đúng chỗ đó (chữ đậm, màu, viền dày). Chữ nhỏ trên đồ vật chỉ in, không đọc. Mặc định giữ nhạc gốc (Chỉ phụ đề), muốn có giọng đọc thì chọn kiểu âm thanh khác."
      : "Video có người nói (phim, vlog, review…): dịch lời nói, chữ Trung in sẵn được che và thay bằng phụ đề Việt.";
    $("#textFromGroup", sheet).hidden = meme;
    if (meme) {
      $("input[name=text_from][value=screen]", sheet).checked = true;
      if (changed) { $("input[name=mode][value=subs]", sheet).checked = true; modeHelp(); }
    } else if (changed) {
      $("input[name=text_from][value=auto]", sheet).checked = true;
    }
    textFromHelp();
  };
  $$("input[name=video_kind]", sheet).forEach((r) => (r.onchange = () => kindHelp(true)));
  kindHelp(false);
  $("input[name=orig_vol]", sheet).oninput = (e) => ($("#volOut", sheet).textContent = `${Math.round(e.target.value * 100)}%`);

  let profList = [];
  api("/profiles").then((ps) => {
    profList = ps;
    $("#profSel", sheet).innerHTML = `<option value="">Không dùng hồ sơ</option>` + ps.map((p) =>
      `<option value="${esc(p.name)}" ${preset && preset.name === p.name ? "selected" : ""}>${esc(p.name)} — ${esc(p.summary)}</option>`).join("");
  }).catch(() => {});
  $("#profSel", sheet).onchange = (e) => {
    const p = profList.find((x) => x.name === e.target.value);
    openNewSheet({ file, url, preset: p });
  };
  const collect = () => {
    const f = new FormData(sheet);
    const v = f.get("voice") || pick;
    const engine = ["vc", "eleven", "clone"].includes(v) ? v : "edge";
    return {
      tts: engine, voice: engine === "edge" && v !== "auto" ? v : "",
      tts_manual: engine === "edge" && (seed || v !== "auto"), mode: f.get("mode"), video_kind: f.get("video_kind") || "normal", text_from: f.get("video_kind") === "meme" ? "screen" : (f.get("text_from") || "auto"), burn_subs: f.get("mode") === "subs" || !!f.get("burn_subs"), single_speaker: !!f.get("single_speaker"), review: !!f.get("review"),
      sync: !!f.get("sync"), orig_vol: Number(f.get("orig_vol")), cookies: f.get("cookies") || "", glossary: f.get("glossary") || "",
      style: f.get("style") || "tu_nhien", notes: (f.get("notes") || "").trim(),
    };
  };
  $("#profSave", sheet).onclick = async () => {
    const name = (prompt("Tên hồ sơ (vd: TikTok A). Trùng tên thì ghi đè.", $("#profSel", sheet).value || "") || "").trim();
    if (!name) return;
    try {
      const { cookies, ...opts } = collect();
      profList = await api("/profiles", { method: "POST", body: { name, options: opts } });
      $("#profSel", sheet).innerHTML = `<option value="">Không dùng hồ sơ</option>` + profList.map((p) =>
        `<option value="${esc(p.name)}" ${p.name.toLowerCase() === name.toLowerCase() ? "selected" : ""}>${esc(p.name)} — ${esc(p.summary)}</option>`).join("");
      toast(`Đã lưu hồ sơ “${name}”`);
    } catch (err) { toast(err.message, true); }
  };

  sheet.onsubmit = async (e) => {
    e.preventDefault();
    stopPreview();
    const opts = { ...collect(), profile: $("#profSel", sheet).value || "" };
    if (!opts.profile) store.set("dd-options", { ...opts, glossary: "", cookies: "", notes: "", profile: "" });
    const body = new FormData();
    if (file) body.append("file", file);
    if (url) body.append("url", url);
    body.append("options", JSON.stringify(opts));
    const btn = $("button[type=submit]", sheet);
    btn.disabled = true; btn.textContent = file ? "Đang tải video lên…" : "Đang tạo dự án…";
    try {
      const r = await api("/jobs", { body });
      close();
      location.hash = `#/p/${encodeURIComponent(r.id)}`;
    } catch (err) {
      btn.disabled = false; btn.textContent = "Bắt đầu dịch";
      toast(err.message, true);
    }
  };
}

// ================================================================== 1 DỰ ÁN
const PHASES = [
  { key: "prepare", name: "Chuẩn bị", steps: ["1", "2", "2b"] },
  { key: "listen", name: "Nghe", steps: ["3", "3e", "3c", "3d"] },
  { key: "translate", name: "Dịch", steps: ["3b", "4"] },
  { key: "voice", name: "Lồng tiếng", steps: ["6", "6b"] },
  { key: "export", name: "Xuất video", steps: ["5", "7", "8"] },
];
const MODE_NAME = { narrate: "Thuyết minh", dub: "Lồng tiếng", subs: "Chỉ phụ đề" };
const TTS_NAME = { edge: "Giọng có sẵn", vc: "Giống người gốc (Seed-VC)", eleven: "ElevenLabs", clone: "VieNeu", piper: "Piper" };

async function viewProject(main, id) {
  let job;
  await loadVoices().catch(() => {});                 // để hiện đúng tên giọng đã chọn
  try { job = await api(`/jobs/${id}`); } catch (e) {
    main.innerHTML = `<div class="page"><div class="empty">Không tìm thấy dự án này. <a href="#/">Về danh sách dự án</a></div></div>`;
    return;
  }
  document.title = `${job.name} · Douyin Dub`;
  const page = el(`<div class="page">
    <div class="crumbs"><a href="#/">Dự án</a></div>
    <div class="page-head"><div><h1>${esc(job.name)}</h1>
      <p class="muted" id="sub"></p></div><div class="head-actions" id="actions"></div></div>
    <div id="progress"></div>
    <div class="work">
      <div class="player" id="player"></div>
      <div>
        <div class="tabs" role="tablist">
          <button class="tab" role="tab" data-tab="lines" aria-selected="true">Lời thoại<span class="count" id="nLines"></span></button>
          <button class="tab" role="tab" data-tab="speakers" aria-selected="false">Người nói<span class="count" id="nSpk"></span></button>
          <button class="tab" role="tab" data-tab="address" aria-selected="false">Xưng hô</button>
          <button class="tab" role="tab" data-tab="tech" aria-selected="false">Chi tiết kỹ thuật</button>
        </div>
        <div id="tab-lines" role="tabpanel"></div>
        <div id="tab-speakers" role="tabpanel" hidden></div>
        <div id="tab-address" role="tabpanel" hidden></div>
        <div id="tab-tech" role="tabpanel" hidden></div>
      </div>
    </div>
  </div>`);
  main.append(page);
  $$(".tab", page).forEach((t) => (t.onclick = () => {
    $$(".tab", page).forEach((x) => x.setAttribute("aria-selected", x === t));
    ["lines", "speakers", "address", "tech"].forEach((k) => ($(`#tab-${k}`, page).hidden = k !== t.dataset.tab));
    if (t.dataset.tab === "speakers") renderSpeakers();
    if (t.dataset.tab === "address") renderAddress();
    if (t.dataset.tab === "tech") renderTech();
  }));

  const S = { job, segs: [], edits: {}, video: null, view: job.has_output ? "vi" : "orig", follow: true, logLines: [] };

  // ---------------- đầu trang
  function renderHead() {
    const j = S.job;
    const o = j.options || {};
    $("#sub", page).textContent = [j.duration ? fmtTime(j.duration) : "", o.mode === "subs" ? "" : o.voice ? voiceName(o.voice) : (TTS_NAME[o.tts] || ""), MODE_NAME[o.mode] || "Thuyết minh"]
      .filter(Boolean).join(", ");
    const running = j.status === "running" || j.status === "queued";
    const a = $("#actions", page);
    a.innerHTML = "";
    if (running) {
      a.append(el(`<button class="btn" id="stop">${ICON.stop.replace("viewBox", 'fill="currentColor" viewBox')}Dừng</button>`));
      $("#stop", a).onclick = async () => {
        if (!confirm("Dừng dự án này? Các bước đã xong được giữ lại, bấm Chạy tiếp để làm nốt.")) return;
        await api(`/jobs/${id}/stop`, { method: "POST" });
        toast("Đã dừng");
      };
    } else {
      if (j.has_output && j.review === "pending") {
        const ap = el(`<button class="btn primary">Duyệt đăng</button>`);
        ap.onclick = async () => {
          if (!confirm(`Duyệt video này để đăng?\n\nTiêu đề: ${j.package?.title || j.name}`)) return;
          const r = await api(`/jobs/${id}/approve`, { method: "POST" });
          toast(r.where || "Đã duyệt");
          location.reload();
        };
        a.append(ap);
      }
      if (j.has_output) a.append(el(`<a class="btn ${j.review === "pending" ? "" : "primary"}" href="/api/jobs/${id}/download">${ICON.down}Tải video</a>`));
      const more = el(`<details class="menu"><summary class="btn">Khác</summary>
        <div class="panel menu-pop">
          <button class="btn ghost" data-act="rerender">Xuất lại video</button>
          ${j.review === "approved" ? `<button class="btn ghost" data-act="republish">Lưu lại vào thư mục đăng (ghép khung)</button>` : ""}
          <button class="btn ghost" data-act="restart">Chạy lại từ đầu</button>
          <button class="btn ghost danger" data-act="delete">Xoá dự án</button>
        </div></details>`);
      const outside = (e) => { if (!more.contains(e.target)) more.open = false; };
      document.addEventListener("click", outside);
      onCleanup(() => document.removeEventListener("click", outside));
      $("[data-act=restart]", more).onclick = () => runMode("restart", "Chạy lại từ đầu? Bản dịch và các chỉnh sửa hiện tại sẽ bị thay.");
      const rp = $("[data-act=republish]", more);
      if (rp) rp.onclick = async () => {
        more.open = false;
        try {
          const r = await api(`/jobs/${id}/publish`, { method: "POST" });
          alert(r.where || "Đã lưu");
        } catch (e) { toast(e.message, true); }
      };
      $("[data-act=rerender]", more).onclick = async () => {
        if (!confirm("Xuất lại video với cài đặt phụ đề hiện tại (cỡ chữ…)? Bản dịch và giọng đọc giữ nguyên.")) return;
        try {
          await api(`/jobs/${id}/run`, { body: { mode: "steps", steps: ["subtitle", "render"] } });
          window.scrollTo({ top: 0 });
          await reloadJob();
        } catch (e) { toast(e.message, true); }
      };
      $("[data-act=delete]", more).onclick = async () => {
        if (!confirm(`Xoá dự án “${j.name}”? Không khôi phục được.`)) return;
        await api(`/jobs/${id}`, { method: "DELETE" });
        toast("Đã xoá dự án");
        location.hash = "#/";
      };
      a.append(more);
    }
  }

  async function runMode(mode, ask) {
    if (ask && !confirm(ask)) return;
    try {
      await api(`/jobs/${id}/run`, { body: { mode } });
      window.scrollTo({ top: 0 });
      await reloadJob();
    } catch (e) { toast(e.message, true); }
  }

  // ---------------- tiến độ
  function renderProgress() {
    const j = S.job, t = j.task, box = $("#progress", page);
    if (j.status === "done" || j.status === "idle") { box.innerHTML = ""; return; }
    if (j.status === "failed" || j.status === "stopped") {
      const failed = j.status === "failed";
      const stepName = STEP_NAME_BY_TAG[j.failed_step] || "";
      box.innerHTML = failed ? `<section class="errpanel" role="alert">
        <div class="errpanel-head">
          <div><h2>Lỗi${stepName ? ` ở bước ${esc(stepName)}` : ""}</h2>
            <p class="errmsg">${esc(j.error || "Có lỗi không rõ.")}</p></div>
          <div class="fail-act"><button class="btn" id="copyErr">Sao chép lỗi</button><button class="btn dark" id="cont">Chạy tiếp</button></div>
        </div>
        ${(j.error_keys || []).length ? `<div class="errkeys"><h3>Dòng báo nguyên nhân</h3>
          <ol>${j.error_keys.map((l) => `<li>${esc(l)}</li>`).join("")}</ol></div>` : ""}
        ${j.error_detail ? `<details class="errfull" open><summary>Toàn bộ đoạn lỗi (${j.error_detail.split("\n").length} dòng)</summary>
          <pre class="errlog">${esc(j.error_detail)}</pre></details>` : ""}
        <div class="errlinks"><a class="btn ghost" href="/api/jobs/${id}/log/download">Tải file log đầy đủ</a>
          <button class="btn ghost" id="toTech">Xem nhật ký theo từng bước</button></div>
      </section>` : `<div class="notice fail"><div class="fail-main"><p><b>Đã dừng.</b> Các bước đã xong vẫn được giữ.</p>
          <span class="fail-act"><button class="btn dark" id="cont">Chạy tiếp</button></span></div></div>`;
      const tt = $("#toTech", box);
      if (tt) tt.onclick = () => { const tab = $$('[role="tab"]', page).find((b) => /kỹ thuật/.test(b.textContent)); tab?.click(); tab?.scrollIntoView({ behavior: "smooth" }); };
      $("#cont", box).onclick = () => runMode("continue");
      const cp = $("#copyErr", box);
      if (cp) cp.onclick = async () => {
        const text = `Douyin Dub lỗi\nDự án: ${j.name}\nBước: ${stepName || j.failed_step || ""}\n${j.error}\n\nNguyên nhân:\n${(j.error_keys || []).join("\n")}\n\n${j.error_detail || ""}`;
        try { await navigator.clipboard.writeText(text); toast("Đã sao chép, dán vào tin nhắn để gửi"); }
        catch { const t = document.createElement("textarea"); t.value = text; document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); toast("Đã sao chép"); }
      };
      return;
    }
    const done = new Set(t?.done_steps || []);
    const nowPhase = t?.phase;
    const idx = PHASES.findIndex((p) => p.key === nowPhase);
    const pct = Math.round(t?.percent || 0);
    const eta = t?.eta != null ? (t.eta < 60 ? "còn dưới 1 phút" : `còn khoảng ${Math.round(t.eta / 60)} phút`) : "";
    box.innerHTML = `<section class="panel progress" aria-live="polite">
      <div class="progress-now"><b>${j.status === "queued" ? "Đang chờ video khác chạy xong" : esc(t?.step_label || "Đang bắt đầu")}…</b>
        <span class="muted"><span id="elapsed" aria-label="Thời gian đã chạy">${t ? fmtTime(t.elapsed) : ""}</span>${eta ? ` · ${eta}` : ""}</span></div>
      <div class="pbar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}" aria-label="Tiến độ">
        <i style="width:${pct}%"></i><span>${pct}%</span></div>
      ${t?.detail ? `<p class="progress-detail">${esc(t.detail)}</p>` : ""}
      ${t?.idle >= 180 ? `<p class="progress-warn">Đã ${Math.floor(t.idle / 60)} phút không có tiến triển. Nếu lần đầu chạy thì có thể đang tải model, mạng chậm sẽ lâu.
        Mở tab Chi tiết kỹ thuật để xem dòng cuối, hoặc bấm Dừng rồi Chạy tiếp.</p>` : ""}
      <div class="phases">${PHASES.map((p, i) => {
        const cls = i < idx || p.steps.every((s) => done.has(s)) ? "done" : i === idx ? "now" : "";
        return `<div class="phase ${cls}"><i></i><span>${p.name}</span></div>`;
      }).join("")}</div>
      <p class="muted">Có thể đóng trang này, video vẫn chạy tiếp. Mở lại dự án để xem.</p>
    </section>`;
  }

  // đồng hồ thời gian chạy (đếm ở trình duyệt, server chỉ gửi khi đổi bước)
  let clockBase = null;
  const clock = setInterval(() => {
    const t = S.job.task, e = $("#elapsed", page);
    if (!t || !e || S.job.status !== "running") return;
    if (!clockBase || clockBase.id !== t.id + t.step) clockBase = { id: t.id + t.step, at: Date.now(), from: t.elapsed };
    e.textContent = fmtTime(clockBase.from + (Date.now() - clockBase.at) / 1000);
  }, 1000);
  onCleanup(() => clearInterval(clock));

  // ---------------- video
  function renderPlayer() {
    const box = $("#player", page);
    const j = S.job;
    const hasIn = j.status !== "queued";
    if (!j.has_output && !hasIn) { box.innerHTML = `<div class="player-empty">Video sẽ hiện ở đây</div>`; return; }
    const src = S.view === "vi" && j.has_output ? "output.mp4" : "input.mp4";
    const t = S.video ? S.video.currentTime : 0;
    box.innerHTML = `
      <video controls preload="metadata" src="/api/jobs/${id}/file/${src}?v=${Date.now()}"></video>
      ${j.has_output ? `<div class="segmented" role="radiogroup" aria-label="Xem bản">
        <label><input type="radio" name="view" value="vi" ${S.view === "vi" ? "checked" : ""}>Tiếng Việt</label>
        <label><input type="radio" name="view" value="orig" ${S.view === "orig" ? "checked" : ""}>Bản gốc</label></div>` : ""}`;
    S.video = $("video", box);
    S.video.addEventListener("loadedmetadata", () => { if (t) S.video.currentTime = t; }, { once: true });
    S.video.addEventListener("error", () => { box.innerHTML = `<div class="player-empty">Video gốc sẽ hiện sau bước Chuẩn bị</div>`; S.video = null; });
    S.video.addEventListener("timeupdate", highlightNow);
    $$("input[name=view]", box).forEach((r) => (r.onchange = () => { S.view = r.value; renderPlayer(); }));
  }

  // ---------------- lời thoại (điểm nhấn: 2 làn + vạch đồng bộ)
  async function loadSegments() {
    try { S.segs = await api(`/jobs/${id}/segments`); } catch { S.segs = []; }
    $("#nLines", page).textContent = S.segs.length ? S.segs.length : "";
    $("#nSpk", page).textContent = new Set(S.segs.map((s) => s.spk)).size || "";
    renderLines();
  }

  function syncInfo(s) {
    if (s.check) return { label: "Không nghe thấy ai nói", cls: "review", title: s.check };
    if (!s.parts.length) return { label: "", cls: "" };
    if (s.sync === "ok") return { label: "Khớp", cls: "" };
    const over = s.parts.some((p) => (p.overflow || 0) > 0.2);
    return { label: over ? "Dài hơn gốc" : "Ngắn hơn gốc", cls: "review" };
  }

  function lane(s) {
    if (!s.parts.length) return "";
    const total = s.parts.reduce((a, p) => a + (p.target || 0.5), 0);
    return `<div class="lane" aria-hidden="true">${s.parts.map((p) => {
      const fill = p.fill ?? 0, over = (p.overflow || 0) > 0.2, short = fill < 0.7;
      return `<span class="part ${over ? "over" : short ? "short" : ""}" style="width:${((p.target || 0.5) / total) * 100}%"><b style="width:${Math.min(fill, 1) * 100}%"></b></span>`;
    }).join("")}</div>`;
  }

  function renderLines() {
    const box = $("#tab-lines", page);
    if (!S.segs.length) {
      const running = S.job.status === "running" || S.job.status === "queued";
      box.innerHTML = `<div class="empty">${running ? "Lời thoại sẽ hiện ở đây sau bước Dịch." : "Chưa có lời thoại. Bấm Chạy tiếp để dịch."}</div>`;
      return;
    }
    const review = S.segs.filter((s) => s.sync === "review").length;
    const filter = S.filter || "all";
    const list = filter === "review" ? S.segs.filter((s) => s.sync === "review") : S.segs;
    box.innerHTML = `
      <div class="toolbar">
        <div class="segmented" role="radiogroup" aria-label="Lọc câu">
          <label><input type="radio" name="flt" value="all" ${filter === "all" ? "checked" : ""}>Tất cả ${S.segs.length}</label>
          <label><input type="radio" name="flt" value="review" ${filter === "review" ? "checked" : ""} ${review ? "" : "disabled"}>Cần xem ${review}</label>
        </div>
        <div class="legend"><span><i style="background:var(--orig)"></i>Lúc người gốc nói</span><span><i style="background:var(--vi)"></i>Giọng Việt lấp được</span>
          <label class="switch" style="font-size:13px"><input type="checkbox" id="followChk" ${S.follow ? "checked" : ""}>Cuộn theo video</label></div>
      </div>
      <div class="lines">${list.map((s) => {
        const si = syncInfo(s);
        const who = s.speaker || `Người ${s.spk + 1}`;
        return `<div class="line ${S.edits[s.id] !== undefined ? "edited" : ""}" data-id="${s.id}" style="--spk:${spkColor(s.spk)}">
          <div class="t"><button data-seek="${s.start}" aria-label="Phát từ ${fmtTime(s.start)}">${fmtTime(s.start)}</button><span class="who">${esc(who)}</span></div>
          <div class="zh-line" lang="zh">${esc(s.zh)}</div>
          <textarea class="vi-line" rows="1" lang="vi" aria-label="Câu tiếng Việt lúc ${fmtTime(s.start)}">${esc(S.edits[s.id] ?? s.vi)}</textarea>
          <div class="sync">${lane(s)}<span class="sync-label ${si.cls}"${si.title ? ` title="${esc(si.title)}"` : ""}>${si.label}</span>
            ${s.parts.some((p) => p.wav) ? `<button class="play" data-play="${s.id}" aria-label="Nghe giọng Việt câu này">${ICON.play}</button>` : ""}</div>
        </div>`;
      }).join("")}</div>
      <div id="savebar"></div>`;

    $$("input[name=flt]", box).forEach((r) => (r.onchange = () => { S.filter = r.value; renderLines(); }));
    $("#followChk", box).onchange = (e) => (S.follow = e.target.checked);
    $$(".vi-line", box).forEach((ta) => {
      autosize(ta);
      ta.oninput = () => {
        autosize(ta);
        const lineEl = ta.closest(".line"), sid = Number(lineEl.dataset.id);
        const orig = S.segs.find((x) => x.id === sid).vi;
        if (ta.value.trim() === orig) delete S.edits[sid]; else S.edits[sid] = ta.value;
        lineEl.classList.toggle("edited", S.edits[sid] !== undefined);
        renderSavebar();
      };
    });
    $$("[data-seek]", box).forEach((b) => (b.onclick = () => {
      if (!S.video) return;
      S.video.currentTime = Number(b.dataset.seek); S.video.play();
    }));
    $$("[data-play]", box).forEach((b) => (b.onclick = () => playLine(Number(b.dataset.play), b)));
    renderSavebar();
  }

  function autosize(ta) { ta.style.height = "auto"; ta.style.height = ta.scrollHeight + 2 + "px"; }

  let audio = null;
  function playLine(sid, btn) {
    stopPreview();
    if (audio) { const was = audio._sid; releaseAudio(audio); audio = null; $$(".play").forEach((b) => (b.innerHTML = ICON.play)); if (was === sid) return; }
    const parts = S.segs.find((x) => x.id === sid).parts.filter((p) => p.wav);
    let i = 0;
    const next = () => {
      releaseAudio(audio);
      if (i >= parts.length) { btn.innerHTML = ICON.play; audio = null; return; }
      audio = new Audio(`/api/jobs/${id}/file/tts/${parts[i++].wav}`);
      audio._sid = sid;
      audio.onended = next;
      audio.play();
    };
    btn.innerHTML = ICON.stop;
    next();
  }
  onCleanup(() => releaseAudio(audio));

  function highlightNow() {
    if (!S.video || !S.segs.length) return;
    const t = S.video.currentTime;
    const cur = S.segs.find((s) => t >= s.start && t < s.end + 0.15);
    $$(".line.now", page).forEach((n) => n.classList.remove("now"));
    if (!cur) return;
    const row = $(`.line[data-id="${cur.id}"]`, page);
    if (!row) return;
    row.classList.add("now");
    const editing = document.activeElement?.classList.contains("vi-line");
    if (S.follow && !editing && !S.video.paused) {
      const r = row.getBoundingClientRect();
      if (r.top < 90 || r.bottom > innerHeight - 90) row.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
  }

  function renderSavebar() {
    const box = $("#savebar", page);
    if (!box) return;
    const n = Object.keys(S.edits).length;
    if (!n) { box.innerHTML = ""; return; }
    box.innerHTML = `<div class="savebar"><span><b>${n} câu đã sửa.</b> Lưu để đọc lại các câu này và xuất video mới.</span>
      <span><button class="btn ghost" id="discard">Bỏ sửa</button> <button class="btn primary" id="saveRebuild">Lưu và làm lại video</button></span></div>`;
    $("#discard", box).onclick = () => { S.edits = {}; renderLines(); };
    $("#saveRebuild", box).onclick = async (e) => {
      e.target.disabled = true;
      try {
        await api(`/jobs/${id}/segments`, { method: "PUT", body: S.edits });
        S.edits = {};
        await api(`/jobs/${id}/run`, { body: { mode: "rebuild" } });
        toast("Đã lưu, đang làm lại video");
        window.scrollTo({ top: 0 });
        await reloadJob();
      } catch (err) { e.target.disabled = false; toast(err.message, true); }
    };
  }
  const beforeUnload = (e) => { if (Object.keys(S.edits).length) { e.preventDefault(); e.returnValue = ""; } };
  window.addEventListener("beforeunload", beforeUnload);
  onCleanup(() => window.removeEventListener("beforeunload", beforeUnload));

  // ---------------- người nói
  async function renderSpeakers() {
    const box = $("#tab-speakers", page);
    let sp = [];
    try { sp = await api(`/jobs/${id}/speakers`); } catch { /* chưa có */ }
    try { await loadVoices(); } catch { /* không có danh mục: vẫn hiện tên, gộp người */ }
    if (!sp.length) { box.innerHTML = `<div class="empty">Danh sách người nói sẽ hiện sau bước Nghe.</div>`; return; }
    const opts = (k) => `<option value="">Không gộp</option>` + sp.filter((x) => x.spk !== k).map((x) =>
      `<option value="${x.spk}">Cùng người với ${esc(x.name || `Người ${x.spk + 1}`)}</option>`).join("");
    box.innerHTML = `<p class="muted" style="margin-bottom:12px">Nghe giọng mẫu của từng người. Máy tách nhầm một người thành hai thì chọn “Cùng người với…”.</p>
      <div class="speakers">
        <div class="spk-head" aria-hidden="true"><span></span><span>Tên</span><span></span><span>Tách nhầm?</span><span>Gốc</span><span>Giọng đọc tiếng Việt</span></div>
        ${sp.map((x) => `
        <div class="spk-row" style="--spk:${spkColor(x.spk)}">
          <span class="sw" aria-hidden="true"></span>
          <input type="text" class="sname" data-name="${x.spk}" value="${esc(x.name)}" placeholder="Người ${x.spk + 1}" aria-label="Tên người nói ${x.spk + 1}">
          <span class="muted cnt">${x.lines} câu</span>
          <select class="smerge" data-merge="${x.spk}" aria-label="Gộp người nói ${x.spk + 1}">${opts(x.spk)}</select>
          ${x.sample ? `<button class="play orig" data-sample="${x.spk}" aria-label="Nghe giọng gốc" title="Nghe giọng gốc">${ICON.play}</button>` : `<span class="orig"></span>`}
          <div class="spk-voice">
            <span class="vlabel">Giọng đọc</span>
            <select data-voice="${x.spk}" aria-label="Giọng đọc của ${esc(x.name || `Người ${x.spk + 1}`)}">${voiceOptions(x.voice, { inherit: "Theo giọng chung của video" })}</select>
            <button class="play" data-vtry="${x.spk}" aria-label="Nghe thử giọng đã chọn" title="Nghe thử bằng câu thoại của nhân vật">${ICON.play}</button>
          </div>
        </div>`).join("")}</div>
      <div class="form-foot" style="margin-top:14px">
        <button class="btn" id="spkSave">Lưu tên</button>
        <button class="btn dark" id="spkVoice">Lưu giọng và làm lại lồng tiếng</button>
        <button class="btn" id="spkRedo">Tách lại giọng mẫu</button>
        <span class="muted">Đổi giọng đọc: bấm “Lưu giọng…”, chỉ làm lại phần lồng tiếng và xuất video.</span>
      </div>`;
    sp.forEach((x) => { if (x.merged_into != null) $(`[data-merge="${x.spk}"]`, box).value = String(x.merged_into); });
    let sAudio = null;
    $$("[data-sample]", box).forEach((b) => (b.onclick = () => {
      stopPreview();
      if (sAudio) { const k = sAudio._k; releaseAudio(sAudio); sAudio = null; $$("[data-sample]", box).forEach((x) => (x.innerHTML = ICON.play)); if (k === b.dataset.sample) return; }
      sAudio = new Audio(`/api/jobs/${id}/file/voices/spk${b.dataset.sample}.wav`);
      sAudio._k = b.dataset.sample;
      sAudio.onended = () => { b.innerHTML = ICON.play; releaseAudio(sAudio); sAudio = null; };
      b.innerHTML = ICON.stop; sAudio.play();
    }));
    onCleanup(() => releaseAudio(sAudio));
    const collect = () => ({
      names: Object.fromEntries($$("[data-name]", box).map((i) => [i.dataset.name, i.value.trim()])),
      merge: Object.fromEntries($$("[data-merge]", box).filter((s) => s.value !== "").map((s) => [s.dataset.merge, Number(s.value)])),
      voices: Object.fromEntries($$("[data-voice]", box).map((s) => [s.dataset.voice, s.value])),
    });
    const jo = (S.job || job || {}).options || {};
    const jobVoice = jo.voice || ({ vc: "vc", eleven: "eleven", clone: "clone" })[jo.tts] || "";
    $$("[data-vtry]", box).forEach((b) => (b.onclick = () => {
      const k = Number(b.dataset.vtry), x = sp.find((y) => y.spk === k);
      const v = $(`[data-voice="${k}"]`, box).value || jobVoice || "edge:vi-VN-HoaiMyNeural";
      previewVoice(b, v, { text: x?.line || undefined, job: id, spk: k });
    }));
    onCleanup(stopPreview);
    $("#spkVoice", box).onclick = async () => {
      if (!confirm("Lưu giọng đã chọn và làm lại phần lồng tiếng + xuất video? Bản dịch giữ nguyên.")) return;
      stopPreview();
      await api(`/jobs/${id}/speakers`, { method: "PUT", body: collect() });
      runMode("rebuild");
    };
    $("#spkSave", box).onclick = async () => {
      await api(`/jobs/${id}/speakers`, { method: "PUT", body: collect() });
      toast("Đã lưu tên người nói");
      loadSegments();
    };
    $("#spkRedo", box).onclick = async () => {
      if (!confirm("Tạo lại giọng mẫu và xuất video mới? Mất vài phút.")) return;
      await api(`/jobs/${id}/speakers`, { method: "PUT", body: collect() });
      store.set(`dd-chain-${id}`, "rebuild");          // làm giọng mẫu xong → tự làm lại video
      runMode("voices");
    };
  }

  // ---------------- xưng hô: nhân vật, xưng hô từng cặp, ai nói câu nào
  async function renderAddress() {
    const box = $("#tab-address", page);
    let sh;
    try { sh = await api(`/jobs/${id}/sheet`); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    if (!sh.exists) { box.innerHTML = `<div class="empty">Bộ quy ước xưng hô sẽ hiện sau bước Dịch.</div>`; return; }
    const AUD = "khán giả";
    const label = (x) => (x === null || x === undefined || x === "" || x === AUD) ? AUD : /^\d+$/.test(String(x)) ? `Người ${Number(x) + 1}` : String(x);
    const roles = sh.roles;
    let chars = sh.characters.map((c) => ({ ...c }));
    const names = () => chars.map((c) => c.name);
    const opts = (cur, withAud) => [...names(), ...(withAud ? [AUD] : [])].concat(names().includes(cur) || cur === AUD || !cur ? [] : [cur])
      .map((n) => `<option ${n === cur ? "selected" : ""}>${esc(n)}</option>`).join("");
    const draw = () => {
      box.innerHTML = `
      ${sh.summary ? `<p class="muted" style="margin-bottom:10px"><b>Nội dung:</b> ${esc(sh.summary)}</p>` : ""}
      ${sh.unknown && !roles ? `<div class="panel section" style="margin-bottom:12px"><p>Dự án này chưa có bảng ai nói câu nào, nói với ai
        (làm từ bản cũ của app), nên xưng hô có thể lệch. Bấm <b>AI đoán ai nói câu nào</b> rồi dịch lại.</p>
        <div class="form-foot"><button class="btn dark" id="adRoles">AI đoán ai nói câu nào và dịch lại</button></div></div>` : ""}
      ${roles ? `<h3>Nhân vật</h3>
        <div class="ad-chars">${chars.map((c, i) => `<div class="ad-row"><b>${esc(c.name)}</b>
          <input type="text" data-cwho="${i}" value="${esc(c.who)}" placeholder="giới tính, vai trò, tuổi" aria-label="Mô tả ${esc(c.name)}"></div>`).join("")}
          <div class="ad-row"><input type="text" id="adNew" placeholder="Thêm nhân vật (tên)" aria-label="Tên nhân vật mới">
            <button class="btn" id="adAdd" type="button">Thêm</button></div></div>` : ""}
      <h3 style="margin-top:14px">Xưng hô từng cặp</h3>
      <p class="muted">Ô trống = để AI tự chọn.</p>
      <div class="ad-pairs">${sh.address.map((a, i) => `<div class="ad-row"><span>${esc(label(a.from))} → ${esc(label(a.to))}</span>
        <label>xưng <input type="text" data-self="${i}" value="${esc(a.self)}" size="8"></label>
        <label>gọi <input type="text" data-other="${i}" value="${esc(a.other)}" size="8"></label></div>`).join("") || `<p class="muted">Chưa có cặp nào.</p>`}</div>
      ${roles ? `<h3 style="margin-top:14px">Ai nói câu nào</h3>
        <p class="muted">App tự chốt theo giọng nói và nội dung, thường không cần sửa. Thấy sai thì đổi người nói hoặc người nghe, cặp mới sẽ tự thêm vào bảng xưng hô.</p>
        <div class="ad-lines">${sh.lines.map((l) => `<div class="ad-line">
          <span class="muted t">${fmtTime(l.start)}</span>
          <select data-lwho="${l.id}" aria-label="Người nói câu ${l.id}">${opts(l.who || "", false)}</select> →
          <select data-lto="${l.id}" aria-label="Nói với ai, câu ${l.id}">${opts(l.to || AUD, true)}</select>
          <span class="txt"><span>${esc(l.zh)}</span><span class="muted">${esc(l.vi)}</span></span></div>`).join("")}</div>` : ""}
      <div class="form-foot" style="margin-top:14px">
        <button class="btn" id="adSave" type="button">Lưu</button>
        <button class="btn dark" id="adRun" type="button">Lưu và dịch lại</button>
        ${roles ? `<button class="btn" id="adRedo" type="button">AI đoán lại từ đầu</button>` : ""}
        <span class="muted">Dịch lại sẽ thay các câu bạn đã sửa tay.</span></div>`;
      bind();
    };
    const collect = () => {
      $$("[data-cwho]", box).forEach((i) => (chars[+i.dataset.cwho].who = i.value.trim()));
      const body = {
        address: sh.address.map((a, i) => ({ ...a, self: $(`[data-self="${i}"]`, box).value.trim(), other: $(`[data-other="${i}"]`, box).value.trim() })),
      };
      if (roles) {
        body.characters = chars;
        body.lines = Object.fromEntries($$("[data-lwho]", box).map((s_) => [s_.dataset.lwho,
          { who: s_.value, to: $(`[data-lto="${s_.dataset.lwho}"]`, box).value }]));
      }
      return body;
    };
    const STEPS = ["translate", "tts", "sync", "subtitle", "mix", "render"];
    const retranslate = async (body, ask) => {
      if (!confirm(ask)) return;
      try {
        await api(`/jobs/${id}/sheet`, { method: "PUT", body });
        await api(`/jobs/${id}/run`, { body: { mode: "steps", steps: STEPS } });
        window.scrollTo({ top: 0 });
        await reloadJob();
      } catch (e) { toast(e.message, true); }
    };
    function bind() {
      const add = $("#adAdd", box);
      if (add) add.onclick = () => {
        const n = $("#adNew", box).value.trim();
        if (!n || names().includes(n)) return;
        collectInto(); chars.push({ name: n, who: "" }); draw();
      };
      $("#adSave", box).onclick = async () => {
        try { await api(`/jobs/${id}/sheet`, { method: "PUT", body: collect() }); toast("Đã lưu xưng hô"); renderAddress(); }
        catch (e) { toast(e.message, true); }
      };
      $("#adRun", box).onclick = () => retranslate(collect(), "Lưu xưng hô rồi dịch lại và xuất video mới? Các câu bạn đã sửa tay sẽ bị thay.");
      const redo = $("#adRedo", box) || $("#adRoles", box);
      if (redo) redo.onclick = () => retranslate({ redo_roles: true }, "Để AI đoán lại ai nói câu nào, chốt lại xưng hô, rồi dịch lại và xuất video mới?");
    }
    const collectInto = () => {                      // giữ chữ đang gõ khi vẽ lại (thêm nhân vật)
      const b = collect();
      sh.address = b.address;
      if (b.lines) sh.lines = sh.lines.map((l) => ({ ...l, ...(b.lines[l.id] || {}) }));
    };
    draw();
  }

  // ---------------- chi tiết kỹ thuật: nhật ký chia theo từng bước
  const STEP_NAME = { "1": "Lấy video", "2": "Tách giọng", "2b": "Dò phụ đề Trung", "3": "Nhận lời thoại", "3e": "Nguồn lời",
    "3c": "Đo ngữ điệu", "3d": "Giọng mẫu", "3b": "Bảng tên riêng", "4": "Dịch", "6": "Đọc tiếng Việt",
    "6b": "Kiểm tra đồng bộ", "5": "Phụ đề", "7": "Trộn âm", "8": "Xuất video", "9": "Tiêu đề, mô tả" };
  const BAD = /✖|Traceback|Error|Exception|LỖI|lỗi|^\s*!|failed|not found/i;

  function groupLog(lines) {
    const runs = [];                          // mỗi lần chạy (dòng "=====") → các bước
    let run = null, sec = null;
    const strip = (l) => l.replace(/^\d\d:\d\d:\d\d /, "");
    for (const raw of lines) {
      const l = strip(raw), time = (raw.match(/^(\d\d:\d\d:\d\d) /) || [])[1];
      if (l.startsWith("=====") || !run) {
        const head = l.replace(/=+/g, "").trim();
        const when = (head.match(/\d{4}-\d\d-\d\d (\d\d:\d\d)/) || [])[1] || "";
        const what = head.includes("--rebuild") ? "làm lại giọng + video"
          : (head.match(/--steps (\S+)/) || [])[1] ? `các bước: ${head.match(/--steps (\S+)/)[1].replaceAll(",", ", ")}`
          : (head.match(/--until (\S+)/) || [])[1] ? `tới bước ${head.match(/--until (\S+)/)[1]}` : "toàn bộ";
        run = { title: l.startsWith("=====") ? `lúc ${when} · ${what}` : "", info: [], secs: [] };
        runs.push(run); sec = null;
        if (l.startsWith("=====")) continue;
      }
      const m = l.match(/^\[(\w+)\]\s*(.*)/);
      if (m && STEP_NAME[m[1]]) { sec = { tag: m[1], name: STEP_NAME[m[1]], head: m[2], lines: [], start: time, bad: false, ok: false, dur: "" }; run.secs.push(sec); continue; }
      if (!sec) { run.info.push(l); continue; }
      const ok = l.match(/^✓ \w+ xong \(([\d.]+)s\)/);
      if (ok) { sec.ok = true; sec.dur = `${Math.round(+ok[1])}s`; continue; }
      if (BAD.test(l)) sec.bad = true;
      sec.lines.push((time ? time + "  " : "") + l);
    }
    return runs;
  }

  function renderLog(el_, lines, onlyBad) {
    const runs = groupLog(lines);
    if (!runs.length) { el_.innerHTML = `<p class="muted">Chưa có nhật ký.</p>`; return; }
    el_.innerHTML = runs.slice(-3).reverse().map((r, ri) => `
      <div class="logrun"><div class="logrun-head"><b>${ri === 0 ? "Lần chạy gần nhất" : "Lần chạy trước"}</b>
        <span class="muted">${esc(r.title)}</span></div>
        ${r.info.length ? `<pre class="log small">${esc(r.info.join("\n"))}</pre>` : ""}
        ${r.secs.map((x, i) => {
          const last = ri === 0 && i === r.secs.length - 1;
          const st = x.bad && !x.ok ? "err" : x.ok ? (x.bad ? "warn" : "ok") : (last ? "run" : "");
          const shown = onlyBad ? x.lines.filter((l) => BAD.test(l)) : x.lines;
          if (onlyBad && !shown.length) return "";
          return `<details class="logsec ${st}" ${st === "err" || (last && ri === 0) ? "open" : ""}>
            <summary><i></i><b>${esc(x.name)}</b><span class="muted">${esc(x.head)}</span>
              <span class="dur">${x.start ? x.start : ""}${x.dur ? " · " + x.dur : ""}</span></summary>
            <pre class="log">${esc(shown.join("\n")) || "(không có dòng nào)"}</pre></details>`;
        }).join("")}
      </div>`).join("");
  }

  function renderTech() {
    const box = $("#tab-tech", page);
    const o = S.job.options || {};
    const sync = S.job.sync;
    const times = S.job.task?.step_times || S.job.step_times || {};
    const slow = Object.entries(times).filter(([, v]) => v >= 1).sort((a, b) => b[1] - a[1]).slice(0, 4)
      .map(([k, v]) => `${STEP_NAME[k] || k} ${fmtTime(v)}`).join(", ");
    box.innerHTML = `<div class="panel section">
        <h3>Thông số</h3>
        <p class="muted">${o.mode === "subs" ? "" : `Giọng: ${esc(o.voice ? voiceName(o.voice) : (TTS_NAME[o.tts] || o.tts || "—"))}. `}Kiểu: ${(MODE_NAME[o.mode] || "Thuyết minh").toLowerCase()}.
          Phụ đề: ${o.burn_subs === false ? "không in" : "in vào video"}.
          ${o.video_kind === "meme" ? "Video meme. " : ""}Lời lấy từ: ${S.job.text_source === "screen" ? "chữ trên video" : S.job.text_source === "speech" ? "giọng nói" : ({ screen: "chữ trên video", speech: "giọng nói" }[o.text_from] || "tự động")}.
          ${sync ? `Đồng bộ: ${sync.ok}/${sync.parts} đoạn khớp.` : ""} Thư mục: jobs/${esc(id)}</p>
        ${slow ? `<p class="muted">Bước lâu nhất: ${esc(slow)}</p>` : ""}
      </div>
      <div class="log-tools"><h3>Nhật ký theo từng bước</h3>
        <label class="switch"><input type="checkbox" id="onlyBad">Chỉ hiện lỗi và cảnh báo</label>
        <button class="btn" id="copyLog">Sao chép</button>
        <a class="btn" href="/api/jobs/${id}/log/download">Tải file log</a></div>
      <div id="logview"><p class="muted">Đang tải nhật ký…</p></div>`;
    const view = $("#logview", box), only = $("#onlyBad", box);
    let fileLines = [];
    const draw = () => renderLog(view, fileLines, only.checked);
    only.onchange = draw;
    $("#copyLog", box).onclick = async () => {
      const r = await api(`/jobs/${id}/log`);
      try { await navigator.clipboard.writeText(r.text || ""); toast("Đã sao chép nhật ký"); } catch { toast("Không sao chép được, bấm Tải file log"); }
    };
    api(`/jobs/${id}/log`).then((r) => { fileLines = (r.text || "").split("\n").filter(Boolean); draw(); })
      .catch(() => (view.innerHTML = `<p class="muted">Không đọc được nhật ký.</p>`));
    S.redrawLog = () => api(`/jobs/${id}/log`).then((r) => { fileLines = (r.text || "").split("\n").filter(Boolean); draw(); });
  }

  // ---------------- tải & theo dõi
  async function reloadJob() {
    S.job = await api(`/jobs/${id}`);
    renderHead(); renderProgress();
    const t = S.job.task || (S.job.last_task ? { id: S.job.last_task } : null);
    if (t && (S.job.status === "running" || S.job.status === "queued")) watch(t.id);
  }

  let watching = null;
  function watch(taskId) {
    if (watching === taskId) return;
    watching = taskId;
    S.logLines = [];
    let gotLines = false;
    follow(taskId, {
      onState: (st) => {
        S.job.task = st; S.job.status = st.status;
        renderProgress();
        if (!gotLines && st.done_steps.includes("4")) { gotLines = true; loadSegments(); }
        if (st.done_steps.includes("1") && !S.video && !S.job.has_output) renderPlayer();
      },
      onLog: (lines) => {
        S.logLines.push(...lines);
        const tab = $("#tab-tech", page);
        if (tab && !tab.hidden && S.redrawLog && Date.now() - (S.lastLogDraw || 0) > 2000) {
          S.lastLogDraw = Date.now(); S.redrawLog();              // đọc lại run.log (có giờ) mỗi 2 giây
        }
      },
      onEnd: async () => {
        watching = null;
        S.job = await api(`/jobs/${id}`);
        const chain = store.get(`dd-chain-${id}`, null);
        if (chain && S.job.status === "done") {
          store.set(`dd-chain-${id}`, null);
          await api(`/jobs/${id}/run`, { body: { mode: chain } });
          return reloadJob();
        }
        if (S.job.status === "done") { toast("Xong! Video tiếng Việt đã sẵn sàng."); S.view = "vi"; }
        renderHead(); renderProgress(); renderPlayer(); loadSegments(); loadStatus();
      },
    });
  }

  renderHead(); renderProgress(); renderPlayer(); await loadSegments();
  if (job.task) watch(job.task.id);
  else if (job.last_task) {        // xem lại nhật ký lần chạy gần nhất
    fetch(`/api/tasks/${job.last_task}`).then((r) => r.ok && follow(job.last_task, { onLog: (l) => S.logLines.push(...l) }));
  }
}

// ================================================================== THÀNH PHẦN
// ================================================================== PROMPT AI
const SRC_LABEL = { default: "Mặc định", custom: "Đã sửa", project: "Riêng dự án này" };
const VAR_HELP = {
  style: "Văn phong đã chọn", notes: "Ghi chú riêng của video", rules: "Quy tắc chia vế (prompt dùng chung)",
  van_noi: "Quy tắc văn nói (prompt dùng chung)", sheet: "Bộ quy ước: ai là ai, xưng hô từng cặp (sheet.json)",
  terms: "Bảng tên riêng", context: "Đoạn trước đó (đã dịch)", items: "Dữ liệu các câu (JSON)", transcript: "Toàn bộ lời thoại",
  name: "Tên video", script: "Lời thoại tiếng Việt",
};

async function viewPrompts(main, jobId) {
  document.title = "Prompt AI · Douyin Dub";
  const jobs = await api("/jobs");
  let scope = jobId || "";                     // "" = dùng chung mọi dự án
  let data = null, cur = null;
  const page = el(`<div class="page">
    <div class="page-head"><div><h1>Prompt AI</h1>
      <p class="lead">Sửa cách AI dịch, soát và viết tiêu đề. Phần bắt AI trả đúng định dạng được app tự thêm vào cuối, bạn không cần viết.</p></div></div>
    <div class="scope">
      <label class="field inline">Áp dụng cho
        <select id="scope"><option value="">Mọi dự án</option>
          ${jobs.map((j) => `<option value="${j.id}" ${j.id === scope ? "selected" : ""}>Chỉ dự án: ${esc(j.name.slice(0, 40))}</option>`).join("")}</select></label>
      <label class="field inline">Xem trước với dữ liệu
        <select id="pv">${jobs.map((j) => `<option value="${j.id}">${esc(j.name.slice(0, 40))}</option>`).join("") || `<option value="">(chưa có dự án)</option>`}</select></label>
    </div>
    <div class="pgrid">
      <div class="plist" id="plist" role="tablist" aria-label="Danh sách prompt"></div>
      <section class="panel peditor" id="ped"></section>
    </div>
    <section class="panel section" id="styles"></section>
  </div>`);
  main.append(page);

  async function load(keep) {
    data = await api(`/prompts${scope ? `?job=${scope}` : ""}`);
    renderList();
    open(keep || cur?.name || data.prompts[0].name);
    renderStyles();
  }

  function renderList() {
    $("#plist", page).innerHTML = data.prompts.map((p) => `
      <button class="pitem ${cur?.name === p.name ? "on" : ""}" role="tab" data-name="${p.name}" aria-selected="${cur?.name === p.name}">
        <b>${esc(p.title)}</b><span>${esc(p.desc)}</span>
        <em class="src ${p.source}">${SRC_LABEL[p.source]}${p.ai ? ` · AI ${p.ai}` : ""}</em></button>`).join("");
    $$(".pitem", page).forEach((b) => (b.onclick = () => open(b.dataset.name)));
  }

  function open(name) {
    cur = data.prompts.find((p) => p.name === name);
    renderList();
    const ed = $("#ped", page);
    ed.innerHTML = `
      <div class="ped-head"><div><h2>${esc(cur.title)}</h2><p class="muted">${esc(cur.desc)}</p></div>
        <span class="src ${cur.source}">${SRC_LABEL[cur.source]}</span></div>
      ${cur.vars.length ? `<div class="chips" aria-label="Chèn biến">${cur.vars.map((v) =>
        `<button class="chip" data-v="${v}" title="${esc(VAR_HELP[v] || v)}">{{${v}}}</button>`).join("")}
        <span class="muted small">Bấm để chèn. Biến được thay bằng dữ liệu thật khi chạy.</span></div>` : ""}
      <textarea id="ptext" spellcheck="false" aria-label="Nội dung prompt">${esc(cur.text)}</textarea>
      ${cur.format ? `<p class="fmt"><b>App tự thêm cuối prompt:</b> <code>${esc(cur.format)}</code></p>` : ""}
      <div class="form-foot">
        <button class="btn dark" id="save">Lưu${scope ? " cho dự án này" : ""}</button>
        <button class="btn" id="prev">Xem trước</button>
        ${cur.source !== "default" ? `<button class="btn ghost danger" id="reset">${cur.source === "project" ? "Bỏ bản riêng dự án" : "Khôi phục mặc định"}</button>` : ""}
        <span class="muted" id="pstate"></span></div>
      <details class="more" id="pvbox"><summary>Prompt gửi cho AI</summary><pre class="log" id="pvtext"></pre></details>`;
    const ta = $("#ptext", ed);
    $$(".chip", ed).forEach((c) => (c.onclick = () => {
      const ins = `{{${c.dataset.v}}}`, a = ta.selectionStart;
      ta.setRangeText(ins, a, ta.selectionEnd, "end"); ta.focus(); dirty();
    }));
    const dirty = () => ($("#pstate", ed).textContent = ta.value.trim() === cur.text.trim() ? "" : "Chưa lưu");
    ta.oninput = dirty;
    $("#save", ed).onclick = async () => {
      await api(`/prompts/${cur.name}`, { method: "PUT", body: { text: ta.value, job: scope || null } });
      toast(scope ? "Đã lưu cho dự án này. Bấm Chạy lại bước Dịch để áp dụng." : "Đã lưu. Áp dụng cho các lần dịch tiếp theo.");
      load(cur.name);
    };
    $("#prev", ed).onclick = async () => {
      const r = await api(`/prompts/${cur.name}/preview`, { method: "POST", body: { text: ta.value, job: $("#pv", page).value || null } });
      $("#pvtext", ed).textContent = r.text; $("#pvbox", ed).open = true;
      $("#pstate", ed).textContent = `${r.chars.toLocaleString("vi")} ký tự`;
    };
    const rs = $("#reset", ed);
    if (rs) rs.onclick = async () => {
      if (!confirm("Bỏ bản đã sửa và dùng lại prompt mặc định?")) return;
      await api(`/prompts/${cur.name}${scope ? `?job=${scope}` : ""}`, { method: "DELETE" });
      toast("Đã khôi phục"); load(cur.name);
    };
  }

  function renderStyles() {
    const box = $("#styles", page), st = data.styles;
    box.innerHTML = `<h2>Văn phong</h2>
      <p>Chọn khi thêm video. Nội dung văn phong được chèn vào chỗ <code>{{style}}</code> của các prompt.</p>
      <div class="styles">${Object.entries(st).map(([k, v]) => `
        <div class="style-row"><input type="text" value="${esc(v.name)}" data-k="${k}" data-f="name" aria-label="Tên văn phong">
          <textarea rows="2" data-k="${k}" data-f="text" aria-label="Mô tả văn phong ${esc(v.name)}">${esc(v.text)}</textarea></div>`).join("")}
        <div class="style-row new"><input type="text" placeholder="Tên văn phong mới" data-k="__new" data-f="name" aria-label="Tên văn phong mới">
          <textarea rows="2" placeholder="Mô tả cho AI, vd: giọng kể chuyện ma, chậm rãi, rùng rợn…" data-k="__new" data-f="text" aria-label="Mô tả văn phong mới"></textarea></div>
      </div>
      <div class="form-foot"><button class="btn dark" id="saveStyles">Lưu văn phong</button></div>`;
    $("#saveStyles", box).onclick = async () => {
      const out = {};
      $$("[data-k]", box).forEach((n) => {
        let k = n.dataset.k;
        if (k === "__new") { const nm = $('[data-k="__new"][data-f="name"]', box).value.trim(); if (!nm) return;
          k = nm.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/gi, "d").toLowerCase().replace(/\W+/g, "_"); }
        out[k] = out[k] || {}; out[k][n.dataset.f] = n.value;
      });
      await api("/styles", { method: "PUT", body: out });
      toast("Đã lưu văn phong"); load(cur?.name);
    };
  }

  $("#scope", page).onchange = (e) => { scope = e.target.value; if (scope) $("#pv", page).value = scope; load(cur?.name); };
  if (scope) $("#pv", page).value = scope;
  await load();
}

async function viewAddons(main) {
  document.title = "Thành phần · Douyin Dub";
  const st = await loadStatus();
  const a = st.addons;
  const row = (key, name, desc, meta, installed, extra = "") => `
    <div class="addon" data-key="${key}">
      <div><h3>${name} ${installed === true ? '<span class="badge ok">Đã có</span>' : installed === false ? '<span class="badge">Chưa có</span>' : ""}</h3>
        <p>${desc}</p>${meta ? `<span class="meta">${meta}</span>` : ""}</div>
      <div class="act">${extra}<button class="btn ${installed ? "" : "dark"}" data-install="${key}">${installed ? "Cài lại" : "Cài"}</button></div>
    </div>`;
  const page = el(`<div class="page">
    <div class="page-head"><div><h1>Thành phần</h1><p class="lead">Phần mềm cài thêm khi cần. Bản cơ bản đã đủ để dịch với giọng có sẵn.</p></div>
      <button class="btn" data-install="check">Kiểm tra máy</button></div>
    <div class="addons">
      ${row("models", "Model nhận dạng và tách giọng", "Tải trước để lần dịch đầu tiên không phải chờ tải.", "Khoảng 2 GB", null).replace('data-install="models">Cài', 'data-install="models">Tải')}
      ${row("claude_code", "Claude Code", "Để dịch bằng gói Claude Pro hoặc Max của bạn, không cần API key. Cài xong cần đăng nhập 1 lần.",
        "Mở PowerShell, gõ claude để đăng nhập", a.claude_code)}
      ${row("codex", "Codex CLI (ChatGPT)", "Dùng gói ChatGPT của bạn (kể cả Go) để dịch, soát và viết tiêu đề — AI mặc định của app. Cài xong cần đăng nhập 1 lần.",
        "Mở PowerShell, gõ codex login", a.codex)}
      ${row("seedvc", "Seed-VC", "Đổi giọng đọc thành giọng của chính người trong video. Chạy trên GPU, không tốn phí.", "Khoảng 5 GB, cần GPU từ 6 GB", a.seedvc)}
      ${row("vieneu", "VieNeu", "Clone giọng tiếng Việt từ giọng mẫu. Một lựa chọn khác cho giọng giống người gốc.", "Khoảng 1 GB", a.vieneu)}
      ${row("ollama", "Ollama", "Dịch bằng AI chạy ngay trên máy bạn, không cần API key, không tốn phí.",
        a.ollama ? `Đang chạy. Model: ${a.ollama_models.join(", ") || "chưa có"}` : "Cài xong mở ứng dụng Ollama", a.ollama,
        `<select id="omodel" aria-label="Model dịch"><option value="qwen2.5:7b">qwen2.5:7b (GPU 8 GB)</option><option value="qwen2.5:14b" selected>qwen2.5:14b (GPU 12 GB)</option><option value="qwen2.5:32b">qwen2.5:32b (GPU 24 GB)</option></select>
         <button class="btn" data-install="ollama_model" ${a.ollama ? "" : "disabled"}>Tải model</button>`)}
      ${row("ytdlp", "Trình tải video", "Cập nhật khi tải từ link Douyin hoặc Bilibili bị lỗi. Các trang này hay đổi cách chặn.", "", null).replace('data-install="ytdlp">Cài', 'data-install="ytdlp">Cập nhật')}
    </div>
    <div id="checkLog"></div>
  </div>`);
  main.append(page);

  $$("[data-install]", page).forEach((b) => (b.onclick = async () => {
    const key = b.dataset.install;
    const body = key === "ollama_model" ? { model: $("#omodel", page).value } : {};
    b.disabled = true;
    const host = key === "check" ? $("#checkLog", page) : b.closest(".addon");
    let pre = $(".log", host);
    if (!pre) { pre = el(`<pre class="log" aria-live="polite"></pre>`); if (key === "check") pre.style.marginTop = "18px"; host.append(pre); }
    pre.textContent = "";
    try {
      const r = await api(`/addons/${key}`, { body });
      follow(r.task, {
        onLog: (lines) => { pre.textContent += lines.join("\n") + "\n"; pre.scrollTop = pre.scrollHeight; },
        onEnd: async () => {
          b.disabled = false;
          const s = await api(`/tasks/${r.task}`);
          toast(s.status === "done" ? `${s.title}: xong` : `${s.title}: có lỗi, xem nhật ký`, s.status !== "done");
          if (key !== "check" && s.status === "done") { runCleanups(); main.innerHTML = ""; viewAddons(main); }
        },
      });
    } catch (e) { b.disabled = false; toast(e.message, true); }
  }));
}

// ================================================================== CÀI ĐẶT
async function viewSettings(main) {
  document.title = "Cài đặt · Douyin Dub";
  const s = await api("/settings");
  const prov = s.LLM_PROVIDER || "anthropic";
  const keyField = (k, label, help) => `<label class="field">${label}<span class="help">${help}</span>
      <div class="key-row"><input type="password" name="${k}" autocomplete="off" placeholder="${s[k].set ? `Đã lưu (${esc(s[k].hint)}). Nhập để thay` : "Dán key vào đây"}">
      <button type="button" class="btn" data-reveal="${k}">Hiện</button></div></label>`;
  const page = el(`<div class="page"><div class="page-head"><h1>Cài đặt</h1></div>
    <form class="form" id="f">
      <section class="panel section"><h2>Dịch lời thoại</h2><p>AI dùng để dịch và soát bản dịch.</p>
        <div class="choice-grid">
          <label class="choice"><input type="radio" name="LLM_PROVIDER" value="codex" ${prov === "codex" ? "checked" : ""}><b>ChatGPT (Go/Plus)</b><span>Dùng gói ChatGPT qua Codex CLI, không cần API key</span></label>
          <label class="choice"><input type="radio" name="LLM_PROVIDER" value="claude_code" ${prov === "claude_code" ? "checked" : ""}><b>Claude Pro / Max</b><span>Dùng gói Claude bạn đang trả, không cần API key</span></label>
          <label class="choice"><input type="radio" name="LLM_PROVIDER" value="anthropic" ${prov === "anthropic" ? "checked" : ""}><b>Claude API</b><span>Trả theo lượng dùng, cần API key</span></label>
          <label class="choice"><input type="radio" name="LLM_PROVIDER" value="openai" ${prov === "openai" ? "checked" : ""}><b>GPT</b><span>Cần API key OpenAI</span></label>
          <label class="choice"><input type="radio" name="LLM_PROVIDER" value="ollama" ${prov === "ollama" ? "checked" : ""}><b>Ollama</b><span>Miễn phí, chạy trên máy bạn</span></label>
        </div>
        <div data-for="claude_code" class="group">
          <p class="muted">Dịch qua Claude Code, đi kèm gói Pro. Tính vào hạn mức của gói (giới hạn theo 5 giờ và theo tuần), một video vài phút chỉ dùng vài lượt.</p>
          <ol class="muted" style="margin:0;padding-left:20px;display:grid;gap:4px">
            <li>Vào mục <a href="#/addons">Thành phần</a>, bấm Cài ở dòng Claude Code.</li>
            <li>Mở PowerShell, gõ <b>claude</b> rồi Enter, chọn đăng nhập bằng tài khoản Claude của bạn.</li>
            <li>Quay lại đây bấm Kiểm tra kết nối.</li>
          </ol>
          <div class="form-foot"><button type="button" class="btn" id="ccCheck">Kiểm tra kết nối</button><span class="muted" id="ccState"></span></div>
        </div>
        <div data-for="codex" class="group">
          <p class="muted">Dịch, soát bản dịch, viết lại câu cho khớp thời gian và tiêu đề đều qua ChatGPT, tính vào hạn mức gói ChatGPT của bạn.
            Hết hạn mức thì app tự chuyển sang Claude Code nếu máy có.</p>
          <ol class="muted" style="margin:0;padding-left:20px;display:grid;gap:4px">
            <li>Vào mục <a href="#/addons">Thành phần</a>, bấm Cài ở dòng Codex CLI.</li>
            <li>Mở PowerShell, gõ <b>codex login</b> rồi Enter, chọn Sign in with ChatGPT.</li>
            <li>Quay lại đây bấm Kiểm tra kết nối (mất tới 1–2 phút).</li>
          </ol>
          <label class="field">Model ChatGPT<span class="help">Để trống để dùng model mặc định của Codex.</span>
            <input type="text" name="CODEX_MODEL" value="${esc(s.CODEX_MODEL || "")}"></label>
          <div class="form-foot"><button type="button" class="btn" id="cxCheck">Kiểm tra kết nối</button><span class="muted" id="cxState"></span></div>
        </div>
        <div data-for="anthropic">${keyField("ANTHROPIC_API_KEY", "API key Claude", "Lấy ở console.anthropic.com, mục API Keys.")}</div>
        <div data-for="openai">${keyField("OPENAI_API_KEY", "API key OpenAI", "Lấy ở platform.openai.com, mục API keys.")}</div>
        <div data-for="ollama"><label class="field">Model Ollama<span class="help">Tải model ở mục Thành phần.</span>
          <input type="text" name="OLLAMA_MODEL" value="${esc(s.OLLAMA_MODEL || "qwen2.5:14b")}"></label></div>
        <label class="field" data-for="anthropic openai claude_code">Tên model<span class="help">Để trống để dùng model mặc định.</span>
          <input type="text" name="LLM_MODEL" value="${esc(s.LLM_MODEL || "")}"></label>
      </section>
      <section class="panel section"><h2>AI phụ</h2><p>Làm việc nhẹ: viết tiêu đề, mô tả, hashtag. Việc quan trọng (dịch, soát, đồng bộ) vẫn dùng AI chính ở trên.</p>
        <div class="choice-grid">
          <label class="choice"><input type="radio" name="LLM_LIGHT_PROVIDER" value="" ${!s.LLM_LIGHT_PROVIDER ? "checked" : ""}><b>Dùng AI chính</b><span>Không tách riêng</span></label>
          <label class="choice"><input type="radio" name="LLM_LIGHT_PROVIDER" value="codex" ${s.LLM_LIGHT_PROVIDER === "codex" ? "checked" : ""}><b>ChatGPT (Go/Plus)</b><span>Qua Codex CLI, không cần API key</span></label>
          <label class="choice"><input type="radio" name="LLM_LIGHT_PROVIDER" value="ollama" ${s.LLM_LIGHT_PROVIDER === "ollama" ? "checked" : ""}><b>Ollama</b><span>Chạy trên máy, miễn phí</span></label>
        </div>
        <p class="muted">AI phụ lỗi hoặc hết hạn mức thì app tự chuyển sang AI chính.</p>
        <div class="form-foot"><button type="button" class="btn" id="lightCheck">Kiểm tra AI phụ</button><span class="muted" id="lightState"></span></div>
      </section>
      <section class="panel section"><h2>Giọng ElevenLabs</h2><p>Chỉ cần khi chọn giọng ElevenLabs.</p>
        ${keyField("ELEVENLABS_API_KEY", "API key ElevenLabs", "Lấy ở elevenlabs.io, mục Developers.")}
      </section>
      <section class="panel section" id="tg"><h2>Thông báo Telegram</h2><p>Nhắn bạn khi video xử lý xong hoặc bị lỗi, kèm video nếu dưới 50MB.</p>
        <ol class="muted" style="margin:0;padding-left:20px;display:grid;gap:4px">
          <li>Trên Telegram, nhắn <b>@BotFather</b> lệnh <b>/newbot</b>, đặt tên, copy token nó gửi.</li>
          <li>Dán token vào ô dưới, bấm Kết nối.</li>
          <li>Mở bot vừa tạo, bấm <b>Start</b>, rồi bấm Kết nối lần nữa.</li>
        </ol>
        ${keyField("TELEGRAM_BOT_TOKEN", "Token bot", "Dạng 123456789:AAH... lấy từ @BotFather.")}
        <label class="field">Proxy<span class="help">Mạng VNPT, Viettel đang chặn Telegram. Bật VPN cho cả máy, hoặc nhập proxy, ví dụ socks5://127.0.0.1:1080 hoặc http://127.0.0.1:7890.</span>
          <input type="text" name="TELEGRAM_PROXY" value="${esc(s.TELEGRAM_PROXY || "")}" placeholder="Để trống nếu đã bật VPN"></label>
        <label class="switch"><input type="checkbox" id="tgVideo" ${s.TELEGRAM_SEND_VIDEO !== "0" ? "checked" : ""}>Gửi kèm video thành phẩm</label>
        <label class="switch"><input type="checkbox" id="tgOn" ${s.TELEGRAM_ENABLED !== "0" ? "checked" : ""}>Bật thông báo</label>
        <label class="switch"><input type="checkbox" id="tgCmd" ${s.TELEGRAM_COMMANDS !== "0" ? "checked" : ""}>Nhận lệnh từ Telegram (gửi link/video, chọn bước, gõ /help trong bot)</label>
        <div class="form-foot"><button type="button" class="btn" id="tgConnect">Kết nối</button>
          <button type="button" class="btn" id="tgTest" ${s.TELEGRAM_CHAT_ID ? "" : "disabled"}>Gửi thử</button>
          <span class="muted" id="tgState">${s.TELEGRAM_CHAT_ID ? "Đã kết nối." : ""}</span></div>
      </section>
      <section class="panel section" id="dlck"><h2>Tải video Douyin</h2>
        <p>App tự tải link Douyin, thường không cần gì thêm. Nếu vẫn báo không tải được, dán cookie Douyin vào đây: dùng cho mọi link, kể cả link gửi qua Telegram.</p>
        <ol class="muted" style="margin:0;padding-left:20px;display:grid;gap:4px">
          <li>Trên Chrome/Edge, cài extension <b>Get cookies.txt LOCALLY</b>.</li>
          <li>Mở <b>douyin.com</b>, đợi trang tải xong (đăng nhập càng tốt, không bắt buộc).</li>
          <li>Bấm biểu tượng extension → <b>Export</b> (định dạng Netscape), rồi chọn file đó ở dưới hoặc mở file, copy hết dán vào ô.</li>
        </ol>
        <p class="muted" id="ckState">Đang kiểm tra…</p>
        <label class="field">Cookie<span class="help">Nội dung file cookies.txt, hoặc chuỗi cookie dạng ten=gia_tri; ten2=gia_tri2. Cookie chỉ lưu trên máy này.</span>
          <textarea id="ckText" rows="4" placeholder="# Netscape HTTP Cookie File&#10;.douyin.com	TRUE	/	FALSE	…"></textarea></label>
        <div class="form-foot"><label class="btn">Chọn file cookies.txt<input type="file" id="ckFile" accept=".txt,text/plain" hidden></label>
          <button type="button" class="btn" id="ckSave">Lưu cookie</button>
          <button type="button" class="btn" id="ckDel">Xoá cookie</button></div>
      </section>
      <section class="panel section" id="profiles"><h2>Hồ sơ cấu hình</h2>
        <p>Mỗi kênh đăng (TikTok / YouTube / Facebook) 1 bộ tuỳ chọn: video meme hay thường, lồng tiếng / thuyết minh / chỉ phụ đề,
          giọng, văn phong, ghi chú cho AI. Tạo bằng cách mở bảng <b>Dịch video</b>, chọn tuỳ chọn rồi bấm <b>Lưu thành hồ sơ</b>.
          Dùng: chọn hồ sơ khi dịch; gửi Telegram <code>link @tên-hồ-sơ</code>; hoặc gắn cho kênh Douyin đang theo dõi bên dưới.
          Video làm theo hồ sơ nào thì tin chờ duyệt ghi rõ “Đăng lên: …” và được xếp vào thư mục riêng của hồ sơ đó.</p>
        <div id="pList" class="muted">Đang tải…</div>
      </section>
      <section class="panel section" id="watch"><h2>Theo dõi kênh Douyin</h2>
        <p>Dán link trang cá nhân của kênh. App định kỳ mở trang kênh (bằng Edge/Chrome trên máy, chạy ẩn); kênh đăng video mới là
          app tự lấy link và chạy với tuỳ chọn của video gần nhất, xong thì báo Telegram để duyệt như thường. Lần đầu chỉ ghi nhớ
          các video đang có, không làm lại cả kênh. Máy phải đang mở app thì mới kiểm tra được.</p>
        <div id="wList" class="muted">Đang tải…</div>
        <div class="form-foot" style="flex-wrap:wrap">
          <input type="text" id="wUrl" placeholder="https://www.douyin.com/user/… hoặc link chia sẻ kênh" style="flex:1;min-width:260px">
          <button type="button" class="btn" id="wAdd">Theo dõi</button>
          <button type="button" class="btn" id="wCheck">Kiểm tra ngay</button></div>
        <div style="display:flex;gap:12px;flex-wrap:wrap">
          <label class="field">Kiểm tra mỗi<select name="WATCH_HOURS">
            ${["1", "3", "6", "12", "24"].map((h) => `<option value="${h}" ${(s.WATCH_HOURS || "6") === h ? "selected" : ""}>${h} tiếng</option>`).join("")}</select></label>
          <label class="field">Tối đa video mới mỗi lần<select name="WATCH_MAX_NEW">
            ${["1", "3", "5", "10"].map((h) => `<option value="${h}" ${(s.WATCH_MAX_NEW || "3") === h ? "selected" : ""}>${h}</option>`).join("")}</select></label>
          <label class="field">Tự động<select name="WATCH_ENABLED">
            <option value="1" ${s.WATCH_ENABLED !== "0" ? "selected" : ""}>Bật</option>
            <option value="0" ${s.WATCH_ENABLED === "0" ? "selected" : ""}>Tạm tắt</option></select></label></div>
      </section>
      <section class="panel section"><h2>Phụ đề</h2>
        <label class="field">Cỡ chữ phụ đề Việt<span class="help">So với chữ Trung gốc trên video. Câu Việt dài gần gấp đôi nên mặc định nhỏ hơn.
          Đổi xong: mở dự án → <b>Khác</b> → <b>Xuất lại video</b> (không phải dịch lại).</span>
          <select name="SUB_SCALE">
          ${[["0.65", "Nhỏ"], ["0.8", "Vừa (mặc định)"], ["0.9", "Hơi to"], ["1.0", "Bằng chữ Trung gốc"]].map(([v, n]) =>
            `<option value="${v}" ${(s.SUB_SCALE || "0.8") === v || (!["0.65", "0.8", "0.9", "1.0"].includes(s.SUB_SCALE || "0.8") && v === "0.8") ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="field">Chữ ngoài dải phụ đề<span class="help">Video có phụ đề lời thoại: mặc định chỉ dịch chữ trong dải phụ đề
          (bỏ biển hiệu, nhãn hàng, chữ trên áo…); chữ ngoài dải khớp với tiếng nói vẫn được giữ. Bật nếu video có thêm tiêu đề / chú thích chèn ở chỗ khác.</span>
          <select name="SCREEN_EXTRA_TEXT">
            <option value="0" ${s.SCREEN_EXTRA_TEXT !== "1" ? "selected" : ""}>Chỉ lấy phụ đề lời thoại (mặc định)</option>
            <option value="1" ${s.SCREEN_EXTRA_TEXT === "1" ? "selected" : ""}>Lấy cả chữ chèn ở chỗ khác</option></select></label>
        <label class="field">Che chữ Trung trong video meme<span class="help">Ô trắng: nền trắng bó sát chữ Trung, chữ Việt đen (dễ đọc,
          gọn). Làm mờ: kiểu cũ. Đổi xong: <b>Khác</b> → <b>Xuất lại video</b>.</span>
          <select name="MEME_COVER">
            <option value="box" ${(s.MEME_COVER || "box") !== "blur" ? "selected" : ""}>Ô trắng, chữ đen (mặc định)</option>
            <option value="blur" ${s.MEME_COVER === "blur" ? "selected" : ""}>Làm mờ, chữ màu như gốc</option></select></label>
      </section>
      <section class="panel section" id="pubdir"><h2>Video đã duyệt</h2>
        <p>Bấm <b>Duyệt</b> (trên web hoặc Telegram) là app chép video + tiêu đề, mô tả, hashtag vào thư mục này.
          Muốn lấy trên điện thoại: cài <b>Google Drive cho máy tính</b> (Drive for desktop), đăng nhập, rồi chọn 1 thư mục trong
          Google Drive (thường là <code>G:\\My Drive\\…</code>). Drive tự tải lên, điện thoại mở app Google Drive là thấy video bản gốc.</p>
        <label class="field">Thư mục<span class="help">Để trống = thư mục <code>publish_queue</code> trong thư mục app.</span>
          <input type="text" name="PUBLISH_DIR" value="${esc(s.PUBLISH_DIR || "")}" placeholder="G:\\My Drive\\Video da duyet"></label>
        <div class="form-foot" style="flex-wrap:wrap"><button type="button" class="btn" id="pdFind">Tìm Google Drive trên máy</button>
          <button type="button" class="btn" id="pdTest">Kiểm tra thư mục</button><span class="muted" id="pdOut"></span></div>
        <label class="field">Khung video (ảnh PNG)<span class="help">Khi bấm <b>Duyệt</b>, video được đặt vào chỗ <b>trong suốt</b> của ảnh khung
          rồi mới chép vào thư mục trên (mất thêm 1-3 phút, chạy nền). Để trống = không khung. Video khác tỷ lệ chỗ trống (vd video ngang
          trong khung dọc) thì phần dư được lấp bằng chính video làm mờ.</span>
          <input type="text" name="FRAME_IMAGE" value="${esc(s.FRAME_IMAGE || "")}" placeholder="D:\\MyChinese\\khung.png"></label>
        <label class="field">Tiêu đề in trên khung<span class="help">Khung có sẵn chữ tiêu đề mẫu phía trên video → app xoá chữ đó và
          viết <b>tiêu đề của từng video</b> vào đúng chỗ (giữ màu từng dòng, tự co chữ). Chữ phía dưới video (vd "TẬP 01") giữ nguyên.</span>
          <select name="FRAME_TITLE">
            <option value="1" ${(s.FRAME_TITLE || "1") !== "0" ? "selected" : ""}>Thay bằng tiêu đề của video</option>
            <option value="0" ${s.FRAME_TITLE === "0" ? "selected" : ""}>Giữ nguyên chữ trên khung</option></select></label>
        <div class="form-foot" style="flex-wrap:wrap"><button type="button" class="btn" id="frTest">Kiểm tra khung</button>
          <span class="muted" id="frOut"></span></div>
        <img id="frImg" alt="" hidden style="max-width:240px;border-radius:8px;margin-top:8px">
      </section>
      <section class="panel section"><h2>Thiết bị</h2>
        <label class="field">Chạy model trên<select name="DEVICE">
          <option value="" ${!s.DEVICE ? "selected" : ""}>Tự chọn (GPU nếu có)</option>
          <option value="cpu" ${s.DEVICE === "cpu" ? "selected" : ""}>CPU (chậm, dùng khi GPU báo hết bộ nhớ)</option></select></label>
      </section>
      <div class="form-foot"><button class="btn primary" type="submit">Lưu cài đặt</button><span class="muted" id="saved"></span></div>
    </form></div>`);
  main.append(page);
  const f = $("#f", page);
  const showFor = () => {
    const v = $("input[name=LLM_PROVIDER]:checked", f).value;
    $$("[data-for]", f).forEach((n) => (n.hidden = !n.dataset.for.split(" ").includes(v)));
  };
  $$("input[name=LLM_PROVIDER]", f).forEach((r) => (r.onchange = showFor));
  showFor();
  $$("[data-reveal]", f).forEach((b) => (b.onclick = () => {
    const i = $(`input[name=${b.dataset.reveal}]`, f);
    i.type = i.type === "password" ? "text" : "password";
    b.textContent = i.type === "password" ? "Hiện" : "Ẩn";
  }));
  const pdIn = $("input[name=PUBLISH_DIR]", f), pdOut = $("#pdOut", f);
  const frIn = $("input[name=FRAME_IMAGE]", f), frOut = $("#frOut", f), frImg = $("#frImg", f);
  $("#frTest", f).onclick = async () => {
    const p = frIn.value.trim().replace(/^"|"$/g, "");
    frIn.value = p;
    frImg.hidden = true;
    if (!p) { frOut.textContent = "Chưa nhập đường dẫn ảnh khung."; return; }
    try {
      const r = await api(`/frame_info?path=${encodeURIComponent(p)}`);
      if (!r.ok) { frOut.textContent = "✖ " + r.error; return; }
      frOut.textContent = `✓ Khung ${r.W}×${r.H}, chỗ đặt video ${r.w}×${r.h} (ô xám trong ảnh)${r.title_lines ? `, tiêu đề mẫu ${r.title_lines} dòng sẽ được thay (ảnh dưới là tiêu đề ví dụ)` : ""}. Nhớ bấm Lưu cài đặt.`;
      frImg.src = `/api/frame_preview?path=${encodeURIComponent(p)}&title=${$("select[name=FRAME_TITLE]", f).value}&t=${Date.now()}`;
      frImg.hidden = false;
    } catch (e) { frOut.textContent = "✖ " + e.message; }
  };
  const pdSay = (t, ok) => { pdOut.textContent = t; pdOut.style.color = ok == null ? "" : ok ? "var(--ok)" : "var(--err)"; };
  $("#pdFind", f).onclick = async () => {
    try {
      const r = await api("/publish_dir");
      if (!r.drive.length) return pdSay("Chưa thấy Google Drive. Cài Google Drive cho máy tính, đăng nhập, rồi bấm lại.", false);
      pdIn.value = r.drive[0].replace(/[\\/]+$/, "") + (r.drive[0].includes("\\") ? "\\" : "/") + "Video da duyet";
      pdSay(`Tìm thấy ${r.drive[0]}. Bấm Lưu cài đặt (thư mục con sẽ tự tạo khi duyệt video đầu tiên).`, true);
    } catch (e) { pdSay(e.message, false); }
  };
  $("#pdTest", f).onclick = async () => {
    const v = pdIn.value.trim();
    if (!v) return pdSay("Đang dùng thư mục publish_queue trong thư mục app.", null);
    try {
      const r = await api("/publish_dir?path=" + encodeURIComponent(v));
      if (r.exists) return pdSay("Dùng được.", true);
      const parent = v.replace(/[\\/][^\\/]+[\\/]?$/, "");
      const p = parent && parent !== v ? await api("/publish_dir?path=" + encodeURIComponent(parent)) : { exists: false };
      pdSay(p.exists ? "Thư mục chưa có, sẽ tự tạo khi duyệt video đầu tiên." : "Không thấy thư mục này. Google Drive đã mở chưa?", p.exists);
    } catch (e) { pdSay(e.message, false); }
  };
  const cx = $("#cxCheck", f);
  if (cx) cx.onclick = async () => {
    const out = $("#cxState", f);
    cx.disabled = true; out.textContent = "Đang thử gọi ChatGPT…"; out.style.color = "";
    try {
      await api("/settings", { method: "PUT", body: { LLM_PROVIDER: "codex", CODEX_MODEL: $("input[name=CODEX_MODEL]", f).value } });
      const r = await api("/llm/check", { method: "POST" });
      out.textContent = r.ready ? "Kết nối được. Đã lưu." : r.hint;
      out.style.color = r.ready ? "var(--ok)" : "var(--err)";
      loadStatus();
    } catch (err) { out.textContent = err.message; }
    cx.disabled = false;
  };
  const cc = $("#ccCheck", f);
  if (cc) cc.onclick = async () => {
    const out = $("#ccState", f);
    cc.disabled = true; out.textContent = "Đang thử gọi Claude…";
    try {
      await api("/settings", { method: "PUT", body: { LLM_PROVIDER: "claude_code" } });
      const r = await api("/llm/check", { method: "POST" });
      out.textContent = r.ready ? "Kết nối được. Đã lưu." : r.hint;
      out.style.color = r.ready ? "var(--ok)" : "var(--err)";
      loadStatus();
    } catch (err) { out.textContent = err.message; }
    cc.disabled = false;
  };
  const tgOut = (msg, ok) => { const o = $("#tgState", f); o.textContent = msg; o.style.color = ok ? "var(--ok)" : "var(--err)"; };
  const ckShow = (c) => {
    $("#ckState", f).textContent = !c.set ? "Chưa có cookie. Vẫn tải được phần lớn video Douyin."
      : `Đã lưu ${c.count} cookie${c.kind === "netscape" ? (c.douyin ? " (có cookie douyin.com)" : " — KHÔNG có cookie douyin.com, xuất lại khi đang mở douyin.com") : ""}`
        + (c.updated ? `, cập nhật ${new Date(c.updated * 1000).toLocaleString("vi-VN")}.` : ".");
    $("#ckDel", f).disabled = !c.set;
  };
  api("/cookies").then(ckShow).catch(() => ($("#ckState", f).textContent = ""));
  $("#ckFile", f).onchange = async (ev) => {
    const file = ev.target.files[0];
    if (file) $("#ckText", f).value = await file.text();
  };
  $("#ckSave", f).onclick = async () => {
    try {
      ckShow(await api("/cookies", { method: "PUT", body: { text: $("#ckText", f).value } }));
      $("#ckText", f).value = "";
      toast("Đã lưu cookie Douyin");
    } catch (err) { toast(err.message, true); }
  };
  $("#ckDel", f).onclick = async () => {
    ckShow(await api("/cookies", { method: "DELETE" }));
    toast("Đã xoá cookie");
  };
  const ago = (t) => {
    if (!t) return "chưa";
    const m = Math.round((Date.now() / 1000 - t) / 60);
    return m < 90 ? `${m} phút trước` : m < 2880 ? `${Math.round(m / 60)} giờ trước` : `${Math.round(m / 1440)} ngày trước`;
  };
  const wShow = (w) => {
    const box = $("#wList", f);
    $("#wCheck", f).disabled = w.checking || !w.channels.length;
    $("#wCheck", f).textContent = w.checking ? "Đang kiểm tra…" : "Kiểm tra ngay";
    if (!w.channels.length) { box.textContent = "Chưa theo dõi kênh nào."; return; }
    box.classList.remove("muted");
    box.innerHTML = `<ul style="list-style:none;margin:0;padding:0;display:grid;gap:8px">${w.channels.map((c) => `
      <li style="display:flex;gap:10px;align-items:center;justify-content:space-between">
        <div><a href="${esc(c.url)}" target="_blank" rel="noopener"><b>${esc(c.name || c.sec_uid.slice(0, 18) + "…")}</b></a>
          <div class="muted" style="font-size:.9em">${c.error ? `<span style="color:var(--err)">${esc(c.error)}</span>`
            : !c.started ? "Đang ghi nhớ video hiện có…" : `${c.count} video · kiểm tra ${ago(c.last_check)}`
              + (c.last_new ? ` · video mới gần nhất ${ago(c.last_new)}` : "")}</div></div>
        <div style="display:flex;gap:6px;align-items:center">
          <select data-kind="${esc(c.sec_uid)}" aria-label="Video mới của kênh làm theo">
            <option value="normal" ${!c.profile && c.kind !== "meme" ? "selected" : ""}>Video thường</option>
            <option value="meme" ${!c.profile && c.kind === "meme" ? "selected" : ""}>Video meme</option>
            ${(w.profiles || []).map((n) => `<option value="p:${esc(n)}" ${c.profile === n ? "selected" : ""}>Hồ sơ: ${esc(n)}</option>`).join("")}</select>
          <button type="button" class="btn" data-unwatch="${esc(c.sec_uid)}">Bỏ</button></div></li>`).join("")}</ul>`;
    $$("[data-kind]", box).forEach((s) => (s.onchange = async () => {
      const prof = s.value.startsWith("p:") ? s.value.slice(2) : "";
      const body = prof ? { profile: prof } : { profile: "", kind: s.value };
      try { wShow(await api(`/watch/${encodeURIComponent(s.dataset.kind)}`, { method: "PATCH", body }));
        toast(prof ? `Video mới của kênh này làm theo hồ sơ “${prof}”`
          : s.value === "meme" ? "Video mới của kênh này sẽ làm kiểu meme" : "Video mới của kênh này sẽ làm kiểu thường"); }
      catch (e) { toast(e.message); }
    }));
    $$("[data-unwatch]", box).forEach((b) => (b.onclick = async () => {
      if (!confirm("Bỏ theo dõi kênh này?")) return;
      wShow(await api(`/watch/${encodeURIComponent(b.dataset.unwatch)}`, { method: "DELETE" }));
    }));
    if (w.checking) setTimeout(() => api("/watch").then(wShow).catch(() => {}), 5000);
  };
  api("/watch").then(wShow).catch(() => ($("#wList", f).textContent = ""));
  const pShow = (ps) => {
    const box = $("#pList", f);
    if (!ps.length) { box.textContent = "Chưa có hồ sơ nào."; return; }
    box.classList.remove("muted");
    box.innerHTML = `<ul style="list-style:none;margin:0;padding:0;display:grid;gap:8px">${ps.map((p) => `
      <li style="display:flex;gap:10px;align-items:center;justify-content:space-between">
        <div><b>${esc(p.name)}</b><div class="muted" style="font-size:.9em">${esc(p.summary)}</div></div>
        <button type="button" class="btn" data-pdel="${esc(p.name)}">Xoá</button></li>`).join("")}</ul>`;
    $$("[data-pdel]", box).forEach((b) => (b.onclick = async () => {
      if (!confirm(`Xoá hồ sơ “${b.dataset.pdel}”? Kênh đang gắn hồ sơ này sẽ về kiểu video của kênh.`)) return;
      pShow(await api(`/profiles/${encodeURIComponent(b.dataset.pdel)}`, { method: "DELETE" }));
      api("/watch").then(wShow).catch(() => {});
    }));
  };
  api("/profiles").then(pShow).catch(() => ($("#pList", f).textContent = ""));
  $("#wAdd", f).onclick = async (ev) => {
    const b = ev.currentTarget, url = $("#wUrl", f).value.trim();
    if (!url) return toast("Dán link trang cá nhân của kênh", true);
    b.disabled = true;
    try {
      wShow(await api("/watch", { method: "POST", body: { url } }));
      $("#wUrl", f).value = "";
      toast("Đã thêm kênh. App đang ghi nhớ các video hiện có.");
    } catch (err) { toast(err.message, true); }
    b.disabled = false;
  };
  $("#wCheck", f).onclick = async () => {
    try { wShow(await api("/watch/check", { method: "POST" })); toast("Đang kiểm tra các kênh…"); }
    catch (err) { toast(err.message, true); }
  };
  $("#tgConnect", f).onclick = async (ev) => {
    const b = ev.currentTarget; b.disabled = true; tgOut("Đang kết nối…", true);
    try {
      const r = await api("/telegram/connect", { method: "POST",
        body: { token: $("input[name=TELEGRAM_BOT_TOKEN]", f).value, proxy: $("input[name=TELEGRAM_PROXY]", f).value } });
      if (!r.ok) tgOut(r.error, false);
      else if (!r.chat) tgOut(`Token đúng (@${r.bot}). Giờ mở t.me/${r.bot}, bấm Start rồi bấm Kết nối lần nữa.`, true);
      else { tgOut(`Đã kết nối @${r.bot}${r.chat.name ? ` với ${r.chat.name}` : ""}.`, true); $("#tgTest", f).disabled = false; }
    } catch (err) { tgOut(err.message, false); }
    b.disabled = false;
  };
  $("#tgTest", f).onclick = async (ev) => {
    const b = ev.currentTarget; b.disabled = true;
    try { const r = await api("/telegram/test", { method: "POST", body: {} }); tgOut(r.ok ? "Đã gửi. Xem Telegram nhé." : r.error, r.ok); }
    catch (err) { tgOut(err.message, false); }
    b.disabled = false;
  };
  $("#lightCheck", f).onclick = async (ev) => {
    const b = ev.currentTarget, o = $("#lightState", f); b.disabled = true; o.textContent = "Đang kiểm tra… (lưu cài đặt trước)";
    try {
      await api("/settings", { method: "PUT", body: { LLM_LIGHT_PROVIDER: $("input[name=LLM_LIGHT_PROVIDER]:checked", f).value } });
      const r = await api("/llm/light-check", { method: "POST" });
      o.textContent = r.ready ? "Sẵn sàng." : r.hint; o.style.color = r.ready ? "var(--ok)" : "var(--err)";
    } catch (err) { o.textContent = err.message; o.style.color = "var(--err)"; }
    b.disabled = false;
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(f));
    body.TELEGRAM_SEND_VIDEO = $("#tgVideo", f).checked ? "1" : "0";
    body.TELEGRAM_ENABLED = $("#tgOn", f).checked ? "1" : "0";
    body.TELEGRAM_COMMANDS = $("#tgCmd", f).checked ? "1" : "0";
    try {
      const r = await api("/settings", { method: "PUT", body });
      toast(r.llm.ready ? "Đã lưu cài đặt" : `Đã lưu. ${r.llm.hint}`, !r.llm.ready);
      $$("input[type=password]", f).forEach((i) => (i.value = ""));
      await loadStatus();
      runCleanups(); main.innerHTML = ""; viewSettings(main);
    } catch (err) { toast(err.message, true); }
  };
}

// ------------------------------------------------------------------ khởi động
loadStatus();
setInterval(loadStatus, 15000);
router();
