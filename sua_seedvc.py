"""Cài / sửa Seed-VC trọn gói trong 1 lần, rồi CHẠY THỬ ĐỔI GIỌNG THẬT để chắc chắn dùng được.

Chạy: SuaSeedVC.bat   (hoặc  .venv\\Scripts\\python.exe sua_seedvc.py)
Làm lại bao nhiêu lần cũng được: cái gì có rồi thì bỏ qua, thiếu gì cài nấy.

Các bước:
  1. Mã nguồn Seed-VC (tải từ GitHub nếu chưa có)
  2. Môi trường Python riêng seed-vc/.venv (Python 3.11)
  3. torch 2.7.1 bản CUDA 12.8 (cùng đời CUDA với app chính, chạy được cả card RTX 50xx;
     2.4.0 lỗi fbgemm.dll, bản cu121 không có kernel cho card đời mới)
  4. Toàn bộ thư viện Seed-VC cần để đổi giọng (bỏ phần giao diện / đánh giá không dùng tới)
  5. Kiểm tra import + chạy đổi giọng thử 2 giây (lần đầu tự tải model ~1GB)
     Thiếu module nào → tự cài rồi thử lại (tối đa 8 lần)
"""
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    import portable  # noqa: F401  (TEMP, cache, tools/ nằm trong thư mục app)
except Exception:
    pass

IS_WIN = platform.system() == "Windows"
SV = HERE / "seed-vc"
SPY = SV / (".venv/Scripts/python.exe" if IS_WIN else ".venv/bin/python")
TORCH_VER = "2.7.1"
TORCH = [f"torch=={TORCH_VER}", "torchvision==0.22.1", f"torchaudio=={TORCH_VER}"]
TORCH_INDEX = os.environ.get("SEEDVC_TORCH_INDEX", "https://download.pytorch.org/whl/cu128")
# Seed-VC liệt kê cả gói cho giao diện web / app GUI / chấm điểm — đổi giọng không cần, lại hay lỗi khi cài trên Windows
SKIP = {"torch", "torchvision", "torchaudio", "gradio", "freesimplegui", "sounddevice", "resemblyzer", "jiwer"}
EXTRA = ["pyyaml", "matplotlib", "onnxruntime", "soundfile", "numpy==1.26.4"]   # code dùng nhưng requirements thiếu
PIP_NAME = {"yaml": "pyyaml", "cv2": "opencv-python", "sklearn": "scikit-learn", "PIL": "pillow",
            "dac": "descript-audio-codec", "audiotools": "descript-audiotools", "google": "protobuf",
            "skimage": "scikit-image", "attr": "attrs", "dotenv": "python-dotenv"}
LOG = HERE / "cache" / "sua_seedvc.log"


