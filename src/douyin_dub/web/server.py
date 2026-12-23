"""
Douyin Dub — backend cho giao diện web (FastAPI). Mở bằng DouyinDub.bat / douyin.sh, hoặc: python -m douyin_dub.web
Xử lý video do pipeline (douyin_dub.pipeline) làm trong tiến trình riêng; server chỉ quản lý dự án, hàng đợi,
tiến độ và các file.
"""
from douyin_dub import paths  # noqa: F401  (model + cache nằm trong thư mục app)
import asyncio
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from douyin_dub import addons as ins
from douyin_dub import notify
from douyin_dub import telegram_bot
from douyin_dub import publish
from douyin_dub.ai import prompts as ps
from douyin_dub.voice import library as voices_lib
from douyin_dub.sources import douyin
from douyin_dub.sources import watcher
from douyin_dub import profiles

HERE = paths.ROOT                 # thư mục gốc (.env, jobs/, web/)
JOBS = HERE / "jobs"
JOBS.mkdir(exist_ok=True)
WEB = HERE / "web"
ENV_FILE = HERE / ".env"
COOKIES_FILE = HERE / "cookies.txt"   # cookie Douyin dán trong Cài đặt — dùng cho mọi link (cả gửi qua Telegram)
IS_WIN = platform.system() == "Windows"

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

app = FastAPI(title="Douyin Dub")


@app.middleware("http")
async def no_stale_ui(request, call_next):
    """Giao diện (html/js/css) luôn hỏi lại server → cập nhật app xong là trình duyệt thấy bản mới ngay,
    không hiện giao diện cũ đã lưu. File không đổi thì server trả 304, vẫn nhanh."""
    resp = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


# ================================================================== tiện ích
def env_values() -> dict:
    try:
        from dotenv import dotenv_values
        return {k: (v or "") for k, v in dotenv_values(ENV_FILE).items()}
    except Exception:
        return {}


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(p: Path, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def slug(s: str) -> str:
    s = re.sub(r"[^\w\-]+", "-", s, flags=re.UNICODE).strip("-").lower()
    return (s or "video")[:40]


def job_dir(job_id: str) -> Path:
    d = (JOBS / job_id).resolve()
    if d.parent != JOBS.resolve() or not d.exists():
        raise HTTPException(404, "Không tìm thấy dự án")
    return d


def ffprobe_duration(p: Path) -> float | None:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return round(float(out), 1)
    except Exception:
        return None


def make_thumb(d: Path):
    src = d / "input.mp4"
    if src.exists() and not (d / "thumb.jpg").exists():
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", str(src), "-frames:v", "1",
                        "-vf", "scale=240:-2", str(d / "thumb.jpg")], timeout=60)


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
        "review": st.get("review"), "package": read_json(d / "package.json"),
        "step_times": st.get("step_times", {}),
        "error_detail": st.get("error_detail", ""),
        "text_source": (read_json(d / "text_source.json", {}) or {}).get("source"),
        "error_keys": error_key_lines(st.get("error_detail", "")) if st.get("status") == "failed" else [], "failed_step": st.get("failed_step"),
        "last_task": next((tk.id for tk in reversed(list(TASKS.values())) if tk.job_id == d.name), None),
    }


def vieneu_default() -> bool:
    """Giọng mặc định là giọng có sẵn của VieNeu: đã bật VieNeu (menu 5) và không ép dùng Edge (TTS_BASE=edge)."""
    return ins.vieneu_installed() and (env_values().get("TTS_BASE") or "auto").lower() != "edge"


def pick_tts(o: dict) -> str:
    """Giọng mặc định (bạn chưa tự chọn): giọng có sẵn của VieNeu nếu đã bật — engine "edge" = giọng thường, đọc bằng
    VieNeu (xem base_tts). Chưa bật VieNeu mà có Seed-VC → tự nâng lên vc (tắt bằng TTS_AUTO_VC=0).
    Chọn vc mà chưa cài Seed-VC → lùi về giọng thường để video vẫn chạy được."""
    tts = o.get("tts") or "edge"
    has_vc = ins.seedvc_installed()
    if tts == "edge" and has_vc and not o.get("tts_manual") and not vieneu_default() \
            and env_values().get("TTS_AUTO_VC", "1") != "0":
        return "vc"
    if tts == "vc" and not has_vc:
        return "edge"
    return tts


def voice_label(o: dict) -> str:
    """Giọng sẽ thật sự dùng, để báo cho người dùng (Telegram, web)."""
    voice = o.get("voice") or ""
    if voice.startswith("vieneu:"):
        return f"VieNeu {voice.split(':', 1)[1]}"
    if voice.startswith(("edge:", "preset:")):
        return f"Microsoft {voice.split(':', 1)[1]}"
    if voice and voice not in ("vc", "clone", "eleven"):
        return voice
    tts = voice or pick_tts(o)
    return {"vc": "giống nhân vật gốc (Seed-VC)", "clone": "VieNeu bắt chước giọng gốc",
            "eleven": "ElevenLabs", "piper": "Piper (offline)"}.get(
        tts, "VieNeu (nam/nữ luân phiên theo người nói)" if vieneu_default()
        else "Microsoft Edge — bật VieNeu ở menu 5 để dùng VieNeu")


def build_args(src: str, d: Path, o: dict, extra: list[str] = ()) -> list[str]:
    voice = o.get("voice") or ""
    if voice in ("vc", "clone", "eleven"):        # chọn trong thư viện giọng nhưng là 1 cách đọc riêng
        o = dict(o, tts=voice, tts_manual=True)
        voice = ""
    elif voice:
        o = dict(o, tts="edge", tts_manual=True)  # giọng thư viện: không tự nâng lên Seed-VC
    args = [src, "--out", str(d), "--tts", pick_tts(o), *(["--voice", voice] if voice else []),
            "--orig-voice-vol", str(0.0 if o.get("mode") == "dub" else o.get("orig_vol", 0.12))]
    if o.get("ai") == "chatgpt":
        args += ["--ai", "chatgpt"]
    if o.get("single_speaker"):                  # 1 người nói: bỏ phân tích nhân vật, 1 giọng cho cả video
        args.append("--single-speaker")
    if o.get("video_kind") == "meme":             # video meme / toàn chữ: lời từ chữ trên hình, in đè đúng chỗ
        args.append("--meme")
    elif o.get("text_from") in ("speech", "screen"):   # lấy lời từ giọng nói / chữ trên video (mặc định tự chọn)
        args += ["--text-from", o["text_from"]]
    if o.get("mode") == "subs":                  # chỉ phụ đề: không lồng tiếng, luôn in phụ đề
        args.append("--subs-only")
    if o.get("burn_subs", True) or o.get("mode") == "subs":
        args.append("--burn-subs")
    if not o.get("review", True):
        args.append("--no-review")
    if not o.get("sync", True):
        args.append("--no-sync")
    if o.get("cookies"):
        args += ["--cookies-from-browser", o["cookies"]]
    if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size:
        args += ["--cookies", str(COOKIES_FILE)]
    if (d / "glossary.json").exists():
        args += ["--glossary", str(d / "glossary.json")]
    return args + list(extra)


