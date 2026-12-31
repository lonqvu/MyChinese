"""Việc chạy nền: chạy pipeline cho 1 dự án (tiến độ, nhật ký, giải thích lỗi), hàng đợi GPU, trạng thái dự án."""
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from douyin_dub import addons as ins
from douyin_dub import notify
from douyin_dub import telegram_bot
from douyin_dub.web.common import env_values, HERE, IS_WIN, JOBS, make_thumb, read_json, write_json


# 13 bước kỹ thuật → 5 giai đoạn người dùng hiểu được
PHASES = [
    {"key": "prepare", "name": "Chuẩn bị", "steps": ["1", "2", "2b"]},
    {"key": "listen", "name": "Nghe", "steps": ["3", "3e", "3c", "3d"]},
    {"key": "translate", "name": "Dịch", "steps": ["3b", "4"]},
    {"key": "voice", "name": "Lồng tiếng", "steps": ["6", "6b"]},
    {"key": "export", "name": "Xuất video", "steps": ["5", "7", "8", "9"]},
]


STEP_LABEL = {"1": "Lấy video", "2": "Tách giọng khỏi nhạc nền", "2b": "Dò phụ đề Trung in sẵn",
              "3": "Nhận dạng lời thoại", "3e": "Chọn nguồn lời (giọng nói / chữ)", "3c": "Đo ngữ điệu", "3d": "Lấy giọng mẫu từng người",
              "3b": "Lập bảng tên riêng", "4": "Dịch sang tiếng Việt", "6": "Đọc tiếng Việt",
              "6b": "Kiểm tra đồng bộ", "5": "Tạo phụ đề", "7": "Trộn âm thanh", "8": "Xuất video",
              "9": "Viết tiêu đề, mô tả"}


STEP_PHASE = {s: p["key"] for p in PHASES for s in p["steps"]}


NAME_TAG = {"ingest": "1", "separate": "2", "hardsub": "2b", "asr": "3", "screen": "3e", "prosody": "3c", "voices": "3d",
            "terms": "3b", "translate": "4", "tts": "6", "sync": "6b", "subtitle": "5", "mix": "7",
            "render": "8", "package": "9"}


# thời gian tương đối mỗi bước (ước lượng trên máy có GPU) → quy ra % tổng
WEIGHT = {"1": 6, "2": 14, "2b": 5, "3": 12, "3e": 1, "3c": 4, "3d": 2, "3b": 5, "4": 16, "6": 14, "6b": 10,
          "5": 1, "7": 2, "8": 8, "9": 3}


GENERIC_PCT = re.compile(r"(?:^\[download\]\s+|\s)(\d{1,3}(?:\.\d)?)%")


# ================================================================== tác vụ chạy nền (pipeline + cài đặt)
GPU_LOCK = threading.Lock()          # mỗi lúc chỉ 1 video chạy để không tranh VRAM


TASKS: dict[str, "Task"] = {}


def learned_weights() -> dict[str, float]:
    """Thời gian trung vị mỗi bước (giây/phút video) qua các dự án đã chạy trên máy này.
    Bước chưa có số liệu dùng ước lượng WEIGHT, quy theo cùng thang đo."""
    import statistics
    per: dict[str, list[float]] = {}
    try:
        dirs = sorted((d for d in JOBS.iterdir() if (d / "state.json").exists()),
                      key=lambda d: d.stat().st_mtime, reverse=True)[:30]
    except FileNotFoundError:
        return dict(WEIGHT)
    for d in dirs:
        st = read_json(d / "state.json", {})
        mins = max((st.get("duration") or 60) / 60, 0.2)
        for tag, sec in (st.get("step_times") or {}).items():
            if sec >= 1:
                per.setdefault(tag, []).append(sec / mins)
    learned = {t: statistics.median(v) for t, v in per.items() if v}
    if not learned:
        return dict(WEIGHT)
    # quy đổi WEIGHT sang giây/phút theo tỉ lệ ở các bước đã có số liệu
    k = statistics.median(learned[t] / WEIGHT[t] for t in learned if t in WEIGHT) if any(t in WEIGHT for t in learned) else 1
    return {t: learned.get(t, WEIGHT[t] * k) for t in WEIGHT}


