/* Douyin Dub — Trang Prompt AI: sửa prompt, văn phong, xem trước. */
"use strict";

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
