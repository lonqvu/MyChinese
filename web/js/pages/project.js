/* Douyin Dub — Trang 1 dự án: tiến độ, video, lời thoại (sửa, đồng bộ), người nói, xưng hô, nhật ký. */
"use strict";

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
  onCleanup(() => clearTimeout(S.framingTimer));

  // ---------------- đầu trang
  function renderHead() {
    const j = S.job;
    const o = j.options || {};
    $("#sub", page).textContent = [j.duration ? fmtTime(j.duration) : "", o.mode === "subs" ? "" : o.voice ? voiceName(o.voice) : (TTS_NAME[o.tts] || ""), MODE_NAME[o.mode] || "Thuyết minh"]
      .filter(Boolean).join(", ");
    let src = $("#srcLink", page);
    if (j.source_url && !src) {
      src = el(`<p class="job-src-line" id="srcLink"></p>`);
      $("#sub", page).after(src);
    }
    if (src) src.innerHTML = j.source_url ? `Link gốc: <a href="${esc(j.source_url)}" target="_blank" rel="noopener">${esc(j.source_url)}</a>`
      + (j.source_title ? ` <span class="muted">— ${esc(j.source_title)}</span>` : "") : "";
    const pk = j.package;                                  // nội dung đăng chuẩn SEO (bước Viết tiêu đề, mô tả, hashtag)
    let seo = $("#seoBox", page);
    if (pk && !seo) {
      seo = el(`<details class="seo-box" id="seoBox"></details>`);
      ($("#srcLink", page) || $("#sub", page)).after(seo);
    }
    if (seo && pk) {
      const postTitle = pk.seo_title || pk.title || "";
      const text = [postTitle, "", pk.description || "", "", (pk.hashtags || []).join(" ")].join("\n").trim();
      const open = seo.open;
      seo.innerHTML = `<summary>Nội dung đăng (SEO): <b>${esc(postTitle)}</b></summary>
        <div class="seo-body">
          ${pk.title && pk.title !== postTitle ? `<div><span class="muted">Chữ trên khung:</span> ${esc(pk.title)}</div>` : ""}
          <div><span class="muted">Mô tả:</span> ${esc(pk.description || "")}</div>
          <div class="seo-tags">${esc((pk.hashtags || []).join(" "))}</div>
          ${(pk.keywords || []).length ? `<div><span class="muted">Từ khoá:</span> ${esc(pk.keywords.join(", "))}</div>` : ""}
          <button class="btn ghost sm" id="copySeo">Chép tiêu đề + mô tả + hashtag</button>
        </div>`;
      seo.open = open;
      $("#copySeo", seo).onclick = async () => {
        try { await navigator.clipboard.writeText(text); toast("Đã chép, dán vào ô đăng video"); }
        catch (e) { prompt("Chép đoạn này:", text); }
      };
    }
    let pub = $("#pubLink", page);
    if (j.publish_dir && !pub) {
      pub = el(`<p class="job-src-line" id="pubLink"></p>`);
      ($("#srcLink", page) || $("#sub", page)).after(pub);
    }
    if (pub) {
      const fr = j.framing;
      const PH = { cho: "Chuẩn bị ghép khung…", ghep: "Đang ghép khung", chep: "Đang chép vào thư mục đăng…",
        cho_drive: "Chờ Google Drive (chưa thấy thư mục đăng) — mở Drive rồi mở lại app" };
      const frLine = !fr ? "" : fr.busy
        ? `<div class="framing-bar"><span>⏳ ${PH[fr.phase] || "Đang ghép khung"}${fr.phase === "ghep" ? ` ${fr.pct || 0}%` : ""}
            ${fr.resumed ? " (lần trước bị ngắt, đang làm lại)" : ""}</span><i style="width:${fr.phase === "chep" ? 100 : fr.pct || 0}%"></i></div>`
        : fr.ok ? `<div class="framing-ok">✓ Đã ghép khung và lưu xong</div>`
          : `<div class="framing-err">⚠ Ghép khung lỗi, đã để video không khung: ${esc(fr.error || "")}</div>`;
      pub.innerHTML = j.publish_dir ? frLine + `Đã lưu: <code>${esc(j.publish_video || j.publish_dir)}</code>
        <button class="btn ghost sm" id="openPub">Mở thư mục</button>
        ${j.publish_web ? `<a class="btn ghost sm" href="${esc(j.publish_web)}" target="_blank" rel="noopener">Mở trên Google Drive</a>` : ""}` : "";
      const b = $("#openPub", pub);
      if (b) b.onclick = async () => { try { await api(`/jobs/${id}/open_published`, { method: "POST" }); } catch (e) { toast(e.message, true); } };
      clearTimeout(S.framingTimer);
      if (fr && fr.busy) S.framingTimer = setTimeout(async () => {   // theo dõi tiến trình ghép khung
        try { S.job = await api(`/jobs/${id}`); renderHead(); } catch (e) { /* thử lại lần sau */ }
      }, 2000);
    }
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
          if (!confirm(`Duyệt video này để đăng?\n\nTiêu đề trên khung: ${j.package?.title || j.name}${j.package?.seo_title ? `\nTiêu đề đăng: ${j.package.seo_title}` : ""}`)) return;
          const r = await api(`/jobs/${id}/approve`, { method: "POST" });
          toast(r.where || "Đã duyệt");
          S.job = await api(`/jobs/${id}`); renderHead();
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
        toast("Đang lấy tiêu đề gốc và lưu lại… (có thể mất 1 phút)");
        try {
          const r = await api(`/jobs/${id}/publish`, { method: "POST" });
          toast(r.where || "Đã lưu");
          S.job = await api(`/jobs/${id}`); renderHead();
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
    if (S.badOutput && src === "input.mp4") box.insertAdjacentHTML("afterbegin",
      `<div class="player-note">Bản tiếng Việt không phát được (file hỏng?) — bấm <b>Khác → Xuất lại video</b> để app xuất lại. Đang hiện bản gốc.</div>`);
    S.video = $("video", box);
    S.video.addEventListener("loadedmetadata", () => { if (t) S.video.currentTime = t; }, { once: true });
    S.video.addEventListener("error", async () => {
      S.video = null;
      if (src === "output.mp4") {                 // bản tiếng Việt không phát được → thử bản gốc, báo rõ
        S.view = "orig"; S.badOutput = true; renderPlayer(); return;
      }
      const hasFile = await fetch(`/api/jobs/${id}/file/${src}`, { method: "HEAD" }).then((r) => r.ok).catch(() => false);
      box.innerHTML = `<div class="player-empty">${hasFile
        ? "Video không phát được trong trình duyệt (file hỏng, hoặc định dạng trình duyệt không đọc được, vd H.265). Bấm Tải video để mở bằng trình xem trên máy."
        : "Video gốc sẽ hiện sau bước Chuẩn bị"}</div>`;
    });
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
    if (s.check) {
      const label = { translate: "Bản dịch cần xem", restored: "Câu thêm lại, chưa dịch" }[s.check_kind] || "Không nghe thấy ai nói";
      return { label, cls: "review", title: s.check };
    }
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
          <div class="zh-line" lang="zh">${s.ocr ? `${esc(s.ocr)} <span class="zh-fixed" title="Phụ đề trên hình là bản chính để dịch; lời máy nghe được chỉ để so">(nghe được: ${esc(s.zh)})</span>` : esc(s.zh)}${s.zh_screen ? ` <span class="zh-fixed" title="${esc("Máy đã sửa chữ đọc trên hình: " + (s.zh_fix || ""))}">(trên hình: <s>${esc(s.zh_screen)}</s>)</span>` : ""}</div>
          <textarea class="vi-line" rows="1" lang="vi" aria-label="Câu tiếng Việt lúc ${fmtTime(s.start)}">${esc(S.edits[s.id] ?? s.vi)}</textarea>
          <div class="sync">${lane(s)}<span class="sync-label ${si.cls}"${si.title ? ` title="${esc(si.title)}"` : ""}>${si.label}</span>
            ${s.parts.some((p) => p.wav) ? `<button class="play" data-play="${s.id}" aria-label="Nghe giọng Việt câu này">${ICON.play}</button>` : ""}</div>
        </div>`;
      }).join("")}</div>
      <div id="savebar"></div>
      <div id="dropped"></div>`;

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
    loadDropped();
  }

  // ---------------- chữ các lớp lọc đã bỏ (logo, biển hiệu, chữ lặp…): xem lại, bấm Thêm lại nếu bỏ nhầm
  async function loadDropped() {
    const box = $("#dropped", page);
    if (!box) return;
    let items = [];
    try { items = await api(`/jobs/${id}/dropped`); } catch { items = []; }
    if (!items.length) { box.innerHTML = ""; return; }
    box.innerHTML = `<details class="dropped"><summary>Chữ đã bỏ: ${items.length} dòng (máy cho là chữ của cảnh, logo nên không dịch)</summary>
      <p class="hint">Bỏ nhầm câu thoại thật thì bấm Thêm lại, rồi gõ bản dịch hoặc bấm Làm lại video để AI dịch.</p>
      <div class="lines">${items.map((it) => `<div class="line dropped-line">
        <div class="t"><button data-seek="${it.start}" aria-label="Phát từ ${fmtTime(it.start)}">${fmtTime(it.start)}</button></div>
        <div class="zh-line" lang="zh">${esc(it.zh)}</div>
        <div class="hint">${esc(it.why)}</div>
        <div><button class="btn ghost" data-restore="${it.k}">Thêm lại</button></div></div>`).join("")}</div></details>`;
    $$("[data-seek]", box).forEach((b) => (b.onclick = () => {
      if (!S.video) return;
      S.video.currentTime = Number(b.dataset.seek); S.video.play();
    }));
    $$("[data-restore]", box).forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/jobs/${id}/dropped/${b.dataset.restore}/restore`, { method: "POST" });
        toast("Đã thêm lại câu này vào lời thoại");
        await loadSegments();
      } catch (err) { b.disabled = false; toast(err.message, true); }
    }));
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
    const restored = S.segs.filter((x) => x.check_kind === "restored" && S.edits[x.id] === undefined).length;
    if (!n && !restored) { box.innerHTML = ""; return; }
    const msg = [n ? `<b>${n} câu đã sửa.</b>` : "", restored ? `<b>${restored} câu thêm lại chưa dịch</b> (AI dịch khi làm lại video).` : ""].join(" ");
    box.innerHTML = `<div class="savebar"><span>${msg} Lưu để đọc lại các câu này và xuất video mới.</span>
      <span>${n ? `<button class="btn ghost" id="discard">Bỏ sửa</button> ` : ""}<button class="btn primary" id="saveRebuild">${n ? "Lưu và làm lại video" : "Làm lại video"}</button></span></div>`;
    if ($("#discard", box)) $("#discard", box).onclick = () => { S.edits = {}; renderLines(); };
    $("#saveRebuild", box).onclick = async (e) => {
      e.target.disabled = true;
      try {
        if (Object.keys(S.edits).length) await api(`/jobs/${id}/segments`, { method: "PUT", body: S.edits });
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
        if (S.job.status === "done") { toast("Xong! Video tiếng Việt đã sẵn sàng."); S.view = "vi"; S.badOutput = false; }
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