class Task:
    def __init__(self, kind: str, title: str, job_id: str | None = None):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.title, self.job_id = kind, title, job_id
        self.lines: list[str] = []
        self.status = "queued"               # queued | running | done | failed | stopped
        self.step = None
        self.done_steps: list[str] = []
        self.proc = None
        self.started = time.time()
        self.ended = None
        self.error = ""
        self.detail = ""                     # dòng output gần nhất (tiến độ tải model, ...)
        self.last_out = time.time()          # lúc có output gần nhất → phát hiện treo
        self.partial = False                 # chỉ chạy 1 phần các bước
        self.plan: list[str] = []            # các bước (tag) sẽ chạy lần này, từ dòng @@PLAN
        self.sub = 0.0                       # tiến độ trong bước hiện tại (0..1)
        self.step_started = None
        self.step_times: dict[str, float] = {}
        self.weights = learned_weights()     # tỉ trọng từng bước, học từ thời gian thật các lần trước
        TASKS[self.id] = self

    def log(self, line: str):
        self.lines.append(line)
        if len(self.lines) > 3000:
            self.lines = self.lines[-2000:]

    def percent(self) -> float:
        if self.status == "done":
            return 100.0
        w = self.weights
        plan = self.plan or [t for t in w]
        total = sum(w.get(t, 1) for t in plan) or 1
        done = sum(w.get(t, 1) for t in plan if t in self.done_steps and t != self.step)
        cur = w.get(self.step, 0) * self.sub if self.step in plan else 0
        return round(min(99.0, 100 * (done + cur) / total), 1)

    def eta(self) -> int | None:
        """Ước lượng giây còn lại = thời gian đã chạy × phần còn lại / phần đã xong (khi đã được ≥ 8%)."""
        p = self.percent()
        if self.status != "running" or p < 8:
            return None
        el = time.time() - self.started
        return int(el * (100 - p) / p)

    def state(self) -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.title, "job_id": self.job_id, "status": self.status,
                "step": self.step, "step_label": STEP_LABEL.get(self.step or "", ""),
                "phase": STEP_PHASE.get(self.step or ""), "done_steps": self.done_steps,
                "elapsed": round((self.ended or time.time()) - self.started), "error": self.error,
                "lines": len(self.lines), "detail": self.detail, "percent": self.percent(),
                "eta": self.eta(), "step_times": {k: round(v) for k, v in self.step_times.items()},
                "idle": round(time.time() - self.last_out) if self.status == "running" else 0}


def _kill(p):
    if p is None or p.poll() is not None:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception:
            p.kill()


PROGRESS = re.compile(r"\d+%\|")


NOISE = re.compile(r"Warning|warnings\.warn|^\s*(from|import) \w|\.py:\d+|^\s*[~^]+\s*$|Traceback|^\s+File \"")


def run_pipeline(task: Task, args: list[str]):
    """Chạy pipeline trong luồng nền, cập nhật bước hiện tại theo các dòng '[N] ...'."""
    d = JOBS / task.job_id
    task.partial = any(a in ("--until", "--only") for a in args) or (
        "--steps" in args and not args[args.index("--steps") + 1].endswith(("render", "package")))
    with GPU_LOCK:
        if task.status == "stopped":
            return
        task.status, task.started = "running", time.time()
        save_job_state(d, status="running", task=task.id)
        kw = dict(cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ins.env_with_dotenv(),
                  text=True, encoding="utf-8", errors="replace", bufsize=1)
        if not IS_WIN:
            kw["start_new_session"] = True
        task.proc = subprocess.Popen([sys.executable, "-m", "douyin_dub.pipeline", *args], **kw)
        logf = open(d / "run.log", "a", encoding="utf-8")
        logf.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  {' '.join(args[1:])}\n")
        for line in task.proc.stdout:
            line = line.rstrip()
            task.last_out = time.time()
            if line.startswith("@@P "):                     # tiến độ trong bước
                try:
                    task.sub = max(task.sub, float(line[4:]))
                except ValueError:
                    pass
                continue
            if line.startswith("@@PLAN "):
                task.plan = [NAME_TAG[n] for n in line[7:].split(",") if n in NAME_TAG]
                continue
            logf.write(f"{time.strftime('%H:%M:%S')} {line}\n")   # nhật ký có giờ để biết bước nào chậm
            logf.flush()
            if line.startswith(("  $ ", "$ ")) or not line.strip():
                continue
            m = re.match(r"^\[(\w+)\]", line)
            if m and m.group(1) in STEP_LABEL:
                if task.step and task.step not in task.done_steps:
                    task.done_steps.append(task.step)
                if task.step and task.step_started:
                    task.step_times[task.step] = time.time() - task.step_started
                task.step, task.step_started, task.sub = m.group(1), time.time(), 0.0
                task.detail = ""
            elif PROGRESS.search(line) or line.startswith("[download]"):   # thanh tqdm / yt-dlp
                g = GENERIC_PCT.search(line)
                if g:
                    task.sub = max(task.sub, min(0.95, float(g.group(1)) / 100))
                task.detail = line.strip()[:160]          # vd "Downloading model 45%|████"
            elif not NOISE.search(line):                   # cảnh báo thư viện không đưa lên dòng tiến độ
                task.detail = line.strip()[:160]
            if PROGRESS.search(line) and task.lines and PROGRESS.search(task.lines[-1]):
                task.lines[-1] = line            # thanh tiến độ (tqdm) → ghi đè thay vì thêm hàng nghìn dòng
            else:
                task.log(line)
        task.proc.wait()
        logf.close()
        task.ended = time.time()
        if task.step and task.step_started:
            task.step_times[task.step] = task.ended - task.step_started
        save_job_state(d, step_times={k: round(v, 1) for k, v in task.step_times.items()})
        if task.status == "stopped":
            save_job_state(d, status="stopped")
        elif task.proc.returncode == 0:
            if task.step and task.step not in task.done_steps:
                task.done_steps.append(task.step)
            task.status = "done"
            make_thumb(d)
            if task.partial:                     # chạy 1 phần (vd dừng sau bản dịch) → để trạng thái "đã dừng", bấm Chạy tiếp
                save_job_state(d, status="stopped", error="", error_detail="", paused_at=task.step)
            else:
                save_job_state(d, status="done", finished=time.time(), error="", error_detail="", paused_at=None)
        else:
            task.status = "failed"
            make_thumb(d)
            task.error = explain_error(task.lines, task.step)
            save_job_state(d, status="failed", error=task.error, failed_step=task.step,
                           error_detail=error_excerpt(task.lines))
    if task.status in ("done", "failed"):
        start_thread(telegram_job, task, d)