@app.get("/api/jobs")
def list_jobs():
    jobs = [job_summary(d) for d in JOBS.iterdir() if d.is_dir() and (d / "state.json").exists()]
    return sorted(jobs, key=lambda j: j["created"], reverse=True)


@app.post("/api/jobs")
async def create_job(file: UploadFile | None = File(None), url: str = Form(""), options: str = Form("{}")):
    o = json.loads(options or "{}")
    if not file and not url.strip():
        raise HTTPException(400, "Chọn file video hoặc dán link")
    if not file:                                   # dán cả đoạn chia sẻ Douyin ("复制打开抖音… https://v.douyin.com/…") → lấy link
        url = douyin.find_url(url)
    name = Path(file.filename).stem if file else re.sub(r"^https?://(www\.)?", "", url.strip())[:60]
    d = new_job_dir(name)
    job_id = d.name
    if file:
        src = d / ("source" + (Path(file.filename).suffix or ".mp4"))
        with open(src, "wb") as f:
            while chunk := await file.read(1 << 20):
                f.write(chunk)
        src_str = str(src)
    else:
        src_str = url.strip()
    task = start_new_job(d, name, src_str, o, is_file=bool(file))
    return {"id": job_id, "task": task.id}


def new_job_dir(name: str) -> Path:
    d = JOBS / f"{slug(name)}-{uuid.uuid4().hex[:4]}"
    d.mkdir(parents=True)
    return d


def write_ai_style(d: Path, o: dict):
    """Văn phong + ghi chú cho AI của dự án → jobs/<id>/ai_style.json (pipeline đọc khi dựng prompt)."""
    if "style" in o or "notes" in o:
        cur = read_json(d / "ai_style.json", {}) or {}
        cur.update({k: o[k] for k in ("style", "notes") if k in o})
        write_json(d / "ai_style.json", cur)


def start_new_job(d: Path, name: str, src_str: str, o: dict, is_file: bool, extra: list[str] = (),
                  run: bool = True) -> "Task | None":
    write_ai_style(d, o)
    gl = {k.strip(): v.strip() for line in (o.get("glossary") or "").splitlines() if "=" in line
          for k, v in [line.split("=", 1)]}
    if gl:
        write_json(d / "glossary.json", gl)
    write_json(d / "state.json", {"name": name, "created": time.time(), "source": src_str, "options": o,
                                  "status": "queued" if run else "idle",
                                  "duration": ffprobe_duration(Path(src_str)) if is_file else None})
    if not run:
        return None
    task = Task("job", name, d.name)
    start_thread(run_pipeline, task, build_args(src_str, d, o, extra))
    return task


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return job_summary(job_dir(job_id))


@app.post("/api/jobs/{job_id}/run")
def rerun_job(job_id: str, body: dict | None = None):
    """Chạy tiếp / chạy lại. mode: continue (bỏ qua bước đã xong) | rebuild (sau khi sửa lời) | voices."""
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dự án này đang chạy")
    body = body or {}
    if body.get("mode") == "steps":                     # chạy đúng các bước chỉ định (giống /buoc trên Telegram)
        steps = [x for x in body.get("steps", []) if x in NAME_TAG]
        if not steps:
            raise HTTPException(400, "Chưa chọn bước nào")
        task = rerun(d, "custom", body.get("options", {}), extra=["--steps", ",".join(steps), "--force"])
        return {"task": task.id}
    task = rerun(d, body.get("mode", "continue"), body.get("options", {}))
    return {"task": task.id}


def rerun(d: Path, mode: str = "continue", options: dict | None = None, extra: list[str] = ()) -> "Task":
    """mode: continue | rebuild | voices | restart | custom (dùng `extra`, vd ['--steps', 'tts,sync', '--force'])."""
    st = read_json(d / "state.json", {})
    o = {**st.get("options", {}), **(options or {})}
    save_job_state(d, options=o, error="")
    write_ai_style(d, options or {})
    src = str(d / "input.mp4") if (d / "input.mp4").exists() else st.get("source", "")
    extra = {"rebuild": ["--rebuild"], "voices": ["--only", "voices", "--force"],
             "restart": ["--force"]}.get(mode, list(extra))
    task = Task("job", st.get("name", d.name), d.name)
    start_thread(run_pipeline, task, build_args(src, d, o, extra))
    if mode == "rebuild":
        save_job_state(d, edited=0)
    return task


@app.post("/api/jobs/{job_id}/stop")
def stop_job(job_id: str):
    t = active_task(job_id)
    if t:
        t.status = "stopped"
        _kill(t.proc)
        t.ended = time.time()
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dừng dự án trước khi xoá")
    shutil.rmtree(d)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/log/download")
def job_log_download(job_id: str):
    f = job_dir(job_id) / "run.log"
    if not f.exists():
        raise HTTPException(404, "Chưa có nhật ký")
    return FileResponse(f, filename=f"{job_id}-run.log", media_type="text/plain; charset=utf-8")


@app.get("/api/jobs/{job_id}/log")
def job_log(job_id: str, lines: int = 3000):
    d = job_dir(job_id)
    f = d / "run.log"
    if not f.exists():
        return {"text": ""}
    text = f.read_text(encoding="utf-8", errors="replace").splitlines()
    cmd = re.compile(r"^(\d\d:\d\d:\d\d )?\s*\$ ")              # bỏ dòng lệnh nội bộ cho dễ đọc
    return {"text": "\n".join(l for l in text[-lines:] if not cmd.match(l))}


@app.get("/api/jobs/{job_id}/segments")
def get_segments(job_id: str):
    d = job_dir(job_id)
    segs = read_json(d / "segments.vi.json") or read_json(d / "segments.zh.json") or []
    man = read_json(d / "tts/manifest.json", [])
    by_seg: dict[int, list] = {}
    for m in man:
        by_seg.setdefault(m["id"], []).append(m)
    names = (read_json(d / "speakers.json", {}) or {}).get("names", {})
    out = []
    for s in segs:
        parts = by_seg.get(s["id"], [])
        status = "none"
        if parts:
            sts = [p.get("status") or ("ok" if p.get("fill", 1) >= 0.7 and p.get("overflow", 0) <= 0.2 else "review")
                   for p in parts]
            status = "ok" if all(x == "ok" for x in sts) else "review"
        if s.get("check"):                         # phụ đề không khớp tiếng nói → cần bạn xem
            status = "review"
        out.append({"check": s.get("check", ""), "id": s["id"], "start": s["start"], "end": s["end"], "spk": s.get("spk", 0),
                    "speaker": names.get(str(s.get("spk", 0)), ""), "zh": s["zh"], "vi": s.get("vi", ""),
                    "draft": s.get("vi_draft", ""), "sync": status,
                    "parts": [{"start": p["start"], "target": p.get("target"), "speech": p.get("speech"),
                               "fill": p.get("fill"), "overflow": p.get("overflow"), "wav": p.get("wav"),
                               "status": p.get("status")} for p in parts]})
    return out


