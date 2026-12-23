/* Douyin Dub — Bảng tuỳ chọn khi thêm video (chế độ, giọng, văn phong, hồ sơ…). */
"use strict";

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