PORT = 7860


def telegram_job(task: "Task", d: Path):
    try:
        _telegram_job(task, d)
    except Exception as e:  # noqa: BLE001  — thông báo hỏng không được ảnh hưởng dự án
        task.log(f"[telegram] không gửi được: {type(e).__name__}: {e}")


def _telegram_job(task: "Task", d: Path):
    if task.partial and task.status == "done":
        return telegram_bot.paused(d, task)
    if task.status == "done" and (d / "output.mp4").exists():
        save_job_state(d, review="pending")             # video xong → chờ bạn duyệt rồi mới được đăng
        if telegram_bot.ask_approval(d, task):
            return
    job = job_summary(d)
    job["status"] = task.status
    job["failed_step_label"] = STEP_LABEL.get(task.step or "", "") if task.status == "failed" else ""
    notify.notify_job(env_values(), job, d / "output.mp4", (task.ended or time.time()) - task.started,
                      f"http://127.0.0.1:{PORT}/#/p/{d.name}", log=task.log)


def explain_ingest(text: str) -> str:
    """Lỗi bước Lấy video: nói rõ vì sao (lấy dòng lỗi thật của bộ tự tải + yt-dlp) và cách xử lý."""
    own = re.findall(r"tự tải Douyin (?:không được|lỗi lạ): (.+?) → thử yt-dlp", text)
    yt = [l.strip() for l in text.splitlines() if l.strip().startswith("ERROR:")]
    why = (f" Tự tải: {own[-1]}." if own else "") + (f" yt-dlp: {yt[-1][6:].strip()[:160]}" if yt else "")
    fix = "Tải video về máy rồi thả file vào app (chắc chắn được)."
    if re.search(r"Could not copy Chrome cookie database|Failed to decrypt|DPAPI|cookie database", text, re.I):
        head = "Không đọc được cookie của Chrome/Edge (trình duyệt đang mở, hoặc Chrome mã hoá cookie kiểu mới yt-dlp chưa đọc được)."
        fix = "Bỏ chọn cookie trình duyệt, dán cookie Douyin ở Cài đặt → Tải video Douyin; hoặc chọn Firefox. " + fix
    elif re.search(r"Fresh cookies|cookies (are|is) needed|--cookies", text, re.I):
        head = "Douyin đòi cookie mới được tải bằng yt-dlp."
        fix = "Vào Cài đặt → Tải video Douyin, dán cookie (có hướng dẫn ở đó) rồi bấm Chạy lại. " + fix
    elif re.search(r"bị xoá|riêng tư|404|not exist|Video unavailable|hết hạn", text, re.I):
        head = "Video đã bị xoá, để riêng tư, hoặc link đã hết hạn."
        fix = "Mở link trên điện thoại kiểm tra, lấy lại link chia sẻ mới. " + fix
    elif re.search(r"Unsupported URL", text):
        head = "Link này không phải link video mà app tải được."
    elif re.search(r"chặn IP|ConnectTimeout|ConnectionError|timed out|SSLError|ProxyError", text):
        head = "Không kết nối được tới Douyin (mạng chặn, hoặc VPN đang đổi IP sang nước ngoài bị Douyin chặn)."
        fix = "Thử tắt VPN rồi bấm Chạy lại. " + fix
    else:
        head = "Không tải được video từ link."
        fix = "Dán cookie Douyin ở Cài đặt → Tải video Douyin rồi bấm Chạy lại. " + fix
    return f"{head}{why}\n{fix}"


