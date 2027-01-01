/* Douyin Dub — Trang Cài đặt: AI, giọng, phụ đề, Telegram, đăng video, theo dõi kênh… */
"use strict";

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
        <label class="field">Link Google Drive của thư mục này (không bắt buộc)<span class="help">Mở thư mục trên trang Google Drive,
          chép link trên thanh địa chỉ (dạng <code>https://drive.google.com/drive/folders/…</code>) dán vào đây → dự án đã duyệt có nút
          <b>Mở trên Google Drive</b> (cả trên điện thoại qua Telegram). Video nằm trong thư mục con tên <code>Video_ngày_giờ</code>.</span>
          <input type="text" name="PUBLISH_DIR_URL" value="${esc(s.PUBLISH_DIR_URL || "")}" placeholder="https://drive.google.com/drive/folders/…"></label>
        <div class="form-foot" style="flex-wrap:wrap"><button type="button" class="btn" id="pdFind">Tìm Google Drive trên máy</button>
          <button type="button" class="btn" id="pdTest">Kiểm tra thư mục</button><span class="muted" id="pdOut"></span></div>
        <label class="field">Khung video (ảnh PNG)<span class="help">Khi bấm <b>Duyệt</b>, video được đặt vào chỗ <b>trong suốt</b> của ảnh khung
          rồi mới chép vào thư mục trên (mất thêm 1-3 phút, chạy nền). Khung không có chỗ trong suốt (giữa là 1 màu trơn, vd
          màu trắng) thì app tự làm vùng đó trong suốt. Để trống = không khung. Phần ô còn hở (vd video ngang trong khung dọc)
          được lấp bằng chính video làm mờ.</span>
          <input type="text" name="FRAME_IMAGE" value="${esc(s.FRAME_IMAGE || "")}" placeholder="D:\\MyChinese\\khung.png"></label>
        <label class="field">Cỡ video trong khung<select name="FRAME_FIT">
            <option value="full" ${(s.FRAME_FIT || "full") !== "fit" ? "selected" : ""}>Giữ cỡ gốc, video đè lên khung</option>
            <option value="fit" ${s.FRAME_FIT === "fit" ? "selected" : ""}>Thu nhỏ cho vừa ô trong khung</option></select></label>
        <label class="field">Hashtag của kênh<span class="help">Luôn thêm vào cuối hashtag của mọi video (các kênh lớn đều có
          1 hashtag riêng để người xem bấm vào xem hết video của kênh). Vd <code>#trungcuafilm</code>. Áp dụng cho video làm sau khi đổi.</span>
          <input type="text" name="POST_HASHTAGS" value="${esc(s.POST_HASHTAGS || "")}" placeholder="#trungcuafilm"></label>
        <label class="field">Logo bản quyền<span class="help">Gắn vào 1 góc <b>video</b> cùng lúc ghép khung (cần có ảnh khung ở trên).
          Để trống = <b>logo mèo "Trung Của Film" có sẵn</b>. Gõ <code>0</code> = không gắn logo. Muốn logo khác: dán đường dẫn ảnh PNG nền trong suốt.</span>
          <input type="text" name="LOGO_IMAGE" value="${esc(s.LOGO_IMAGE || "")}" placeholder="Trống = logo mèo có sẵn · 0 = tắt"></label>
        <label class="field">Góc đặt logo<select name="LOGO_POS">
            ${[["tr", "Trên phải"], ["tl", "Trên trái"], ["br", "Dưới phải (dễ đè phụ đề)"], ["bl", "Dưới trái (dễ đè phụ đề)"]]
              .map(([v, t]) => `<option value="${v}" ${(s.LOGO_POS || "tr") === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <label class="field">Cỡ logo<span class="help">% bề ngang video. Nhỏ (7–10%) thì ít che hình.</span><select name="LOGO_SIZE">
            ${["7", "8", "10", "12", "15", "18"].map((v) => `<option value="${v}" ${(s.LOGO_SIZE || "10") === v ? "selected" : ""}>${v}%</option>`).join("")}</select></label>
        <label class="field">Tiêu đề in trên khung<span class="help">Khung có sẵn chữ tiêu đề mẫu phía trên video → app xoá chữ đó và
          viết <b>tiêu đề của từng video</b> (dịch sát tiêu đề trên link Douyin gốc) vào đúng chỗ (giữ màu từng dòng, tự co chữ).</span>
          <select name="FRAME_TITLE">
            <option value="1" ${(s.FRAME_TITLE || "1") !== "0" ? "selected" : ""}>Thay bằng tiêu đề của video</option>
            <option value="0" ${s.FRAME_TITLE === "0" ? "selected" : ""}>Giữ nguyên chữ trên khung</option></select></label>
        <label class="field">Nhãn tập phía dưới video (vd "TẬP 01")<select name="FRAME_EPISODE">
            <option value="" ${(s.FRAME_EPISODE || "") !== "bo" ? "selected" : ""}>Giữ nguyên</option>
            <option value="bo" ${s.FRAME_EPISODE === "bo" ? "selected" : ""}>Bỏ (xoá cả ô nhãn và đường kẻ hai bên)</option></select></label>
        <label class="field">Tên kênh trên khung<span class="help">Khung có dòng tên kênh mẫu (vd "@kenhcuaban") → app thay bằng tên này,
          giữ màu và cỡ chữ. Để trống = giữ nguyên.</span>
          <input type="text" name="FRAME_CHANNEL" value="${esc(s.FRAME_CHANNEL || "")}" placeholder="@tenkenh"></label>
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
      frImg.src = `/api/frame_preview?path=${encodeURIComponent(p)}&title=${$("select[name=FRAME_TITLE]", f).value}&episode=${$("select[name=FRAME_EPISODE]", f).value}&channel=${encodeURIComponent($("input[name=FRAME_CHANNEL]", f).value)}&t=${Date.now()}`;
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