@app.put("/api/jobs/{job_id}/segments")
def save_segments(job_id: str, edits: dict):
    """edits = {"<id>": "câu tiếng Việt mới", ...}"""
    d = job_dir(job_id)
    f = d / "segments.vi.json"
    segs = read_json(f, [])
    by_id = {str(s["id"]): s for s in segs}
    n = 0
    for k, vi in edits.items():
        s = by_id.get(str(k))
        vi = (vi or "").strip()
        if s and vi and vi != s.get("vi"):
            s["vi"] = vi
            n += 1
    write_json(f, segs)
    st = read_json(d / "state.json", {})
    save_job_state(d, edited=st.get("edited", 0) + n)
    return {"saved": n}


def meme_job(d: Path) -> bool:
    src = read_json(d / "text_source.json", {}) or {}
    if src.get("dialogue"):                    # chọn meme nhưng là phim có phụ đề → vẫn có xưng hô theo nhân vật
        return False
    return bool(src.get("meme")
                or (read_json(d / "state.json", {}).get("options") or {}).get("video_kind") == "meme")


@app.get("/api/jobs/{job_id}/sheet")
def get_sheet(job_id: str):
    """Bộ quy ước dịch: nhân vật, xưng hô từng cặp, ai nói câu nào (khi máy không phân biệt được giọng)."""
    d = job_dir(job_id)
    sh = read_json(d / "sheet.json", {}) or {}
    segs = read_json(d / "segments.vi.json") or read_json(d / "segments.zh.json") or []
    roles = sh.get("lines") or {}
    lines = [{"id": s["id"], "start": s["start"], "zh": s["zh"], "vi": s.get("vi", ""), "spk": s.get("spk", 0),
              **({"vspk": s["vspk"]} if "vspk" in s else {}),
              **(roles.get(str(s["id"])) or {})} for s in segs if not s.get("overlay_text")]
    voices = {x.get("vspk", x["spk"]) for x in lines}
    unknown = len(lines) >= 3 and not meme_job(d)
    return {"exists": (d / "sheet.json").exists(), "summary": sh.get("summary", ""), "tone": sh.get("tone", ""),
            "characters": sh.get("characters") or [], "speakers": sh.get("speakers") or [],
            "address": sh.get("address") or [], "lines": lines, "roles": bool(roles), "unknown": unknown}


@app.put("/api/jobs/{job_id}/sheet")
def save_sheet(job_id: str, body: dict):
    """Lưu bộ quy ước đã sửa. redo_roles = để AI đoán lại ai nói câu nào ở lần dịch tới."""
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dự án này đang chạy")
    f = d / "sheet.json"
    sh = read_json(f, {}) or {}
    if body.get("redo_roles"):
        for k in ("characters", "lines", "roles_tried"):
            sh.pop(k, None)
        sh["address"] = []
    else:
        if "characters" in body:
            sh["characters"] = [{"name": str(c.get("name", "")).strip(), "who": str(c.get("who", "")).strip()}
                                for c in body["characters"] if str(c.get("name", "")).strip()]
        if "lines" in body:
            sh["lines"] = {str(k): {"who": str(v.get("who", "")).strip(), "to": str(v.get("to") or "khán giả").strip()}
                           for k, v in body["lines"].items() if v and str(v.get("who", "")).strip()}
        if "address" in body:
            sh["address"] = [{"from": a.get("from"), "to": a.get("to"), "self": str(a.get("self", "")).strip(),
                              "other": str(a.get("other", "")).strip()} for a in body["address"]]
        have = {(str(a.get("from")), str(a.get("to"))) for a in sh.get("address", [])}
        for v in (sh.get("lines") or {}).values():          # cặp mới (đổi người nói) chưa có xưng hô → thêm dòng trống
            if (v["who"], v["to"]) not in have:
                sh.setdefault("address", []).append({"from": v["who"], "to": v["to"], "self": "", "other": ""})
                have.add((v["who"], v["to"]))
    write_json(f, sh)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/speakers")
def get_speakers(job_id: str):
    d = job_dir(job_id)
    sp = read_json(d / "speakers.json", {"merge": {}, "voice": {}, "names": {}})
    idx = read_json(d / "voices/index.json", {})
    segs = [s for s in read_json(d / "segments.zh.json", []) if not s.get("overlay_text")]   # chữ trên hình: không ai nói
    counts: dict[int, int] = {}
    for s in segs:
        counts[s.get("spk", 0)] = counts.get(s.get("spk", 0), 0) + 1
    first = {}
    for s in read_json(d / "segments.vi.json", []):
        if s.get("vi") and s.get("spk", 0) not in first:
            first[s.get("spk", 0)] = s["vi"]
    return [{"spk": k, "name": sp.get("names", {}).get(str(k), ""), "lines": counts[k],
             "merged_into": sp.get("merge", {}).get(str(k)), "voice": sp.get("tts", {}).get(str(k), ""),
             "line": first.get(k, ""),
             "sample": (d / f"voices/spk{k}.wav").exists(), "seconds": (idx.get(str(k)) or {}).get("seconds")}
            for k in sorted(counts)]


@app.put("/api/jobs/{job_id}/speakers")
def save_speakers(job_id: str, body: dict):
    d = job_dir(job_id)
    sp = read_json(d / "speakers.json", {"merge": {}, "voice": {}, "names": {}})
    sp["names"] = {str(k): v for k, v in (body.get("names") or {}).items() if v}
    sp["merge"] = {str(k): int(v) for k, v in (body.get("merge") or {}).items() if v is not None and str(v) != str(k)}
    if "voices" in body:                          # giọng riêng từng người ("" = theo giọng chung của video)
        sp["tts"] = {str(k): v for k, v in (body.get("voices") or {}).items() if v}
    write_json(d / "speakers.json", sp)
    return {"ok": True}


# ---------------------------------------------------------------- thư viện giọng (chọn + nghe thử)
def _addons_state() -> dict:
    return {"seedvc": ins.seedvc_installed(), "vieneu": ins.vieneu_installed(),
            "eleven": bool(env_values().get("ELEVENLABS_API_KEY"))}


@app.get("/api/voices")
def list_voices():
    return {"groups": voices_lib.catalog(_addons_state()), "sample": voices_lib.SAMPLE_TEXT}