def explain_error(lines: list[str], step: str | None = None) -> str:
    """Rút lỗi thô thành 1 câu hướng dẫn sửa."""
    text = "\n".join(lines[-60:])
    if step in ("1", "ingest"):                    # lỗi tải video xét riêng (kẻo "HTTP Error 401" bị hiểu là API key Claude)
        return explain_ingest(text)
    rules = [
        (r"Codex chưa đăng nhập", "ChatGPT (Codex) chưa đăng nhập. Mở PowerShell, gõ codex login, chọn Sign in with ChatGPT, rồi bấm Chạy tiếp."),
        (r"ChatGPT/Codex nhưng cũng thất bại",
         "Claude hết hạn mức và ChatGPT cũng không dùng được. Xem Chi tiết lỗi, đợi hạn mức làm mới rồi bấm Chạy tiếp."),
        (r"Hết hạn mức ChatGPT",
         "Đã hết hạn mức ChatGPT lúc này. Đợi hạn mức làm mới (hoặc chọn AI khác ở Cài đặt) rồi bấm Chạy tiếp."),
        (r"Chưa cài Codex CLI", "Chưa cài Codex CLI (ChatGPT). Cài ở mục Thành phần rồi gõ codex login."),
        (r"ChatGPT \(Codex\) không trả lời", "ChatGPT không trả lời kịp (mạng chậm hoặc máy chủ quá tải). Bấm Chạy tiếp để thử lại."),
        (r"ANTHROPIC_API_KEY|authentication_error|\b401\b", "API key của Claude chưa đúng. Vào Cài đặt để kiểm tra."),
        (r"OPENAI_API_KEY|Incorrect API key", "API key của OpenAI chưa đúng. Vào Cài đặt để kiểm tra."),
        (r"ELEVENLABS|xi-api-key", "Không gọi được ElevenLabs. Kiểm tra API key trong Cài đặt."),
        (r"CUDA out of memory|OutOfMemoryError", "GPU hết bộ nhớ. Đóng bớt ứng dụng dùng GPU rồi chạy lại."),
        (r"Chưa có giọng mẫu", "Chưa có giọng mẫu cho một người nói. Mở dự án → Người nói để kiểm tra."),
        (r"No such filter: 'subtitles'|subtitles", "ffmpeg trên máy không in được phụ đề. Cài lại ffmpeg bản đầy đủ."),
        (r"Connection refused.*11434|ollama", "Không kết nối được Ollama. Mở ứng dụng Ollama rồi chạy lại."),
        (r"Claude Code chưa đăng nhập", "Claude Code chưa đăng nhập. Mở PowerShell, gõ claude rồi /login bằng tài khoản Claude."),
        (r"hết hạn mức (của gói )?Claude", "Đã hết hạn mức gói Claude lúc này. Đợi hạn mức làm mới rồi bấm Chạy tiếp."),
        (r"Chưa cài Claude Code", "Chưa cài Claude Code. Cài ở mục Thành phần."),
        (r"fbgemm\.dll|nvrtc|jiterator|vec_t_output|no kernel image",
         "Seed-VC (đổi giọng) không chạy được với torch/card hiện tại. Tắt app, chạy SuaSeedVC.bat, xong bấm Chạy tiếp."),
        (r"seed-vc|inference\.py", "Seed-VC lỗi. Kiểm tra mục Thành phần, hoặc chọn giọng khác."),
    ]
    for pat, msg in rules:
        if re.search(pat, text, re.I):
            return msg
    if re.search(r"No space left on device|Errno 28|There is not enough space on the disk|WinError 112", text):
        m = re.search(r"(?:[A-Za-z]:\\[^\s'\"]+|/[^\s'\"]+)", text[text.find("Errno 28") - 300:] if "Errno 28" in text else "")
        return ("Ổ đĩa đã đầy" + (f" ({m.group(0)[:3]})" if m and ":" in m.group(0)[:3] else "") +
                ". Dọn bớt ổ đĩa (chạy DonDepOC.bat để dọn file tạm trên ổ C) rồi bấm Chạy tiếp.")
    m = re.search(r"Download: (\S+) failed!: (.+)", text)
    if m:                                       # FunASR nuốt lỗi tải/kiểm tra model rồi báo "not registered"
        return (f"Không tải / kiểm tra được model {m.group(1).split('/')[-1][:60]} từ ModelScope: {m.group(2).strip()[:160]}. "
                "Kiểm tra mạng (và dung lượng ổ đĩa) rồi bấm Chạy tiếp.")
    m = re.search(r"'([\w\-\+\.]+)' is not registered", text)
    if m:                                       # FunASR: lỗi thật ở đây, danh sách import lỗi bên dưới thường không liên quan
        return (f"FunASR không dựng được thành phần “{m.group(1)}”. Thường do phiên bản FunASR không khớp model "
                "hoặc model tải dở. Xem Chi tiết lỗi (dòng ngay dưới “is not registered”).")
    need = {"input.mp4": "Lấy video", "vocals.wav": "Tách giọng", "segments.zh.json": "Nhận dạng lời thoại",
            "segments.vi.json": "Dịch sang tiếng Việt", "manifest.json": "Đọc tiếng Việt", "vi.srt": "Tạo phụ đề",
            "final.wav": "Trộn âm thanh", "prosody.json": "Đo ngữ điệu"}
    m = re.search(r"No such file or directory: '[^']*?([\w.]+)'", text)
    if m and m.group(1) in need:
        return (f"Thiếu kết quả của bước “{need[m.group(1)]}” nên bước {STEP_LABEL.get(step or '', '').lower()} chưa chạy được. "
                "Bấm Chạy tiếp để làm các bước còn thiếu.")
    tb = text.split("Recorded import failures")[0]            # bỏ danh sách import lỗi không liên quan của FunASR
    m = re.search(r"No module named '?([\w\.]+)", tb)
    if m and m.group(1).split(".")[0] in ("funasr", "modelscope", "torch", "transformers"):
        return (f"Thư viện {m.group(1).split('.')[0]} thiếu phần “{m.group(1)}” — thường do cài dở hoặc ổ đĩa đầy "
                "lúc cài. Dọn ổ đĩa rồi chạy install.bat để cài lại.")
    if m:
        return f"Máy còn thiếu thành phần “{m.group(1)}”. Chạy install.bat để cài lại."
    where = STEP_LABEL.get(step or "", "xử lý").lower()
    for line in reversed(lines[-80:]):
        m = re.search(r"\b(\w*Error|\w*Exception)\b:\s*(.+)", line)
        if m and "CalledProcessError" not in m.group(1):
            return f"Bước {where} gặp lỗi: {m.group(2).strip()[:220]}"
    return f"Bước {where} gặp lỗi. Xem chi tiết lỗi bên dưới."


