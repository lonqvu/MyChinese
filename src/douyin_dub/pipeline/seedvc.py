"""Seed-VC: đổi âm sắc giọng Việt sang giọng người gốc (chạy tiến trình riêng, cần GPU)."""
import atexit
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np
import soundfile as sf

from douyin_dub import paths
from douyin_dub.pipeline.config import SEEDVC_BATCH, SEEDVC_BATCH_SEC, SEEDVC_DIR, SEEDVC_REF_SEC, SEEDVC_STEPS
from douyin_dub.pipeline.speakers import resolve_spk, voice_ref
from douyin_dub.pipeline.util import duration, sh


def seedvc_python() -> str:
    """Python của venv riêng cho Seed-VC (setup tạo sẵn ở seed-vc/.venv)."""
    if os.getenv("SEEDVC_PYTHON"):
        return os.environ["SEEDVC_PYTHON"]
    for cand in [Path(SEEDVC_DIR) / ".venv/Scripts/python.exe", Path(SEEDVC_DIR) / ".venv/bin/python"]:
        if cand.exists():
            return str(cand)
    return sys.executable


_REF_LOCK = threading.Lock()


_GPU_LOCK = threading.Lock()                            # mọi lần đổi giọng (thường trực hay từng câu) đều xếp hàng: 1 câu / GPU


_LOW_PRIO = {"creationflags": 0x00004000} if os.name == "nt" else {}   # BELOW_NORMAL: máy đỡ đơ khi đang đổi giọng


_FP16 = None


def seedvc_fp16() -> bool:
    """fp16 nhanh hơn trên card có Tensor Core, nhưng card GTX 16xx/10xx/9xx, MX… tính fp16 ra NaN với Seed-VC
    (tiếng rè kịch trần). SEEDVC_FP16=1/0 để ép; mặc định tự chọn theo card."""
    global _FP16
    if _FP16 is None:
        env = os.getenv("SEEDVC_FP16", "auto").strip().lower()
        if env in ("0", "1", "true", "false"):
            _FP16 = env in ("1", "true")
        else:
            _FP16 = False
            try:
                import torch
                if torch.cuda.is_available():
                    name = torch.cuda.get_device_name(0)
                    major, _ = torch.cuda.get_device_capability(0)
                    _FP16 = major >= 7 and not re.search(r"GTX\s?1[06]|GTX\s?9|\bMX\d|Quadro P|Tesla P", name, re.I)
                    print(f"  Seed-VC: card {name} → {'fp16' if _FP16 else 'fp32 (card này tính fp16 hay ra NaN)'}",
                          flush=True)
            except Exception:  # noqa: BLE001
                pass
    return _FP16


def audio_broken(p: Path) -> str:
    """'' nếu âm thanh bình thường; lý do nếu hỏng (NaN, hoặc gần như toàn bộ kịch trần = tiếng rè)."""
    try:
        a, _ = sf.read(p, dtype="float32")
    except Exception as e:  # noqa: BLE001
        return f"không đọc được ({e})"
    if a.size == 0:
        return "file rỗng"
    if not np.isfinite(a).all():
        return f"{int((~np.isfinite(a)).sum())}/{a.size} mẫu NaN"
    if (np.abs(a) > 0.98).mean() > 0.2:
        return "kịch trần (tiếng rè)"
    return ""


def short_ref(ref: Path) -> Path:
    """Bản cắt SEEDVC_REF_SEC giây đầu của giọng mẫu (giọng mẫu ghép từ những câu tốt nhất nên đoạn đầu đã sạch).
    Seed-VC xử lý giọng mẫu cùng câu nguồn ở MỌI bước khuếch tán → mẫu 12s thay bằng 5s nhẹ đi rất nhiều."""
    if SEEDVC_REF_SEC <= 0 or duration(ref) <= SEEDVC_REF_SEC + 0.5:
        return ref
    import hashlib
    tag = hashlib.md5(str(ref.resolve()).encode()).hexdigest()[:10]
    out = paths.ROOT / "cache" / "seedvc_refs" / f"{ref.stem}_{tag}_{SEEDVC_REF_SEC:g}s.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    with _REF_LOCK:                                     # nhiều câu song song cùng cần 1 giọng mẫu → cắt đúng 1 lần
        if not out.exists() or out.stat().st_mtime < ref.stat().st_mtime:
            tmp = out.with_suffix(".tmp.wav")
            sh(["ffmpeg", "-y", "-loglevel", "error", "-i", ref, "-t", f"{SEEDVC_REF_SEC:g}", tmp])
            os.replace(tmp, out)
    return out