@app.post("/api/voices/preview")
def preview_voice(body: dict):
    """{voice, text?, job?, spk?} → {url}. "Giống người gốc" thì nghe chính giọng mẫu của nhân vật đó."""
    voice = (body.get("voice") or "").strip()
    if voice in ("vc", "clone", "eleven"):
        job, spk = body.get("job"), body.get("spk")
        if job is not None and spk is not None and (job_dir(job) / f"voices/spk{int(spk)}.wav").exists():
            return {"url": f"/api/jobs/{job}/file/voices/spk{int(spk)}.wav", "note": "Giọng gốc của nhân vật — giọng lồng sẽ mang âm sắc này"}
        raise HTTPException(400, "Giọng này nhại theo giọng nhân vật gốc: mở một video đã qua bước Nghe, vào tab Người nói để nghe thử.")
    if not voice or not voices_lib.known(voice):
        raise HTTPException(400, "Không có giọng này")
    try:
        f = voices_lib.preview(voice, body.get("text"))
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if re.search(r"1006|NoAudio|ConnectionClosed|translate\.google|ConnectTimeout|Max retries|getaddrinfo", msg):
            msg = "Không kết nối được dịch vụ giọng đọc (mạng chặn hoặc bị giới hạn tạm thời). Thử lại sau ít phút hoặc đổi VPN. " + msg[:200]
        raise HTTPException(502, f"Không đọc thử được: {msg[:400]}")
    return {"url": f"/api/voices/file/{f.name}"}


@app.get("/api/voices/file/{name}")
def voice_file(name: str):
    f = voices_lib.PREVIEW_DIR / name
    if not re.fullmatch(r"[0-9a-f]{16}\.mp3", name) or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="audio/mpeg")


ALLOWED = re.compile(r"^(input\.mp4|output\.mp4|thumb\.jpg|voices/spk\d+\.wav|tts/[\w\-]+\.wav)$")


@app.get("/api/jobs/{job_id}/file/{path:path}")
def job_file(job_id: str, path: str):
    d = job_dir(job_id)
    if not ALLOWED.match(path) or not (d / path).exists():
        raise HTTPException(404)
    return FileResponse(d / path)


@app.get("/api/jobs/{job_id}/download")
def download(job_id: str):
    d = job_dir(job_id)
    if not (d / "output.mp4").exists():
        raise HTTPException(404, "Chưa có video kết quả")
    name = read_json(d / "state.json", {}).get("name", job_id)
    return FileResponse(d / "output.mp4", filename=f"{slug(name)}-tieng-viet.mp4")


# ================================================================== tiến độ trực tiếp (SSE)
@app.get("/api/tasks/{task_id}")
def task_state(task_id: str):
    t = TASKS.get(task_id)
    if not t:
        raise HTTPException(404)
    return t.state()


@app.get("/api/tasks/{task_id}/events")
async def task_events(task_id: str, since: int = 0):
    t = TASKS.get(task_id)
    if not t:
        raise HTTPException(404)

    async def gen():
        i, last = since, None
        while True:
            st = t.state()
            new = t.lines[i:]
            if new:
                i = len(t.lines)
                yield f"event: log\ndata: {json.dumps(new, ensure_ascii=False)}\n\n"
            key = (st["status"], st["step"], len(st["done_steps"]), st["detail"], st["idle"] // 60, int(st["percent"]))
            if key != last:
                last = key
                yield f"event: state\ndata: {json.dumps(st, ensure_ascii=False)}\n\n"
            if st["status"] in ("done", "failed", "stopped") and i >= len(t.lines):
                yield "event: end\ndata: {}\n\n"
                return
            await asyncio.sleep(0.4)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/tasks/{task_id}/stop")
def stop_task(task_id: str):
    t = TASKS.get(task_id)
    if t:
        t.status = "stopped"
        _kill(t.proc)
    return {"ok": True}


# ================================================================== trạng thái máy + thành phần
_GPU = {"checked": 0, "info": None}


def _gpu_probe():
    """nvidia-smi (nhanh, ~0.2s) để hiện tên GPU; rồi kiểm tra torch có dùng được CUDA không
    (chậm vì phải nạp torch → chỉ chạy ngầm, không bao giờ làm chậm trang)."""
    info = None
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            if out:
                name, mem = [x.strip() for x in out[0].rsplit(",", 1)]
                info = {"name": name, "vram": round(float(mem) / 1024, 1), "torch_cuda": None}
        except Exception:  # noqa: BLE001
            pass
    _GPU["info"], _GPU["checked"] = info, time.time()
    code = ("import json,torch\nif torch.cuda.is_available():\n p=torch.cuda.get_device_properties(0)\n"
            " print(json.dumps({'name':p.name,'vram':round(p.total_memory/1024**3,1)}))\nelse:\n print('null')")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120).stdout.strip()
        t = json.loads(out.splitlines()[-1]) if out else None
    except Exception:  # noqa: BLE001
        t = None
    if t:
        _GPU["info"] = {**t, "torch_cuda": True}
    elif info:
        _GPU["info"] = {**info, "torch_cuda": False}     # có card nhưng torch bản CPU → cần cài lại torch CUDA
    _GPU["checked"] = time.time()


def gpu_info():
    return _GPU["info"]


_OLLAMA = {"state": (False, []), "checked": 0}


CC_FILE = paths.ROOT / "cache" / "claude_code_state.json"


def _cc_check():
    """Kiểm tra Claude Code 1 lần (tối đa 60s), lưu kết quả ra file để lần mở app sau hiện ngay."""
    if _CC.get("running"):
        return
    _CC["running"], _CC["started"] = True, time.time()
    try:
        _CC["state"], _CC["checked"] = ins.claude_code_ready(), time.time()
        try:
            CC_FILE.parent.mkdir(exist_ok=True)
            CC_FILE.write_text(json.dumps({"ok": _CC["state"][0], "hint": _CC["state"][1], "at": _CC["checked"]}), encoding="utf-8")
        except OSError:
            pass
    except Exception as err:  # noqa: BLE001
        _CC["state"], _CC["checked"] = (False, f"Không kiểm tra được Claude Code: {err}"), time.time()
    finally:
        _CC["running"] = False