KEY_ERR = re.compile(r"is not registered|✖ LỖI|Error:|Exception:|No space left|Errno|\bLỖI\b|failed|không", re.I)


def error_excerpt(lines: list[str], n: int = 200) -> str:
    """Đoạn log để xem / gửi đi: từ dòng "✖ LỖI" (hoặc Traceback cuối) đến hết, tối đa n dòng.
    Bỏ dòng lệnh ffmpeg dài. Không cắt cụt phần giữa — dòng nguyên nhân thường nằm ngay sau "✖ LỖI"."""
    keep = [l for l in lines if l.strip() and not l.startswith(("  $ ", "$ "))]
    start = next((i for i in range(len(keep) - 1, -1, -1) if keep[i].startswith("✖ LỖI")), None)
    if start is None:
        start = next((i for i in range(len(keep) - 1, -1, -1) if keep[i].startswith("Traceback")), None)
    if start is None:
        start = max(0, len(keep) - 40)
    start = max(0, start - 8)                      # thêm vài dòng trước đó làm ngữ cảnh
    return "\n".join(keep[start:start + n])


def error_key_lines(detail: str, limit: int = 8) -> list[str]:
    """Những dòng nói lên nguyên nhân (để hiện to ở đầu khung lỗi)."""
    out = []
    detail = detail.split("Recorded import failures")[0]   # danh sách import lỗi của FunASR thường không liên quan
    for l in detail.splitlines():
        t = l.strip()
        if KEY_ERR.search(t) and not t.startswith(("File ", "During handling", "The above exception")) \
                and t not in out and len(t) > 8:
            out.append(t[:400])
    # ưu tiên dòng "is not registered" + dòng lỗi cuối cùng (thường là nguyên nhân gốc)
    pri = [l for l in out if "is not registered" in l or l.startswith("✖")]
    rest = [l for l in out if l not in pri]
    return (pri + rest[-(limit - len(pri)):])[:limit] if out else []


