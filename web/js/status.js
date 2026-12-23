/* Douyin Dub — Trạng thái máy ở thanh bên trái (AI, GPU, ổ đĩa), tên các bước xử lý. */
"use strict";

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