def _cc_loop():
    """Luồng riêng cho Claude Code (không chờ kiểm tra GPU): chạy ngay khi mở app, rồi định kỳ
    (thành công: 30 phút/lần, lỗi: 2 phút/lần)."""
    saved = read_json(CC_FILE, None)
    if saved and time.time() - saved.get("at", 0) < 86400:          # kết quả trong 24h → hiện ngay
        _CC["state"], _CC["checked"] = (bool(saved.get("ok")), saved.get("hint", "")), saved["at"]
    while True:
        try:
            e = env_values()
            if (e.get("LLM_PROVIDER") or "") == "claude_code" and ins.claude_code_path():
                ttl = 1800 if _CC["state"][0] else 120
                if time.time() - _CC["checked"] > ttl or not _CC.get("verified"):
                    _cc_check()
                    _CC["verified"] = True
            if (e.get("LLM_PROVIDER") or "") == "codex" and ins.codex_path():
                # mỗi lần kiểm tra là 1 lượt gọi ChatGPT thật → thưa thôi: ổn thì 6 giờ/lần, lỗi thì 5 phút/lần
                if time.time() - _CX["checked"] > (6 * 3600 if _CX["state"][0] else 300):
                    _cx_check()
        except Exception as err:  # noqa: BLE001
            print(f"[claude-check] {err}")
        time.sleep(10)


def _probe_loop():
    """Luồng nền: cập nhật GPU (30 phút/lần), Ollama (20 giây/lần).
    /api/status chỉ đọc kết quả đã lưu nên luôn trả về ngay."""
    last_gpu = 0
    while True:
        now = time.time()
        try:
            if now - last_gpu > 1800:
                last_gpu = now
                _gpu_probe()
            _OLLAMA["state"], _OLLAMA["checked"] = ins.ollama_status(), time.time()
        except Exception as err:  # noqa: BLE001
            print(f"[probe] {err}")
        time.sleep(20)


def _migrate_llm_chatgpt():
    """Chuyển 1 lần: dịch + soát + đồng bộ + tiêu đề đều dùng ChatGPT (Codex CLI, gói ChatGPT, không cần API key).
    Sau lần này, bạn đổi lại trong Cài đặt thì app giữ nguyên lựa chọn của bạn."""
    e = env_values()
    if e.get("LLM_CHATGPT_DEFAULT"):
        return
    old = e.get("LLM_PROVIDER") or "anthropic"
    e.update(LLM_PROVIDER="codex", LLM_LIGHT_PROVIDER="", LLM_CHATGPT_DEFAULT="1")
    _save_env(e)
    print(f"Đã chuyển AI dịch / soát sang ChatGPT (Codex) — trước đây: {old}. Đổi lại ở Cài đặt nếu muốn.")


@app.on_event("startup")
def _start_probe():
    from douyin_dub import paths
    try:
        _migrate_llm_chatgpt()
    except OSError as err:
        print(f"[llm] không ghi được .env: {err}")
    n = paths.clean_tmp()
    if n:
        print(f"Đã dọn {n} file tạm cũ trong {paths.TMP}")
    threading.Thread(target=_probe_loop, daemon=True, name="probe").start()
    threading.Thread(target=_cc_loop, daemon=True, name="claude-check").start()
    watcher.start_loop(watch_start_job, COOKIES_FILE, watch_notify)


def disks() -> list[dict]:
    """Dung lượng trống của ổ chứa app và ổ C (Windows) — báo sớm trước khi đầy."""
    from douyin_dub import paths
    out, seen = [], set()
    for label, p in [("app", paths.ROOT), ("system", Path(os.environ.get("SystemDrive", "C:") + "\\") if os.name == "nt" else None)]:
        if p is None:
            continue
        try:
            u = shutil.disk_usage(p)
        except OSError:
            continue
        drive = (p.drive or str(p))
        if drive in seen:
            continue
        seen.add(drive)
        out.append({"which": label, "drive": drive, "free_gb": round(u.free / 2**30, 1),
                    "low": u.free < 5 * 2**30})
    return out


_CC = {"checked": 0, "state": (False, "")}
_CX = {"checked": 0, "state": (False, ""), "running": False}    # ChatGPT qua Codex CLI


def _cx_check(wait: bool = False):
    """Thử gọi ChatGPT qua Codex 1 lần (có thể mất tới 3 phút) — chạy nền, /api/status chỉ đọc kết quả.
    wait=True (bấm Kiểm tra): đang có lượt kiểm tra khác chạy → chờ lấy kết quả của lượt đó."""
    if _CX["running"]:
        t0 = time.time()
        while wait and _CX["running"] and time.time() - t0 < 200:
            time.sleep(0.5)
        return
    _CX["running"] = True
    try:
        _CX["state"] = ins.codex_ready()
    except Exception as err:  # noqa: BLE001
        _CX["state"] = (False, f"Không kiểm tra được Codex: {err}")
    finally:
        _CX["checked"], _CX["running"] = time.time(), False


def llm_state(e: dict, fresh: bool = False) -> dict:
    prov = e.get("LLM_PROVIDER") or "anthropic"
    if prov == "codex":
        if not ins.codex_path():
            return {"provider": prov, "ready": False, "hint": "Cài Codex CLI ở mục Thành phần, rồi gõ codex login"}
        if fresh:
            _cx_check(wait=True)
        if not _CX["checked"]:
            return {"provider": prov, "ready": False, "checking": True, "hint": "Đang kiểm tra ChatGPT (Codex)…"}
        ok, hint = _CX["state"]
        return {"provider": prov, "ready": ok, "hint": hint, "rechecking": _CX["running"]}
    if prov == "claude_code":
        if not ins.claude_code_path():
            return {"provider": prov, "ready": False, "hint": "Cài Claude Code ở mục Thành phần"}
        if fresh:                                    # bấm "Kiểm tra lại" → kiểm tra thật ngay
            _cc_check()
        if not _CC["checked"]:                       # chưa có kết quả nào (lần đầu mở app)
            waited = int(time.time() - _CC.get("started", time.time()))
            return {"provider": prov, "ready": False, "checking": True, "waited": waited,
                    "hint": "Đang kiểm tra Claude Code…"}
        ok, hint = _CC["state"]                      # kết quả gần nhất (luồng nền tự kiểm tra lại)
        return {"provider": prov, "ready": ok, "hint": hint, "rechecking": bool(_CC.get("running"))}
    if prov == "ollama":
        ok, models = ins.ollama_status() if fresh else _OLLAMA["state"]
        want = e.get("OLLAMA_MODEL") or "qwen2.5:14b"
        ready = ok and want in models
        hint = "" if ready else ("Mở ứng dụng Ollama" if not ok else f"Tải model {want} ở mục Thành phần")
        return {"provider": prov, "ready": ready, "hint": hint}
    key = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(prov, "")
    ready = bool(e.get(key))
    return {"provider": prov, "ready": ready, "hint": "" if ready else "Thêm API key trong Cài đặt"}


@app.get("/api/status")
def status():
    e = env_values()
    ok, models = _OLLAMA["state"]
    return {
        "gpu": gpu_info(), "ffmpeg": bool(shutil.which("ffmpeg")), "llm": llm_state(e),
        "eleven": bool(e.get("ELEVENLABS_API_KEY")),
        "addons": {"seedvc": ins.seedvc_installed(), "vieneu": ins.vieneu_installed(),
                   "claude_code": bool(ins.claude_code_path()), "codex": bool(ins.codex_path()),
                   "ollama": ok, "ollama_models": models},
        "running": [t.state() for t in TASKS.values() if t.status in ("queued", "running")],
        "styles": {k: v["name"] for k, v in ps.styles().items()},
        "disks": disks(),
    }