def run_generator(task: Task, gen):
    task.status = "running"
    try:
        for line in gen:
            task.log(str(line))
            if task.status == "stopped":
                break
        if task.status != "stopped":
            failed = any(l.startswith("❌") for l in task.lines[-3:])
            task.status = "failed" if failed else "done"
    except Exception as e:
        task.log(f"❌ {type(e).__name__}: {e}")
        task.status, task.error = "failed", str(e)
    task.ended = time.time()


def start_thread(fn, *a):
    threading.Thread(target=fn, args=a, daemon=True).start()


# ================================================================== dự án
def save_job_state(d: Path, **kw):
    st = read_json(d / "state.json", {})
    st.update(kw)
    write_json(d / "state.json", st)


def active_task(job_id: str) -> Task | None:
    for t in reversed(list(TASKS.values())):
        if t.job_id == job_id and t.status in ("queued", "running"):
            return t
    return None


def _framing_state(d: Path, st: dict) -> dict | None:
    """Đang ghép khung (framing.json) → {phase, pct, resumed}; xong → kết quả lần cuối; chưa từng → None."""
    f = d / "framing.json"
    if f.exists():
        info = read_json(f, {}) or {}
        return {"busy": True, "phase": info.get("phase", "cho"), "pct": info.get("pct", 0),
                "resumed": bool(st.get("framing_resumed") and st["framing_resumed"] >= info.get("at", 0) - 5)}
    r = st.get("framing_result")
    return {"busy": False, **r} if r else None


def job_summary(d: Path) -> dict:
    st = read_json(d / "state.json", {})
    t = active_task(d.name)
    sync = read_json(d / "sync_report.json")
    if not sync and (d / "tts/manifest.json").exists():       # chưa chạy bước sync → tự đếm từ manifest
        man = read_json(d / "tts/manifest.json", [])
        bad = [m for m in man if m.get("fill", 1) < 0.7 or m.get("overflow", 0) > 0.2]
        sync = {"ok": len(man) - len(bad), "parts": len(man), "needs_review": bad}
    segs = read_json(d / "segments.vi.json") or read_json(d / "segments.zh.json") or []
    return {
        "id": d.name, "name": st.get("name", d.name), "created": st.get("created", d.stat().st_mtime),
        "status": t.status if t else st.get("status", "idle"), "error": st.get("error", ""),
        "task": t.state() if t else None, "options": st.get("options", {}),
        "duration": st.get("duration"), "has_output": (d / "output.mp4").exists(),
        "has_thumb": (d / "thumb.jpg").exists(), "lines": len(segs),
        "speakers": len({s.get("spk", 0) for s in segs if not s.get("overlay_text")}) if segs else 0,
        "sync": {"ok": sync["ok"], "parts": sync["parts"], "review": len(sync["needs_review"])} if sync else None,
        "edited": st.get("edited", 0),
        "source_url": st.get("source", "") if str(st.get("source", "")).startswith(("http://", "https://")) else "",
        "source_title": (read_json(d / "source_info.json") or {}).get("title", ""),
        "framing": _framing_state(d, st),
        "publish_dir": st.get("publish_dir", ""), "publish_video": st.get("publish_video", ""),
        "publish_web": (env_values().get("PUBLISH_DIR_URL") or "").strip() if st.get("publish_dir") else "",
        "review": st.get("review"), "package": read_json(d / "package.json"),
        "step_times": st.get("step_times", {}),
        "error_detail": st.get("error_detail", ""),
        "text_source": (read_json(d / "text_source.json", {}) or {}).get("source"),
        "error_keys": error_key_lines(st.get("error_detail", "")) if st.get("status") == "failed" else [], "failed_step": st.get("failed_step"),
        "last_task": next((tk.id for tk in reversed(list(TASKS.values())) if tk.job_id == d.name), None),
    }
