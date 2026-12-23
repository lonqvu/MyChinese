/* Douyin Dub — Trang Thành phần: cài thêm Seed-VC, VieNeu, Codex, Claude Code… */
"use strict";

// ================================================================== THÀNH PHẦN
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