ADDONS = {
    "models": ("Tải sẵn model cơ bản", lambda b: ins.download_models()),
    "seedvc": ("Cài Seed-VC", lambda b: ins.install_seedvc()),
    "vieneu": ("Cài VieNeu", lambda b: ins.install_vieneu()),
    "ollama": ("Cài Ollama", lambda b: ins.install_ollama()),
    "ollama_model": ("Tải model dịch", lambda b: ins.pull_ollama_model(b.get("model") or "qwen2.5:14b")),
    "ytdlp": ("Cập nhật trình tải video", lambda b: ins.update_ytdlp()),
    "claude_code": ("Cài Claude Code", lambda b: ins.install_claude_code()),
    "codex": ("Cài Codex CLI (ChatGPT)", lambda b: ins.install_codex()),
    "check": ("Kiểm tra máy", lambda b: ins.check_env()),
}


@app.post("/api/addons/{name}")
def install_addon(name: str, body: dict | None = None):
    if name not in ADDONS:
        raise HTTPException(404)
    running = [t for t in TASKS.values() if t.kind == "install" and t.title == ADDONS[name][0] and t.status == "running"]
    if running:
        return {"task": running[0].id}
    title, fn = ADDONS[name]
    task = Task("install", title)
    start_thread(run_generator, task, fn(body or {}))
    return {"task": task.id}


# ================================================================== cài đặt
SETTING_KEYS = ["LLM_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LLM_MODEL", "OLLAMA_MODEL",
                "ELEVENLABS_API_KEY", "DEVICE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
                "TELEGRAM_SEND_VIDEO", "TELEGRAM_PROXY", "TELEGRAM_ENABLED", "TELEGRAM_COMMANDS",
                "LLM_LIGHT_PROVIDER", "CODEX_MODEL", "PUBLISH_TARGETS", "TTS_AUTO_VC", "SEEDVC_STEPS", "SEEDVC_FP16", "SEEDVC_REF_SEC", "SEEDVC_BATCH", "LLM_PARALLEL", "LLM_FAST_MODEL", "EDGE_RETRY_WAITS", "EDGE_MAX_PARALLEL", "EDGE_MIN_GAP", "TTS_WORKERS", "TRANSLATE_WHOLE", "TRANSLATE_CHUNK", "SCREEN_FPS", "TELEGRAM_PREVIEW_SEC", "LLM_FALLBACK", "MISSED_FROM_OCR", "SUB_DASH", "SUB_SCALE", "SUB_MATCH_STYLE", "MEME_FPS", "MEME_COLOR", "MEME_COVER", "SCREEN_EXTRA_TEXT",
                "WATCH_ENABLED", "WATCH_HOURS", "WATCH_MAX_NEW", "WATCH_HEADLESS", "PUBLISH_DIR", "FRAME_IMAGE", "FRAME_TITLE"]
SECRET = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY", "TELEGRAM_BOT_TOKEN"}


@app.get("/api/settings")
def get_settings():
    e = env_values()
    out = {}
    for k in SETTING_KEYS:
        v = e.get(k, "")
        out[k] = {"set": bool(v), "hint": f"…{v[-4:]}" if v and len(v) > 8 else ""} if k in SECRET else v
    return out


@app.put("/api/settings")
def put_settings(body: dict):
    e = env_values()
    for k in SETTING_KEYS:
        if k in body and body[k] is not None:
            if k in SECRET and body[k] == "":
                continue                                    # để trống = giữ key cũ
            e[k] = str(body[k]).strip()
        if body.get(f"clear_{k}"):
            e[k] = ""
    ENV_FILE.write_text("\n".join(f"{k}={v}" for k, v in e.items()) + "\n", encoding="utf-8")
    if e.get("LLM_PROVIDER") == "codex":      # gọi thử ChatGPT mất tới vài phút → kiểm tra nền, không bắt chờ lúc Lưu
        threading.Thread(target=_cx_check, daemon=True).start()
        return {"ok": True, "llm": llm_state(e)}
    return {"ok": True, "llm": llm_state(e, fresh=True)}


@app.get("/api/cookies")
def get_cookies():
    info = douyin.cookie_info(COOKIES_FILE)
    info["updated"] = COOKIES_FILE.stat().st_mtime if COOKIES_FILE.exists() else 0
    return info


@app.put("/api/cookies")
def put_cookies(body: dict):
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Chưa dán cookie")
    if "\t" not in text and "=" not in text:
        raise HTTPException(400, "Không giống cookie: cần file cookies.txt (Netscape) hoặc chuỗi dạng ten=gia_tri; ten2=gia_tri2")
    COOKIES_FILE.write_text(text + "\n", encoding="utf-8")
    info = douyin.cookie_info(COOKIES_FILE)
    if info["kind"] == "invalid":
        COOKIES_FILE.unlink(missing_ok=True)
        raise HTTPException(400, "File cookie không đọc được. Xuất lại bằng extension \"Get cookies.txt LOCALLY\" (định dạng Netscape)")
    return get_cookies()


@app.delete("/api/cookies")
def del_cookies():
    COOKIES_FILE.unlink(missing_ok=True)
    return get_cookies()


@app.post("/api/llm/light-check")
def llm_light_check():
    prov = env_values().get("LLM_LIGHT_PROVIDER", "")
    if prov != "codex":
        return {"ready": True, "hint": "Dùng chung AI chính."}
    ok, hint = ins.codex_ready()
    return {"ready": ok, "hint": hint}


@app.post("/api/jobs/{job_id}/approve")
def approve_job(job_id: str):
    """Duyệt trên web (tương đương nút Duyệt trên Telegram)."""
    d = job_dir(job_id)
    if not (d / "output.mp4").exists():
        raise HTTPException(400, "Chưa có video thành phẩm")
    save_job_state(d, review="approved", approved_at=time.time())
    return {"ok": True, "where": publish.publish(d, env_values())}


@app.post("/api/jobs/{job_id}/publish")
def republish_job(job_id: str):
    """Video đã duyệt: lưu lại vào thư mục đăng (vd sau khi đổi khung / thư mục) — không đổi trạng thái duyệt."""
    d = job_dir(job_id)
    if not (d / "output.mp4").exists():
        raise HTTPException(400, "Chưa có video thành phẩm")
    if read_json(d / "state.json", {}).get("review") != "approved":
        raise HTTPException(400, "Video chưa được duyệt")
    return {"ok": True, "where": publish.publish(d, env_values())}


