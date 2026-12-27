"""Tiện ích dùng chung: chạy lệnh, báo tiến độ, đọc / ghi JSON, đo thời lượng."""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path


def sh(cmd: list[str]):
    print("  $", " ".join(map(str, cmd))[:160])
    subprocess.run(list(map(str, cmd)), check=True)


_P = {"t": 0.0, "v": -1.0}


def progress(frac: float):
    """Báo tiến độ TRONG bước hiện tại (0..1) cho app → thanh %. Dòng "@@P" không hiện trong nhật ký."""
    if threading.current_thread() is not threading.main_thread():
        return                                     # bước chạy nền (song song) không báo % kẻo lẫn với bước đang hiện
    frac = max(0.0, min(1.0, float(frac)))
    now = time.time()
    if frac < 1 and now - _P["t"] < 0.7 and frac - _P["v"] < 0.05:
        return
    _P["t"], _P["v"] = now, frac
    print(f"@@P {frac:.3f}", flush=True)


def reset_progress():
    """Bước mới bắt đầu: báo tiến độ lại từ 0."""
    _P["v"] = -1.0


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def video_ok(path: Path) -> bool:
    """File video đọc được trọn vẹn (có luồng hình, có độ dài). File ffmpeg ghi dở (tắt app / treo giữa chừng)
    thiếu phần chỉ mục cuối file → ffprobe không đọc được → False."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_type:format=duration", "-of", "default=nw=1", str(path)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    out = r.stdout
    dur = [ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("duration=")]
    try:
        if not (r.returncode == 0 and "codec_type=video" in out and bool(dur) and float(dur[0]) > 0):
            return False
    except ValueError:
        return False
    try:                                         # đọc lướt hết file (không giải mã, nhanh): file bị cắt cụt báo "partial file"
        t = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0", "-c", "copy",
                            "-f", "null", "-"], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError):
        return False
    return t.returncode == 0 and not t.stderr.strip()


def done(wd: Path, *files: str, force=False) -> bool:
    ok = all((wd / f).exists() for f in files)
    if ok and not force:
        print(f"  (skip — đã có {', '.join(files)})")
    return ok and not force


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write_json(p, data):
    """Ghi qua file tạm rồi thay 1 lần → bên đọc (bước chạy song song, giao diện web) không bao giờ thấy file ghi dở."""
    p = Path(p)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for i in range(20):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:                  # Windows: file đang được mở đọc ở nơi khác → chờ chút rồi thử lại
            time.sleep(0.05 * (i + 1))
    p.write_text(tmp.read_text(encoding="utf-8"), encoding="utf-8")
    tmp.unlink(missing_ok=True)


HAN = re.compile(r"[一-鿿]")


def note_dropped(wd: Path, items: list[dict], why: str):
    """Ghi lại chữ bị các lớp lọc bỏ đi vào dropped.json → app liệt kê ở mục "Chữ đã bỏ", bấm Thêm lại được.
    Không ghi trùng (cùng chữ, cùng lúc)."""
    if not items:
        return
    p = Path(wd) / "dropped.json"
    old = read_json(p) if p.exists() else []
    seen = {(d["zh"], round(d["start"], 1)) for d in old}
    for it in items:
        key = (it["zh"], round(float(it["start"]), 1))
        if key in seen or not it["zh"].strip():
            continue
        seen.add(key)
        old.append({"start": round(float(it["start"]), 2), "end": round(float(it["end"]), 2), "zh": it["zh"],
                    "why": why, **({"band": True} if it.get("band") else {})})
    old.sort(key=lambda d: d["start"])
    write_json(p, old)


def han_count(text: str) -> int:
    return len(HAN.findall(text))


def same_line(a: str, b: str) -> bool:
    """2 lần đọc của cùng 1 dòng chữ (OCR mỗi khung đọc sai lệch vài chữ vẫn tính là một)."""
    import difflib
    if a == b:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.7


def video_size(wd: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(wd / "input.mp4")], capture_output=True, text=True).stdout.strip()
    try:
        w, h = map(int, out.split(",")[:2])
        return w, h
    except ValueError:
        return 1080, 1920


def free_gpu():
    """Trả VRAM sau các bước nghe (FunASR, SenseVoice) để Seed-VC / bước sau có đủ bộ nhớ GPU."""
    prosody = sys.modules.get("douyin_dub.pipeline.prosody")    # không import: chưa nạp thì cũng chưa có model
    if prosody:
        prosody.release_sensevoice()
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass
