"""[8] Xuất video: ghép tiếng, in phụ đề / che chữ Trung, mã hoá (GPU NVIDIA nếu có)."""
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.config import DEVICE, FONT_FILE, RENDER_STALL_SEC, RENDER_START_SEC, SUB_FONT, SUB_SCALE
from douyin_dub.pipeline.mode import meme_mode
from douyin_dub.pipeline.overlay import cover_filter
from douyin_dub.pipeline.util import done, duration, progress, video_ok, video_size


def video_encoder() -> list[str]:
    """Mã hoá video bằng GPU NVIDIA (h264_nvenc) nếu có — nhanh hơn CPU nhiều lần; không thì libx264.
    Thử NVENC kể cả khi torch không thấy GPU (mã hoá video không cần torch); không dùng được thì ghi rõ lý do."""
    global _ENC
    if _ENC is None:
        hq = os.getenv("VIDEO_QUALITY", "high") != "fast"     # high: chậm hơn ~2x nhưng nét hơn, ít vỡ khối
        _ENC = ["-c:v", "libx264", "-preset", "medium" if hq else "veryfast", "-crf", "18" if hq else "20"]
        why = ""
        if os.getenv("VIDEO_ENCODER", "auto") == "cpu" or DEVICE == "cpu" and os.getenv("DEVICE"):
            why = "đã chọn mã hoá bằng CPU (VIDEO_ENCODER=cpu / DEVICE=cpu)"
        else:
            nv = ["-c:v", "h264_nvenc", "-preset", "p6" if hq else "p4", "-tune", "hq",
                  "-rc", "vbr", "-cq", "19" if hq else "21", "-b:v", "0"]
            # thử mã hoá 1 khung thật với đúng tuỳ chọn sẽ dùng: có encoder chưa chắc driver hỗ trợ;
            # ffmpeg/driver cũ không hiểu -tune hq → thử lại không có nó
            for cand in (nv, nv[:4] + nv[6:]):
                try:
                    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                        "color=c=black:s=640x360:d=0.1", *cand, "-f", "null", "-"],
                                       capture_output=True, text=True, timeout=30)
                except Exception as e:  # noqa: BLE001
                    why = f"không chạy được ffmpeg để thử NVENC ({type(e).__name__})"
                    break
                if r.returncode == 0:
                    _ENC, why = cand, ""
                    break
                why = nvenc_reason(r.stderr)
        _ENC += ["-pix_fmt", "yuv420p"]                         # 10-bit / 4:4:4 → điện thoại, TikTok mở được
        print(f"  mã hoá video: {' '.join(_ENC[1:6])}" + (f" — không dùng GPU NVIDIA: {why}" if why else ""))
    return _ENC


def nvenc_reason(err: str) -> str:
    """Lỗi ffmpeg khi thử h264_nvenc → lý do dễ hiểu."""
    e = err or ""
    m = re.search(r"Required:\s*([\d.]+)\s*Found:\s*([\d.]+)", e)
    if m or re.search(r"nvenc API version|minimum required Nvidia driver", e, re.I):
        need = f" (ffmpeg cần NVENC API {m.group(1)}, driver đang có {m.group(2)})" if m else ""
        return "driver NVIDIA quá cũ so với ffmpeg" + need + " → cập nhật driver NVIDIA bản mới nhất"
    if re.search(r"Cannot load (nvcuda|libcuda|nvEncodeAPI|libnvidia-encode)", e, re.I):
        return "không tải được thư viện NVENC của driver → máy không có card NVIDIA, hoặc driver chưa cài đúng"
    if re.search(r"No capable devices found|OpenEncodeSessionEx failed|unsupported device|no NVENC capable", e, re.I):
        return ("card NVIDIA này không có bộ mã hoá video NVENC (vd dòng MX, GT 1030) hoặc đang bị app khác chiếm hết "
                "phiên mã hoá")
    if re.search(r"Unknown encoder|Encoder not found", e, re.I):
        return "bản ffmpeg đang dùng không có h264_nvenc → cập nhật ffmpeg (menu cài đặt)"
    lines = [x for x in e.strip().splitlines() if x.strip()]
    first = next((x for x in lines if "nvenc" in x.lower()), lines[0] if lines else "không rõ")
    return "thử NVENC lỗi: " + re.sub(r"^\[[^]]*\]\s*", "", first)[:160]