@app.get("/api/frame_info")
def frame_info(path: str = ""):
    """Cài đặt → khung video: kiểm tra ảnh PNG khung, trả chỗ đặt video (vùng trong suốt)."""
    p = Path(path.strip().strip('"').strip("'")).expanduser() if path.strip() else None
    if not p or not p.is_file():
        return {"ok": False, "error": "Không thấy file ảnh ở đường dẫn này."}
    try:
        hole = publish.frame_hole(p)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    try:
        n = len(publish.frame_text_lines(p, hole))
    except Exception:  # noqa: BLE001
        n = 0
    return {"ok": True, **hole, "title_lines": n}


@app.get("/api/frame_preview")
def frame_preview(path: str = "", title: str = "1"):
    """Ảnh xem trước: khung + chỗ đặt video (ô xám) — để biết app hiểu đúng khung. title=1: thay tiêu đề mẫu
    trên khung bằng 1 tiêu đề ví dụ (như khi Duyệt)."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    from fastapi.responses import Response
    p = Path(path.strip().strip('"').strip("'")).expanduser()
    try:
        hole = publish.frame_hole(p)
        fr = Image.open(p).convert("RGBA").resize((hole["W"], hole["H"]))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    if title != "0":
        try:
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td) / "khung.png"
                if publish.frame_with_title(p, "Tiêu đề ví dụ của video sẽ nằm ở đây, tự xuống dòng cho vừa", tmp):
                    fr = Image.open(tmp).convert("RGBA")
                    fr.load()
        except Exception:  # noqa: BLE001
            pass
    bg = Image.new("RGBA", fr.size, (30, 30, 30, 255))
    d = ImageDraw.Draw(bg)
    x, y, w, h = hole["x"], hole["y"], hole["w"], hole["h"]
    d.rectangle((x, y, x + w, y + h), fill=(120, 140, 170, 255))
    d.line((x, y, x + w, y + h), fill=(200, 210, 230, 255), width=6)
    d.line((x + w, y, x, y + h), fill=(200, 210, 230, 255), width=6)
    bg.alpha_composite(fr)
    bg = bg.convert("RGB")
    bg.thumbnail((360, 640))
    buf = BytesIO()
    bg.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")


@app.get("/api/publish_dir")
def publish_dir_info(path: str = ""):
    """Cài đặt → thư mục video đã duyệt: gợi ý thư mục Google Drive + kiểm tra đường dẫn đang nhập."""
    p = Path(path.strip().strip('"')).expanduser() if path.strip() else None
    return {"drive": publish.drive_folders(), "default": str(publish.QUEUE),
            "exists": bool(p and p.is_dir()), "path": str(p) if p else ""}


@app.post("/api/llm/check")
def llm_check():
    return llm_state(env_values(), fresh=True)


# ================================================================== Telegram
def _tg(body: dict):
    e = env_values()
    token = (body.get("token") or "").strip() or e.get("TELEGRAM_BOT_TOKEN", "")
    proxy = (body.get("proxy") if body.get("proxy") is not None else e.get("TELEGRAM_PROXY", "")).strip() or None
    return e, token, proxy


def _save_env(e: dict):
    ENV_FILE.write_text("\n".join(f"{k}={v}" for k, v in e.items()) + "\n", encoding="utf-8")


@app.post("/api/telegram/connect")
def tg_connect(body: dict):
    """Kiểm tra token, lưu lại, rồi thử tìm chat_id (người dùng phải bấm Start với bot trước)."""
    e, token, proxy = _tg(body)
    try:
        me = notify.get_me(token, proxy)
        e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_PROXY"] = token, proxy or ""
        chat = notify.find_chat_id(token, proxy)
    except notify.TelegramError as err:
        return {"ok": False, "error": str(err)}
    if chat:
        e["TELEGRAM_CHAT_ID"] = chat["chat_id"]
    _save_env(e)
    return {"ok": True, "bot": me.get("username"), "chat": chat or (
        {"chat_id": e["TELEGRAM_CHAT_ID"], "name": ""} if e.get("TELEGRAM_CHAT_ID") else None)}


@app.post("/api/telegram/test")
def tg_test(body: dict = None):
    e, token, proxy = _tg(body or {})
    chat = e.get("TELEGRAM_CHAT_ID", "")
    if not chat:
        return {"ok": False, "error": "Chưa có người nhận. Mở bot trên Telegram, bấm Start rồi bấm Kết nối."}
    try:
        notify.send_message(token, chat, "🔔 Douyin Dub đã kết nối. Bạn sẽ nhận tin ở đây khi video xử lý xong hoặc lỗi.", proxy)
    except notify.TelegramError as err:
        return {"ok": False, "error": str(err)}
    return {"ok": True}


# ================================================================== Prompt AI (tuỳ chỉnh)
def _prompt_wd(job: str | None) -> Path | None:
    return job_dir(job) if job else None


@app.get("/api/prompts")
def list_prompts(job: str | None = None):
    wd = _prompt_wd(job)
    out = []
    for name, meta in ps.index().items():
        text, src = ps.source(name, wd)
        out.append({"name": name, **meta, "text": text, "source": src,
                    "default": (ps.DEFAULT_DIR / f"{name}.md").read_text(encoding="utf-8"),
                    "format": ps.FORMAT.get(name, "")})
    style = read_json(wd / "ai_style.json", {}) if wd else {}
    return {"prompts": out, "styles": ps.styles(), "job_style": style}


@app.put("/api/prompts/{name}")
def save_prompt(name: str, body: dict):
    if name not in ps.index():
        raise HTTPException(404, "Không có prompt này")
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Prompt trống")
    ps.save_custom(name, text + "\n", _prompt_wd(body.get("job")))
    return {"ok": True}


@app.delete("/api/prompts/{name}")
def reset_prompt(name: str, job: str | None = None):
    ps.reset(name, _prompt_wd(job))
    return {"ok": True}


@app.post("/api/prompts/{name}/preview")
def preview_prompt(name: str, body: dict):
    """Dựng prompt thật (chưa gửi AI) với dữ liệu của 1 dự án, để xem trước khi lưu."""
    wd = _prompt_wd(body.get("job"))
    text = body.get("text")
    sample = {}
    if wd:
        segs = read_json(wd / "segments.vi.json") or read_json(wd / "segments.zh.json") or []
        terms = read_json(wd / "terms.json", {}) or {}
        items = [{"id": x["id"], "spk": x.get("spk", 0),
                  "parts_zh": [c["zh"] for c in (x.get("clauses") or [{"zh": x["zh"]}])],
                  **({"parts_vi": x["vi_parts"]} if name == "review" and x.get("vi_parts") else {})} for x in segs[:3]]
        sheet = ps.sheet_text(read_json(wd / "sheet.json", {}) or {})
        sample = {"terms": terms, "sheet": sheet, "items": items, "context": "(không có)",
                  "transcript": "\n".join(f"[spk{x.get('spk', 0)}] {x['zh']}" for x in segs[:5]),
                  "script": "\n".join(x.get("vi", "") for x in segs[:5]),
                  "name": read_json(wd / "state.json", {}).get("name", "")}
    if text is not None:                       # xem trước bản đang sửa (chưa lưu)
        orig = ps.source
        ps.source = lambda n, w=None: (text, "preview") if n == name else orig(n, w)
        try:
            out = ps.render(name, wd, **sample)
        finally:
            ps.source = orig
    else:
        out = ps.render(name, wd, **sample)
    return {"text": out, "chars": len(out)}


@app.put("/api/styles")
def save_styles(body: dict):
    """body = {"key": {"name": "...", "text": "..."}}: thêm / sửa văn phong; text rỗng = xoá văn phong tự thêm."""
    custom = read_json(ps.CUSTOM_DIR / "styles.json", {}) or {}
    for k, v in body.items():
        k = re.sub(r"[^a-z0-9_]", "_", k.lower())[:40]
        if not v or not (v.get("text") or "").strip():
            custom.pop(k, None)
        else:
            custom[k] = {"name": v.get("name") or k, "text": v["text"].strip()}
    ps.save_styles(custom)
    return {"styles": ps.styles()}


@app.put("/api/jobs/{job_id}/ai-style")
def set_job_style(job_id: str, body: dict):
    write_ai_style(job_dir(job_id), {k: body[k] for k in ("style", "notes") if k in body})
    return {"ok": True}


# ================================================================== theo dõi kênh Douyin
def watch_start_job(v: dict, channel: str, kind: str = "normal", profile: str = "") -> str:
    """Video mới của kênh đang theo dõi → tạo dự án và chạy luôn, cùng tuỳ chọn như gửi link qua Telegram
    (kiểu âm thanh / phụ đề / văn phong của dự án gần nhất; giọng, ghi chú… về mặc định)."""
    last = list_jobs()
    o = telegram_bot.reset_defaults(dict(last[0]["options"]) if last else {})
    prof = profiles.get(profile) if profile else None
    if prof:                                      # kênh gắn hồ sơ: làm đúng theo hồ sơ đó
        o = profiles.apply(prof)
    elif kind == "meme":                          # kênh meme: lời từ chữ trên hình, giữ nhạc gốc
        o.update(video_kind="meme", text_from="screen", mode="subs", burn_subs=True)
    name = (v.get("desc") or "").split("#")[0].strip()[:60] or f"{channel or 'douyin'}-{v['id']}"
    d = new_job_dir(name)
    start_new_job(d, name, f"https://www.douyin.com/video/{v['id']}", o, is_file=False)
    save_job_state(d, watch={"channel": channel, "video_id": v["id"], "posted": v.get("time")})
    return d.name


def watch_notify(text: str):
    """Tin báo của phần theo dõi kênh → Telegram (nếu đã kết nối) + cửa sổ app."""
    print("[watch] " + re.sub(r"<[^>]+>", "", text), flush=True)
    e = env_values()
    if e.get("TELEGRAM_BOT_TOKEN") and e.get("TELEGRAM_CHAT_ID"):
        try:
            telegram_bot.say(text)
        except Exception as err:  # noqa: BLE001
            print(f"[watch] không gửi được Telegram: {err}", flush=True)


def watch_state() -> dict:
    chs = watcher.load()["channels"]
    h = watcher.hours()
    return {"hours": h, "checking": watcher.checking(), "profiles": [p["name"] for p in profiles.load()], "enabled": env_values().get("WATCH_ENABLED", "1") != "0",
            "channels": [{"sec_uid": c["sec_uid"], "url": c["url"], "name": c.get("name", ""), "count": c.get("count", 0),
                          "kind": c.get("kind") or "normal", "profile": c.get("profile") or "",
                          "last_check": c.get("last_check", 0), "last_new": c.get("last_new", 0),
                          "next_check": (c.get("last_check") or 0) + h * 3600, "error": c.get("last_error", ""),
                          "started": c.get("seen") is not None} for c in chs]}


def watch_check_now():
    start_thread(lambda: watcher.check_all(watch_start_job, COOKIES_FILE, watch_notify, force=True))


@app.get("/api/watch")
def get_watch():
    return watch_state()


@app.post("/api/watch")
def add_watch(body: dict):
    try:
        watcher.add(body.get("url") or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    watch_check_now()                          # lần đầu: ghi nhớ video đang có, báo tên kênh
    return watch_state()


@app.patch("/api/watch/{sec_uid}")
def set_watch_kind(sec_uid: str, body: dict):
    """{kind: normal|meme} hoặc {profile: tên hồ sơ | ""}."""
    ok = True
    if "profile" in body:
        if body["profile"] and not profiles.get(body["profile"]):
            raise HTTPException(404, "Không có hồ sơ này")
        ok = watcher.set_profile(sec_uid, body["profile"])
    if "kind" in body:
        ok = ok and watcher.set_kind(sec_uid, body["kind"])
    if not ok:
        raise HTTPException(404, "Không có kênh này")
    return watch_state()


@app.get("/api/profiles")
def list_profiles():
    return [{**p, "summary": profiles.summary(p)} for p in profiles.load()]


@app.post("/api/profiles")
def save_profile(body: dict):
    try:
        profiles.upsert(body.get("name", ""), body.get("options") or {})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return list_profiles()


@app.delete("/api/profiles/{name}")
def delete_profile(name: str):
    profiles.delete(name)
    for c in watcher.load()["channels"]:          # kênh đang gắn hồ sơ này → về loại video của kênh
        if (c.get("profile") or "").casefold() == name.casefold():
            watcher.set_profile(c["sec_uid"], "")
    return list_profiles()


@app.delete("/api/watch/{sec_uid}")
def del_watch(sec_uid: str):
    watcher.remove(sec_uid)
    return watch_state()


@app.post("/api/watch/check")
def check_watch():
    if watcher.checking():
        return watch_state()
    watch_check_now()
    time.sleep(0.3)
    return watch_state()


# ================================================================== web
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")


def free_port(start=7860) -> int:
    for port in range(start, start + 50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def main():
    global PORT
    import uvicorn
    if not ENV_FILE.exists() and (HERE / ".env.example").exists():
        shutil.copy(HERE / ".env.example", ENV_FILE)
    for d in JOBS.iterdir():                     # dự án đang "chạy" khi tắt app → đánh dấu đã dừng
        st = read_json(d / "state.json")
        if st and st.get("status") in ("running", "queued"):
            save_job_state(d, status="stopped")
    port = PORT = free_port()
    telegram_bot.start(sys.modules[__name__])
    url = f"http://127.0.0.1:{port}"
    print(f"\n  Douyin Dub đang chạy: {url}\n  Đóng cửa sổ này để tắt.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