class SeedVCRequestError(RuntimeError):
    """Seed-VC còn sống nhưng câu này lỗi (vd câu toàn tiếng gió) — không phải lý do khởi động lại."""


class _SeedVCWorker:
    """Giữ 1 tiến trình Seed-VC sống suốt lần chạy → model nạp 1 lần thay vì mỗi câu (nhanh hơn nhiều lần).
    Tiến trình chết → tự khởi động lại (tối đa MAX_RESTARTS lần) thay vì bỏ hẳn sang chế độ chạy từng câu."""
    MAX_RESTARTS = 2

    def __init__(self):
        self.proc, self.broken, self.restarts, self.last_err = None, False, 0, ""

    def _start(self):
        script = paths.PKG / "voice" / "seedvc_worker.py"
        self.proc = subprocess.Popen([seedvc_python(), str(script)], cwd=SEEDVC_DIR, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", bufsize=1, **_LOW_PRIO)
        self._wait("@@READY")
        atexit.register(self.close)
        print("  Seed-VC: đã nạp model (dùng lại cho mọi câu)", flush=True)

    def _wait(self, prefix: str) -> str:
        tail = []
        for line in self.proc.stdout:
            line = line.rstrip()
            if line.startswith(prefix):
                return line[len(prefix):].strip()
            if line.startswith("@@ERR"):
                raise SeedVCRequestError(line[5:].strip())
            tail = (tail + [line])[-15:]
        raise RuntimeError("Seed-VC dừng đột ngột:\n" + "\n".join(tail))

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def convert(self, src: Path, ref: Path, odir: Path, steps: int, fp16: bool = True) -> Path:
        """Gọi khi đã giữ _GPU_LOCK."""
        while True:
            try:
                if not self._alive():
                    self._start()
                self.proc.stdin.write(json.dumps({"source": str(src.resolve()), "target": str(ref.resolve()),
                                                  "output": str(odir.resolve()), "steps": steps,
                                                  "fp16": fp16}) + "\n")
                self.proc.stdin.flush()
                wav = json.loads(self._wait("@@DONE"))["wav"]
                if not wav:
                    raise SeedVCRequestError("Seed-VC không tạo ra file")
                return Path(wav)
            except SeedVCRequestError:
                raise                                   # tiến trình vẫn sống, lỗi riêng câu này
            except Exception as e:  # noqa: BLE001     # tiến trình chết / không nạp được model
                self.last_err = str(e)
                self.close()
                if self.restarts >= self.MAX_RESTARTS:
                    self.broken = True
                    raise
                self.restarts += 1
                print(f"  ! Seed-VC dừng đột ngột ({str(e)[-200:]}) → khởi động lại (lần {self.restarts})", flush=True)

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        self.proc = None


_VC = _SeedVCWorker()


def _seed_vc_once(wav_src: Path, ref: Path, odir: Path, steps: int, fp16: bool) -> Path:
    """Dự phòng khi chế độ thường trực hỏng: 1 tiến trình Seed-VC riêng cho đúng 1 câu (nạp lại model — chậm)."""
    w = _SeedVCWorker()
    w.MAX_RESTARTS = 0
    try:
        return w.convert(wav_src, ref, odir, steps, fp16)
    finally:
        w.close()


def seed_vc(src: Path, ref: Path, out: Path, steps: int | None = None):
    """Giữ nguyên nội dung + đường cao độ của câu tiếng Việt (f0-condition) → không làm sai thanh điệu,
    chỉ thay âm sắc thành giọng trong ref. auto-f0-adjust đưa cao độ về đúng tầm giọng người gốc."""
    global _FP16
    steps = steps or SEEDVC_STEPS
    if not ref.exists():
        raise FileNotFoundError(f"Chưa có giọng mẫu: {ref} — chạy bước voices trước")
    ref = short_ref(ref)
    odir = Path(str(out) + "_vc")
    shutil.rmtree(odir, ignore_errors=True)            # thư mục tạm sót từ lần chạy bị ngắt → trùng tên file
    odir.mkdir()
    wav_src = odir / "src.wav"
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-ac", "1", "-ar", "22050", wav_src])
    with _GPU_LOCK:                                     # cả 2 cách đều chỉ 1 câu chiếm GPU tại 1 thời điểm
        for attempt in (1, 2):
            fp16 = seedvc_fp16()
            result = None
            if not _VC.broken:
                try:
                    result = _VC.convert(wav_src, ref, odir, steps, fp16)
                except SeedVCRequestError as e:
                    print(f"  ! Seed-VC lỗi ở câu {out.name} ({e}) → thử lại riêng câu này", flush=True)
                except Exception as e:  # noqa: BLE001
                    print(f"  ! Seed-VC thường trực hỏng sau {_VC.MAX_RESTARTS} lần khởi động lại ({str(e)[-200:]})"
                          " → chuyển sang chạy từng câu (chậm hơn)", flush=True)
            if result is None:
                result = _seed_vc_once(wav_src, ref, odir, steps, fp16)
            bad = audio_broken(result)
            if not bad:
                break
            if fp16 and attempt == 1:
                _FP16 = False                           # card này không chịu fp16 → mọi câu sau chạy fp32
                print(f"  ! Seed-VC ra âm thanh hỏng ({bad}) với fp16 → chuyển sang fp32 và làm lại", flush=True)
                for f in odir.glob("*.wav"):
                    if f.name != "src.wav":
                        f.unlink()
                continue
            raise RuntimeError(f"Seed-VC ra âm thanh hỏng ở câu {out.name} ({bad}) dù đã chạy fp32. "
                               "Thử cập nhật driver NVIDIA, hoặc đổi giọng sang Edge.")
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", result, "-f", "wav", out])
    shutil.rmtree(odir)


_BATCH_GAP = 0.35                                            # khoảng lặng chèn giữa các vế trong lô


def _load_mono(path: Path, sr: int = 22050) -> np.ndarray:
    tmp = Path(str(path) + ".22k.wav")
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", str(sr), tmp])
    x, _ = sf.read(tmp, dtype="float32")
    tmp.unlink()
    return x


def vc_groups(wd: Path, rows: list, ks: list[int]) -> list[list[int]]:
    """Gom các vế liền nhau cùng giọng mẫu thành lô ≤ SEEDVC_BATCH vế và ≤ SEEDVC_BATCH_SEC giây."""
    groups, cur, cur_ref, cur_sec = [], [], None, 0.0
    for k in ks:
        s, j, *_ = rows[k]
        ref = voice_ref(wd, resolve_spk(wd, s["spk"]))
        sec = duration(wd / f"tts/{s['id']:04}_{j}.mp3") + _BATCH_GAP
        if cur and (ref != cur_ref or len(cur) >= SEEDVC_BATCH or cur_sec + sec > SEEDVC_BATCH_SEC):
            groups.append(cur)
            cur, cur_sec = [], 0.0
        cur.append(k)
        cur_ref, cur_sec = ref, cur_sec + sec
    if cur:
        groups.append(cur)
    return groups


def vc_batch(wd: Path, rows: list, group: list[int]):
    """Đổi giọng cả lô trong 1 lần chạy Seed-VC: nối các vế (cách nhau khoảng lặng) → Seed-VC → cắt trả từng vế.
    Seed-VC giữ nguyên độ dài nên cắt theo mốc thời gian (có hiệu chỉnh tỉ lệ cho sai số vài ms)."""
    sr = 22050
    s0, j0, *_ = rows[group[0]]
    tmp = wd / f"tts/_lo_{s0['id']:04}_{j0}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    gap = np.zeros(int(_BATCH_GAP * sr), np.float32)
    pieces, spans, t = [], [], 0.0
    for k in group:
        s, j, *_ = rows[k]
        x = _load_mono(wd / f"tts/{s['id']:04}_{j}.mp3", sr)
        spans.append((t, t + len(x) / sr))
        pieces += [x, gap]
        t += (len(x) + len(gap)) / sr
    cat = np.concatenate(pieces)
    sf.write(tmp / "lo.wav", cat, sr)
    seed_vc(tmp / "lo.wav", voice_ref(wd, resolve_spk(wd, s0["spk"])), tmp / "vc.wav")
    y, ysr = sf.read(tmp / "vc.wav", dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    scale = (len(y) / ysr) / (len(cat) / sr)
    fade = int(0.005 * ysr)
    for k, (a, b) in zip(group, spans):
        s, j, *_ = rows[k]
        piece = y[int(a * scale * ysr):int(b * scale * ysr)].copy()
        if len(piece) > 2 * fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            piece[:fade] *= ramp
            piece[-fade:] *= ramp[::-1]
        sf.write(str(wd / f"tts/{s['id']:04}_{j}.mp3"), piece, ysr, format="WAV")   # cùng tên file như vế lẻ
    shutil.rmtree(tmp, ignore_errors=True)