_ENC = None


def subtitle_font(wd: Path) -> tuple[str, str]:
    """(tên font, thư mục font tương đối với wd hoặc ""). Chép font vào thư mục dự án để đường dẫn đưa cho
    ffmpeg không có ổ đĩa / dấu cách / dấu tiếng Việt (filter subtitles khó escape trên Windows)."""
    if SUB_FONT or not FONT_FILE.exists():
        return SUB_FONT or "Arial", ""
    (wd / "fonts").mkdir(exist_ok=True)
    dst = wd / "fonts" / FONT_FILE.name
    if not dst.exists():
        shutil.copy2(FONT_FILE, dst)
    return "Be Vietnam Pro SemiBold", "fonts"


def render_vf(wd: Path, w: int, h: int) -> str:
    """Filter xuất video: làm mờ chữ Trung + in phụ đề Việt."""
    # cỡ chữ theo khung hình: ~5.5% chiều cao, khung dọc hẹp thì theo bề ngang (≈ 22 ký tự/dòng)
    em = min(h * 0.055, w * 0.05) * SUB_SCALE
    size = em / 0.65 / (h / 288)       # libass: cỡ em ≈ 0.65 × FontSize, toạ độ cao 288
    font, fdir = subtitle_font(wd)
    style = (f"FontName={font},FontSize={size:.1f},BorderStyle=1,Outline={max(size * 0.09, 1):.1f},"
             f"Shadow={max(size * 0.06, 0.6):.1f},OutlineColour=&H00101010,BackColour=&H96000000,"
             f"MarginL=12,MarginR=12,MarginV=24")
    vf = cover_filter(wd, style, w, h)
    if fdir:                           # font đi kèm app: máy không cài font nào có đủ dấu tiếng Việt vẫn đẹp
        vf = vf.replace("subtitles=vi.srt:", f"subtitles=vi.srt:fontsdir={fdir}:")
    if (wd / "vi.ass").exists() and meme_mode(wd):     # meme: có dòng in đúng chỗ riêng → bản ASS
        vf = vf.replace("subtitles=vi.srt:", "subtitles=vi.ass:")
    return vf


