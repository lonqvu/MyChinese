/* Douyin Dub — Trang Dự án: danh sách dự án, thêm video / dán link. */
"use strict";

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
        <input type="text" inputmode="url" autocomplete="off" id="url" placeholder="Dán link Douyin, Bilibili, YouTube (dán cả đoạn chia sẻ cũng được)" aria-label="Link video">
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
    const raw = $("#url", page).value.trim();
    // dán cả đoạn chia sẻ Douyin ("7.43 复制打开抖音… https://v.douyin.com/xxx/ …") → lấy riêng link
    const m = raw.match(/https?:\/\/[^\s，,。【】\u3000-\u9fff\uff00-\uffef]+/) || raw.match(/(?:[\w-]+\.)+(?:douyin|iesdouyin|bilibili|b23|youtube|youtu)\.(?:com|tv|be)\/[^\s，,。【】\u3000-\u9fff\uff00-\uffef]*/i);
    if (!m) return toast("Không thấy link trong chữ vừa dán. Dán link Douyin / Bilibili / YouTube.", true);
    const u = /^https?:\/\//.test(m[0]) ? m[0] : "https://" + m[0];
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
          <span class="job-meta">${[j.duration ? fmtTime(j.duration) : "", j.lines ? `${j.lines} câu` : "", j.speakers > 1 ? `${j.speakers} người nói` : ""].filter(Boolean).join(", ") || "&nbsp;"}</span>
          ${j.framing && j.framing.busy ? `<span class="job-src framing-mini">⏳ ${j.framing.phase === "cho_drive" ? "Chờ Google Drive" : j.framing.phase === "chep" ? "Đang chép vào thư mục đăng" : `Đang ghép khung ${j.framing.pct || 0}%`}</span>`
            : j.framing && j.framing.ok === false ? `<span class="job-src framing-mini err">⚠ Ghép khung lỗi</span>` : ""}
          ${j.publish_dir ? `<span class="job-src job-pub" role="link" tabindex="0" data-job="${esc(j.id)}" title="${esc(j.publish_dir)} — bấm để mở thư mục">📁 Đã lưu: ${esc(j.publish_dir.split(/[\\/]/).filter(Boolean).pop())}</span>` : ""}
          ${j.source_url ? `<span class="job-src" role="link" tabindex="0" data-href="${esc(j.source_url)}" title="Mở video gốc">🔗 ${esc(j.source_url.replace(/^https?:\/\/(www\.)?/, ""))}</span>` : ""}</span>
        <span class="job-status">${(STATUS_BADGE[j.status] || STATUS_BADGE.idle)(j)}
          ${j.status === "failed" && j.error ? `<span class="job-err" title="${esc(j.error)}">${esc(j.error)}</span>` : ""}</span>
        <span class="job-meta">${j.sync ? (j.sync.review ? `${j.sync.review} chỗ cần xem` : "Khớp hết") : "—"}</span>
        <span class="job-meta">${ago(j.created)}</span>
      </a>`).join("")}</div>`;
    $$(".job-pub", box).forEach((s) => {
      const go = async (e) => {
        e.preventDefault(); e.stopPropagation();
        try { await api(`/jobs/${s.dataset.job}/open_published`, { method: "POST" }); } catch (err) { toast(err.message, true); }
      };
      s.onclick = go;
      s.onkeydown = (e) => { if (e.key === "Enter") go(e); };
    });
    $$(".job-src:not(.job-pub)", box).forEach((s) => {
      const go = (e) => { e.preventDefault(); e.stopPropagation(); window.open(s.dataset.href, "_blank", "noopener"); };
      s.onclick = go;
      s.onkeydown = (e) => { if (e.key === "Enter") go(e); };
    });
    return jobs.some((j) => j.status === "running" || j.status === "queued" || (j.framing && j.framing.busy));
  }
  const busy = await renderJobs();
  const timer = setInterval(async () => { if (await renderJobs() === false) {} }, busy ? 2500 : 8000);
  onCleanup(() => clearInterval(timer));
}
