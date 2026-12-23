/* Douyin Dub — Thư viện giọng đọc: danh mục, nghe thử, ô chọn giọng. */
"use strict";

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