def step_render(wd: Path, burn_subs: bool, force=False, subs_only: bool = False):
    print("[8] Xuất video" + (" (chỉ phụ đề, giữ nguyên tiếng gốc)" if subs_only else ""))
    (wd / "output.tmp.mp4").unlink(missing_ok=True)          # file tạm của lần trước bị ngắt giữa chừng
    if (wd / "output.mp4").exists() and not force and not video_ok(wd / "output.mp4"):
        print("  ! output.mp4 có sẵn nhưng hỏng (lần xuất trước bị ngắt giữa chừng?) → xuất lại")
        (wd / "output.mp4").unlink()
    if done(wd, "output.mp4", force=force):
        return
    if subs_only:                               # không lồng tiếng: tiếng gốc giữ nguyên, phụ đề Việt in vào hình
        burn_subs = True
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4",
               "-map", "0:v", "-map", "0:a?", "-c:a", "copy"]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4", "-i", wd / "audio/final.wav",
               "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    if burn_subs:
        w, h = map(int, subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0", "input.mp4"], capture_output=True, text=True, cwd=wd).stdout.strip().split(","))
        cmd += ["-vf", render_vf(wd, w, h), *video_encoder()]
    else:
        cmd += ["-c:v", "copy"]
    cmd += ["-movflags", "+faststart", "output.tmp.mp4"]      # xem online / đăng lên mạng phát được ngay
    # ghi ra file tạm, xong hẳn mới đổi tên → tắt app / treo giữa chừng không để lại output.mp4 dở (không xem được)
    # chạy trong thư mục job để filter subtitles đọc đường dẫn tương đối, tránh lỗi escape
    cmd = [c if not isinstance(c, Path) else c.relative_to(wd) for c in cmd]
    print("  $", " ".join(map(str, cmd))[:160])
    total = duration(wd / "input.mp4") or 1
    cmd = cmd[:-1] + ["-progress", "pipe:1", "-nostats", cmd[-1]]
    ok, err = run_ffmpeg_progress(cmd, wd, total)
    if not ok and "h264_nvenc" in cmd:
        # GPU treo / lỗi giữa chừng (driver, app khác chiếm NVENC, hết VRAM...) → làm lại bằng CPU, không bỏ job
        global _ENC
        print(f"  ! Mã hoá bằng GPU NVIDIA hỏng ({err}) → thử lại bằng CPU (libx264). "
              "Muốn luôn dùng CPU: đặt VIDEO_ENCODER=cpu trong .env")
        i = cmd.index("-c:v")
        j = cmd.index("-pix_fmt")
        _ENC = None
        os.environ["VIDEO_ENCODER"] = "cpu"
        cmd = cmd[:i] + video_encoder()[:-2] + cmd[j:]
        ok, err = run_ffmpeg_progress(cmd, wd, total)
    if not ok and "-vf" in cmd and "alphamerge" in cmd[cmd.index("-vf") + 1]:
        # cách làm mờ nhanh không chạy trên máy này → kiểu cũ (geq): chậm hơn, chắc ăn
        print(f"  ! Xuất video vẫn hỏng ({err}) → thử lại với cách làm mờ cũ (chậm hơn). "
              "Muốn luôn dùng cách này: đặt BLUR_MODE=geq trong .env")
        cfg.BLUR_MODE = "geq"
        k = cmd.index("-vf") + 1
        w, h = video_size(wd)
        cmd[k] = render_vf(wd, w, h)
        ok, err = run_ffmpeg_progress(cmd, wd, total)
        if ok:
            print("  ✓ Xuất được với cách làm mờ cũ — máy này nên đặt BLUR_MODE=geq trong .env")
    if not ok:
        (wd / "output.tmp.mp4").unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg (xuất video) lỗi: {err}")
    (wd / "output.tmp.mp4").replace(wd / "output.mp4")


def run_ffmpeg_progress(cmd: list, wd: Path, total: float) -> tuple[bool, str]:
    """Chạy ffmpeg có -progress pipe:1, cập nhật %. Quá RENDER_STALL_SEC giây không nhích → coi là treo, dừng.
    Trả (thành công, lý do lỗi)."""
    import queue
    log = wd / "render_ffmpeg.log"
    with open(log, "w", encoding="utf-8", errors="replace") as ef:
        p = subprocess.Popen(list(map(str, cmd)), cwd=wd, stdout=subprocess.PIPE, stderr=ef, text=True)
        q: "queue.Queue[str | None]" = queue.Queue()

        def pump():
            for ln in p.stdout:
                q.put(ln)
            q.put(None)
        threading.Thread(target=pump, daemon=True).start()
        last, t_last, stalled = -1, time.time(), False
        while True:
            try:
                line = q.get(timeout=5)
            except queue.Empty:
                line = ""
            if line is None:
                break
            if line.startswith("out_time_us=") and line.strip().split("=")[1].isdigit():
                us = int(line.strip().split("=")[1])
                if us > last:                      # ffmpeg báo "out_time_us=..." → % đã xuất
                    last, t_last = us, time.time()
                    progress(us / 1e6 / total)
            if time.time() - t_last > (RENDER_STALL_SEC if last > 0 else RENDER_START_SEC):
                stalled = True
                p.kill()
                break
        rc = p.wait()
    tail = [x for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    if stalled:
        return False, f"treo {int(RENDER_STALL_SEC if last > 0 else RENDER_START_SEC)} giây không nhích ở {last / 1e6 if last > 0 else 0:.0f}s" + \
            (f"; {tail[-1][:200]}" if tail else "")
    if rc != 0:
        return False, f"mã {rc}" + (f": {tail[-1][:200]}" if tail else "")
    return True, ""