def say(msg=""):
    print(msg, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def run(cmd, cwd=None, timeout=None) -> tuple[int, str]:
    """Chạy lệnh, in log ra màn hình, trả (mã thoát, toàn bộ output)."""
    say("$ " + " ".join(map(str, cmd))[:220])
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    p = subprocess.Popen(list(map(str, cmd)), cwd=cwd or HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", env=env)
    out, t0 = [], time.time()
    for line in p.stdout:
        line = line.rstrip()
        out.append(line)
        say("   " + line)
        if timeout and time.time() - t0 > timeout:
            p.kill()
            out.append(f"[quá {timeout}s, đã dừng]")
            break
    p.wait()
    return p.returncode, "\n".join(out)


def uv(*args):
    return [sys.executable, "-m", "uv", *args]


def pip_install(*pkgs, extra=()):
    return run(uv("pip", "install", "--python", SPY, *extra, *pkgs))


def step_source():
    if (SV / "inference.py").exists():
        say("✓ Đã có mã nguồn Seed-VC")
        return
    say("… Tải mã nguồn Seed-VC từ GitHub")
    import requests
    r = requests.get("https://github.com/Plachtaa/seed-vc/archive/refs/heads/main.zip", timeout=300)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        top = z.namelist()[0].split("/")[0]
        z.extractall(HERE)
    if SV.exists():
        shutil.rmtree(SV)
    (HERE / top).rename(SV)
    say("✓ Đã tải mã nguồn")


def step_venv():
    if SPY.exists():
        rc, out = run([SPY, "-c", "import sys; print(sys.version)"])
        if rc == 0:
            say("✓ Đã có môi trường Python cho Seed-VC")
            return
        say("! Môi trường Python của Seed-VC hỏng → tạo lại")
        shutil.rmtree(SV / ".venv", ignore_errors=True)
    rc, _ = run(uv("venv", SV / ".venv", "--python", "3.11"))
    if rc != 0:
        raise SystemExit("Không tạo được môi trường Python 3.11 cho Seed-VC (xem log ở trên).")


GPU_TEST = ("import torch; ok = torch.cuda.is_available()\n"
            "if ok:\n"
            "    x = torch.randn(64, device='cuda')\n"
            "    (x * 1j).exp().abs().sum().item()   # phép số phức → bắt lỗi kernel không hợp card (jiterator/nvrtc)\n"
            "    torch.stft(x.repeat(64), 32, return_complex=True).abs().sum().item()\n"
            "print('@@', torch.__version__, ok, torch.cuda.get_device_name(0) if ok else '-')")


def torch_version() -> str:
    """'2.7.1+cu128 True <tên card>' nếu torch nạp được VÀ chạy được phép tính trên GPU; '' nếu hỏng."""
    rc, out = run([SPY, "-c", GPU_TEST])
    m = re.search(r"@@ (\S+) (\S+) (.*)", out)
    return f"{m.group(1)} {m.group(2)} {m.group(3).strip()}" if rc == 0 and m else ""


def step_torch(force=False):
    v = torch_version()
    if v.startswith(TORCH_VER) and not force:
        say(f"✓ torch {gpu_line(v)}")
        return
    say(f"… Cài torch {TORCH_VER} CUDA 12.8 (đang có: {v.split()[0] if v else 'chưa có / hỏng'}) — tải ~3GB, chờ vài phút")
    rc, _ = pip_install(*TORCH, extra=["--index-url", TORCH_INDEX, "--reinstall"] if force or v else
                        ["--index-url", TORCH_INDEX])
    v = torch_version()
    if not v.startswith(TORCH_VER):
        raise SystemExit(f"Cài torch {TORCH_VER} không thành công hoặc không chạy được trên GPU (xem log ở trên).")
    say(f"✓ torch {gpu_line(v)}")


def gpu_line(v: str) -> str:
    ver, ok, name = (v.split(" ", 2) + ["", ""])[:3]
    return f"{ver}, GPU: {name} — chạy thử OK" if ok == "True" else f"{ver}, KHÔNG thấy GPU → Seed-VC chạy CPU, rất chậm"


def step_requirements():
    req = []
    for line in (SV / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "--")):
            continue
        name = re.split(r"[<>=!~\s\[;]", line)[0].lower()
        if name not in SKIP:
            req.append(line)
    names = {re.split(r"[<>=!~\s\[;]", r)[0].lower() for r in req}
    req += [e for e in EXTRA if re.split(r"[<>=]", e)[0].lower() not in names]
    f = SV / "requirements.nontorch.txt"
    f.write_text("\n".join(req) + "\n", encoding="utf-8")
    cons = SV / "constraints.torch.txt"                       # không cho gói nào kéo torch lên/xuống bản khác
    cons.write_text("\n".join(TORCH) + "\n", encoding="utf-8")
    say(f"… Cài {len(req)} thư viện của Seed-VC")
    rc, out = pip_install("-r", f, extra=["-c", cons])
    if rc != 0:
        raise SystemExit("Cài thư viện Seed-VC lỗi (xem dòng lỗi ngay phía trên).")
    say("✓ Đủ thư viện")


IMPORTS = ("import torch, torchaudio, yaml, librosa, numpy, soundfile, scipy, munch, einops, transformers, huggingface_hub; "
           "import hf_utils, inference; "
           "from modules.commons import *; from modules.rmvpe import RMVPE; from modules.campplus.DTDNN import CAMPPlus; "
           "from modules.bigvgan import bigvgan; from modules.hifigan.generator import HiFTGenerator; "
           "from modules.audio import mel_spectrogram; from transformers import AutoFeatureExtractor, WhisperModel; "
           "print('@@IMPORT_OK')")


def import_test() -> tuple[bool, str]:
    """Nạp hết các module mà đổi giọng dùng tới (kể cả loại chỉ nạp khi chạy) — bắt thiếu thư viện trong vài giây."""
    rc, out = run([SPY, "-c", IMPORTS], cwd=SV)
    return rc == 0 and "@@IMPORT_OK" in out, out


def self_test() -> tuple[bool, str]:
    """Đổi giọng thật 1 đoạn 2 giây (đúng lệnh app dùng). Lần đầu sẽ tải model."""
    tmp = HERE / "cache" / "seedvc_test"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    wav = tmp / "a.wav"
    rc, out = run([SPY, "-c", "import numpy as np, soundfile as sf, sys; "
                   "t=np.linspace(0,2,44100,endpoint=False); "
                   "sf.write(sys.argv[1], (0.2*np.sin(2*np.pi*(180+40*np.sin(3*t))*t)).astype('float32'), 22050)", wav])
    if rc != 0:
        return False, out
    rc, out = run([SPY, "inference.py", "--source", wav, "--target", wav, "--output", tmp,
                   "--diffusion-steps", "4", "--f0-condition", "True", "--auto-f0-adjust", "True",
                   "--fp16", "True"], cwd=SV, timeout=1800)
    ok = rc == 0 and any(p.suffix == ".wav" and p.name != "a.wav" for p in tmp.iterdir())
    return ok, out


def fix_from_error(out: str) -> bool:
    """Đọc lỗi của lần chạy thử, tự sửa cái sửa được. Trả True nếu đã làm gì đó (đáng thử lại)."""
    m = re.findall(r"No module named '([\w\.]+)'", out)
    if m:
        mod = m[-1].split(".")[0]
        pkg = PIP_NAME.get(mod, mod.replace("_", "-"))
        say(f"! Thiếu module '{mod}' → cài {pkg}")
        return pip_install(pkg, extra=["-c", SV / "constraints.torch.txt"])[0] == 0
    if re.search(r"fbgemm\.dll|WinError 126|c10\.dll|torch_python\.dll", out):
        say(f"! torch không nạp được DLL → cài lại torch {TORCH_VER}")
        step_torch(force=True)
        return True
    if re.search(r"huggingface\.co", out) and re.search(
            r"ProxyError|ConnectionError|ConnectTimeout|Max retries|timed out|LocalEntryNotFoundError|getaddrinfo", out):
        say("✖ Thư viện đã đủ, nhưng không tải được model Seed-VC từ huggingface.co (mạng chặn). "
            "Bật VPN rồi chạy lại file này.")
        return None                                   # đã báo rõ, khỏi in traceback
    if re.search(r"nvrtc|jiterator|no kernel image|CUDA error|sm_\d+ is not compatible|vec_t_output", out):
        if not torch_version().startswith(TORCH_VER):
            say(f"! torch hiện tại không chạy được trên card này → cài torch {TORCH_VER} CUDA 12.8")
            step_torch(force=True)
            return True
        say("✖ Lỗi CUDA khi đổi giọng dù torch đã đúng bản. Cập nhật driver NVIDIA (bản mới nhất) rồi chạy lại.")
        return None
    m = re.search(r"cannot import name '(\w+)' from '([\w\.]+)'", out)
    if m:
        pkg = PIP_NAME.get(m.group(2).split(".")[0], m.group(2).split(".")[0])
        say(f"! Phiên bản {pkg} không khớp → cài lại theo requirements")
        return pip_install("-r", SV / "requirements.nontorch.txt",
                           extra=["-c", SV / "constraints.torch.txt", "--reinstall-package", pkg])[0] == 0
    return False


def main():
    LOG.unlink(missing_ok=True)
    say(f"=== Sửa Seed-VC  {time.strftime('%Y-%m-%d %H:%M')}  (log: {LOG})")
    step_source()
    step_venv()
    step_torch()
    step_requirements()
    for attempt in range(1, 9):
        say(f"… Kiểm tra thư viện (lần {attempt})")
        ok, out = import_test()
        if ok:
            say("✓ Nạp đủ thư viện")
            say("… Chạy thử đổi giọng 2 giây (lần đầu tải model ~1GB, có thể vài phút)")
            ok, out = self_test()
        if ok:
            say("")
            say("==============================================")
            say("  ✓ SEED-VC CHẠY ĐƯỢC. Vào app bấm Chạy tiếp.")
            say("==============================================")
            return 0
        fixed = fix_from_error(out)
        if fixed is None:
            say(f"Log: {LOG}")
            return 1
        if not fixed:
            lines = [l for l in out.splitlines() if l.strip()]
            errs = [l.strip() for l in lines if re.search(r"^\s*\w*(Error|Exception)\b.*:|error:", l)]
            say("")
            say("✖ Chạy thử vẫn lỗi và không tự sửa được.")
            say("Dòng báo lỗi: " + (" | ".join(dict.fromkeys(errs))[-600:] if errs else "(không rõ)"))
            say("10 dòng cuối:")
            say("\n".join(lines[-10:]))
            say(f"Gửi file log này cho người hỗ trợ: {LOG}")
            return 1
    say("✖ Đã thử 8 lần vẫn lỗi. Gửi file log: " + str(LOG))
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit as e:
        if isinstance(e.code, str):
            say("✖ " + e.code)
            say(f"Log: {LOG}")
            sys.exit(1)
        raise
