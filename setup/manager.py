"""Quản lý cài đặt Douyin Dub — MỘT file duy nhất cho mọi việc cài / sửa / kiểm tra / dọn dẹp.

Chạy qua menu DouyinDub.bat (hoặc douyin.sh). Gọi tay:
    uv run --no-project --python 3.11 setup/manager.py <lệnh> [tuỳ chọn]

Lệnh:
    ensure            Kiểm tra nhanh; chỉ cài khi thư viện chưa đúng bản khoá (dùng mỗi lần mở app)
    install           Cài / sửa thư viện chính cho đúng bản khoá (làm lại bao nhiêu lần cũng được)
    seedvc            Cài / sửa Seed-VC (giọng giống người gốc) + chạy thử đổi giọng thật
    vieneu on|off     Bật / tắt VieNeu-TTS (giọng đọc mặc định, chạy trên máy; mặc định bật)
    ytdlp             Cập nhật trình tải video (yt-dlp) lên bản mới nhất
    check             Kiểm tra máy: GPU, ffmpeg, thư viện, API key, Seed-VC
    models [--seedvc] Tải sẵn model
    clean             Dọn file tạm + bộ nhớ đệm cài đặt
    freeze            Xuất danh sách thư viện đang cài (gửi khi cần hỗ trợ)
    start             ensure rồi mở giao diện web
    dub <video> ...   ensure rồi dịch 1 video bằng dòng lệnh
    lock              (dành cho dev) tạo lại các file khoá trong setup/lock từ *.in
Tuỳ chọn chung:  --cuda cu126   (driver NVIDIA cũ; mặc định cu128, chạy được cả RTX 50xx)

VÌ SAO KHÔNG CÒN LỖI CÀI LẶP LẠI
- Mọi thư viện được KHOÁ đúng phiên bản (setup/lock/*.txt), cài bằng `uv pip sync`: môi trường luôn giống hệt file khoá,
  gói thừa bị gỡ, gói thiếu được thêm, gói đúng rồi thì bỏ qua. Không còn chuyện cài gói này làm hỏng gói khác.
- Cài xong ghi "dấu" (.venv/douyin_install.json). Lần mở sau thấy dấu khớp thì KHÔNG cài gì, mở app ngay.
- Bộ nhớ đệm và môi trường cùng nằm trong thư mục app → uv dùng hardlink: torch (~3GB) của app chính và Seed-VC
  dùng chung 1 bản trên đĩa thay vì 2.
- File này chỉ dùng thư viện chuẩn của Python, nên chạy được cả khi môi trường đang hỏng.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "setup" / "lock"
sys.path.insert(0, str(ROOT / "src"))             # code app: src/douyin_dub
from douyin_dub import paths  # noqa: E402  (cache, file tạm, tools/ nằm trong thư mục app — chỉ dùng thư viện chuẩn)

IS_WIN = platform.system() == "Windows"
OS_TAG = "windows" if IS_WIN else "linux"
CACHE = ROOT / "cache"
CONFIG = CACHE / "install.json"                 # lựa chọn của bạn: cuda, vieneu, yt-dlp mới, thư viện Seed-VC bổ sung
LOG = CACHE / "install.log"
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")
STAMP = VENV / "douyin_install.json"
SV = ROOT / "seed-vc"
SPY = SV / (".venv/Scripts/python.exe" if IS_WIN else ".venv/bin/python")
SV_STAMP = SV / ".venv" / "douyin_install.json"
PYVER = "3.11"
TORCH_PKGS = ("torch", "torchaudio", "torchvision")
# Seed-VC ghim đúng 1 bản mã nguồn → không bị upstream đổi code làm hỏng
SEEDVC_COMMIT = "51383efd921027683c89e5348211d93ff12ac2a8"

os.environ.setdefault("UV_LINK_MODE", "hardlink")       # torch dùng chung giữa 2 môi trường, không tốn gấp đôi
os.environ["UV_PYTHON_PREFERENCE"] = "only-managed"
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


# ================================================================== tiện ích
def say(msg: str = "") -> None:
    print(msg, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


class Fail(Exception):
    """Lỗi đã giải thích rõ cho người dùng (không in traceback)."""


def run(cmd, cwd=None, timeout=None, quiet=False) -> tuple[int, str]:
    """Chạy lệnh, in log, trả (mã thoát, toàn bộ output)."""
    cmd = [str(c) for c in cmd]
    if not quiet:
        say("$ " + " ".join(cmd)[:240])
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    try:
        p = subprocess.Popen(cmd, cwd=cwd or ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", env=env)
    except FileNotFoundError as e:
        return 127, f"Không chạy được {cmd[0]}: {e}"
    out, t0 = [], time.time()
    for line in p.stdout:
        line = line.rstrip()
        out.append(line)
        if not quiet:
            say("   " + line)
        if timeout and time.time() - t0 > timeout:
            p.kill()
            out.append(f"[quá {timeout}s, đã dừng]")
            break
    p.wait()
    return p.returncode, "\n".join(out)


def uv_exe() -> str:
    for c in [paths.TOOLS / "uv" / "uv.exe", paths.TOOLS / "uv" / "bin" / "uv.exe",
              paths.TOOLS / "uv" / "uv", paths.TOOLS / "uv" / "bin" / "uv"]:
        if c.exists():
            return str(c)
    found = shutil.which("uv")
    if found:
        return found
    for c in [Path(sys.executable).parent / "uv.exe", Path(sys.executable).parent / "uv"]:   # gói uv trong .venv
        if c.exists():
            return str(c)
    raise Fail("Không thấy uv. Chạy lại DouyinDub.bat (nó tự tải uv), hoặc cài: https://docs.astral.sh/uv/")


def uv(*args) -> list:
    return [uv_exe(), *args]


def load_config() -> dict:
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    cfg.setdefault("cuda", "cu128")
    cfg.setdefault("vieneu", True)
    if not cfg.get("vieneu_default_on"):     # bản cũ mặc định tắt VieNeu → bật 1 lần cho mọi máy; tắt lại: menu 5
        cfg["vieneu"] = True
        cfg["vieneu_default_on"] = True
    cfg.setdefault("overrides", {})          # {"yt-dlp": "2027.1.5"} — bản mới hơn bản khoá, do bạn chủ động cập nhật
    cfg.setdefault("seedvc_extra", [])       # thư viện Seed-VC đòi thêm khi chạy (tự phát hiện)
    return cfg


def save_config(cfg: dict) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def lock_file(name: str) -> Path:
    f = LOCK / f"{name}-{OS_TAG}.txt"
    if not f.exists():
        raise Fail(f"Thiếu file khoá {f}. Tải lại source đầy đủ.")
    return f


def build_requirements(name: str, cfg: dict, extra: list[str] = ()) -> str:
    """Nội dung file đưa cho `uv pip sync`: file khoá + torch đúng bản CUDA + bản cập nhật bạn đã chọn."""
    lines = []
    if IS_WIN:
        lines.append(f"--extra-index-url https://download.pytorch.org/whl/{cfg['cuda']}")
    for line in lock_file(name).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pkg = re.split(r"[=<>!~;\s\[]", line)[0].lower()
        if pkg in cfg["overrides"]:
            line = f"{pkg}=={cfg['overrides'][pkg]}"
        elif IS_WIN and pkg in TORCH_PKGS and "+" not in line:
            line = re.sub(r"==([\w.]+)", rf"==\1+{cfg['cuda']}", line, count=1)   # bản GPU (Windows trên PyPI chỉ có CPU)
        lines.append(line)
    lines += list(extra)
    return "\n".join(lines) + "\n"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def read_stamp(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def python_ok(py: Path) -> bool:
    if not py.exists():
        return False
    try:
        return subprocess.run([str(py), "-c", "import sys"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def make_venv(path: Path, py: Path) -> None:
    if python_ok(py):
        return
    if path.exists():
        say(f"! Môi trường {path} hỏng (thường do chuyển thư mục app) → tạo lại")
        shutil.rmtree(path, ignore_errors=True)
    rc, _ = run(uv("venv", path, "--python", PYVER))
    if rc != 0 or not python_ok(py):
        raise Fail(f"Không tạo được môi trường Python {PYVER} ở {path} (xem log ở trên). Kiểm tra mạng rồi chạy lại.")


def sync(py: Path, req_text: str, label: str) -> None:
    """Đưa môi trường về ĐÚNG file khoá. Lỗi mạng thì thử lại 3 lần (gói đã tải nằm trong cache, không tải lại)."""
    req = CACHE / f"sync-{label}.txt"
    req.parent.mkdir(parents=True, exist_ok=True)
    req.write_text(req_text, encoding="utf-8")
    env_bak = os.environ.get("UV_INDEX_STRATEGY")
    os.environ["UV_INDEX_STRATEGY"] = "unsafe-best-match"     # torch lấy từ kho PyTorch, còn lại từ PyPI, đúng bản ghim
    try:
        for attempt in range(1, 4):
            rc, out = run(uv("pip", "sync", "--python", py, req))
            if rc == 0:
                return
            if attempt < 3 and re.search(r"timed out|connection|reset|network|temporar|EOF|503|502|tunnel", out, re.I):
                say(f"! Lỗi mạng khi tải, thử lại ({attempt}/3) — gói đã tải xong không phải tải lại")
                time.sleep(5)
                continue
            if re.search(r"Access is denied|being used by another process|os error 32|os error 5", out, re.I):
                raise Fail("Có file thư viện đang bị khoá: TẮT app Douyin Dub (và cửa sổ Python khác) rồi chạy lại.")
            if re.search(r"No space|os error 112|disk full", out, re.I):
                raise Fail("Ổ đĩa đầy. Chọn mục Dọn dẹp trong menu hoặc giải phóng ổ rồi chạy lại.")
            raise Fail("Cài thư viện lỗi (dòng lỗi ngay phía trên). Gửi file log: " + str(LOG))
    finally:
        if env_bak is None:
            os.environ.pop("UV_INDEX_STRATEGY", None)
        else:
            os.environ["UV_INDEX_STRATEGY"] = env_bak


GPU_TEST = ("import torch; ok = torch.cuda.is_available()\n"
            "if ok:\n"
            "    x = torch.randn(64, device='cuda')\n"
            "    (x * 1j).exp().abs().sum().item()   # phép số phức: bắt lỗi kernel không hợp card\n"
            "    torch.stft(x.repeat(64), 32, return_complex=True).abs().sum().item()\n"
            "print('@@', torch.__version__, ok, torch.cuda.get_device_name(0) if ok else '-')")


def gpu_test(py: Path) -> str:
    rc, out = run([py, "-c", GPU_TEST], quiet=True)
    m = re.search(r"@@ (\S+) (\S+) (.*)", out)
    if rc != 0 or not m:
        raise Fail("torch không chạy được:\n" + "\n".join(out.splitlines()[-6:]) +
                   "\n→ Cập nhật driver NVIDIA bản mới nhất. Driver cũ: chạy lại với --cuda cu126.")
    if m.group(2) != "True":
        return f"torch {m.group(1)}, KHÔNG thấy GPU → chạy CPU (rất chậm). Kiểm tra driver NVIDIA."
    return f"torch {m.group(1)}, GPU {m.group(3).strip()} — chạy thử OK"


# ================================================================== app chính
APP_IMPORTS = "import fastapi, uvicorn, numpy, soundfile, requests, dotenv, yt_dlp, edge_tts, demucs, funasr, cv2"


def main_req(cfg: dict) -> str:
    return build_requirements("app-vieneu" if cfg["vieneu"] else "app", cfg)


def main_ready(cfg: dict) -> bool:
    st = read_stamp(STAMP)
    return python_ok(PY) and st.get("digest") == digest(main_req(cfg))


def install_main(cfg: dict, force=False) -> None:
    req = main_req(cfg)
    if not force and main_ready(cfg):
        say("✓ Thư viện chính đã đúng bản khoá — không cần cài")
        return
    say(f"… Cài thư viện chính (CUDA {cfg['cuda']}{', có VieNeu' if cfg['vieneu'] else ''}). "
        "Lần đầu tải ~3GB, các lần sau chỉ cài phần thay đổi.")
    STAMP.unlink(missing_ok=True)
    make_venv(VENV, PY)
    sync(PY, req, "app")
    rc, out = run([PY, "-c", APP_IMPORTS + "; print('@@OK')"], quiet=True)
    if "@@OK" not in out:
        raise Fail("Cài xong nhưng nạp thư viện lỗi:\n" + "\n".join(out.splitlines()[-8:]))
    say("✓ " + gpu_test(PY))
    STAMP.write_text(json.dumps({"digest": digest(req), "at": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
    env = ROOT / ".env"
    if not env.exists():
        shutil.copy(ROOT / ".env.example", env)
    say("✓ Thư viện chính sẵn sàng")


# ================================================================== Seed-VC
SEEDVC_IMPORTS = ("import torch, torchaudio, yaml, librosa, numpy, soundfile, scipy, munch, einops, transformers, huggingface_hub; "
                  "import hf_utils, inference; "
                  "from modules.commons import *; from modules.rmvpe import RMVPE; from modules.campplus.DTDNN import CAMPPlus; "
                  "from modules.bigvgan import bigvgan; from modules.hifigan.generator import HiFTGenerator; "
                  "from modules.audio import mel_spectrogram; from transformers import AutoFeatureExtractor, WhisperModel; "
                  "print('@@IMPORT_OK')")
PIP_NAME = {"yaml": "pyyaml", "cv2": "opencv-python", "sklearn": "scikit-learn", "PIL": "pillow",
            "dac": "descript-audio-codec", "audiotools": "descript-audiotools", "google": "protobuf",
            "skimage": "scikit-image", "attr": "attrs", "dotenv": "python-dotenv"}


def seedvc_installed() -> bool:
    return python_ok(SPY) and (SV / "inference.py").exists() and bool(read_stamp(SV_STAMP).get("tested"))


def seedvc_source() -> None:
    mark = SV / ".douyin_commit"
    if (SV / "inference.py").exists() and mark.exists() and mark.read_text().strip() == SEEDVC_COMMIT:
        say("✓ Mã nguồn Seed-VC đúng bản")
        return
    say(f"… Tải mã nguồn Seed-VC (bản {SEEDVC_COMMIT[:7]})")
    import urllib.request
    url = f"https://github.com/Plachtaa/seed-vc/archive/{SEEDVC_COMMIT}.zip"
    try:
        with urllib.request.urlopen(url, timeout=300) as r:
            data = r.read()
    except OSError as e:
        raise Fail(f"Không tải được Seed-VC từ GitHub ({e}). Kiểm tra mạng / bật VPN rồi chạy lại.")
    venv_keep = None
    if (SV / ".venv").exists():                   # giữ môi trường cũ, chỉ thay mã nguồn
        venv_keep = ROOT / "cache" / "seedvc_venv_keep"
        shutil.rmtree(venv_keep, ignore_errors=True)
        shutil.move(str(SV / ".venv"), str(venv_keep))
    shutil.rmtree(SV, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        top = z.namelist()[0].split("/")[0]
        z.extractall(ROOT)
    (ROOT / top).rename(SV)
    if venv_keep:
        shutil.move(str(venv_keep), str(SV / ".venv"))
    mark.write_text(SEEDVC_COMMIT)
    say("✓ Đã tải mã nguồn")


def seedvc_self_test() -> tuple[bool, str]:
    """Đổi giọng thật 1 đoạn 2 giây (đúng lệnh app dùng). Lần đầu tự tải model ~1GB."""
    tmp = CACHE / "seedvc_test"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    wav = tmp / "a.wav"
    rc, out = run([SPY, "-c", "import numpy as np, soundfile as sf, sys; "
                   "t=np.linspace(0,2,44100,endpoint=False); "
                   "sf.write(sys.argv[1], (0.2*np.sin(2*np.pi*(180+40*np.sin(3*t))*t)).astype('float32'), 22050)", wav])
    if rc != 0:
        return False, out
    rc, out = run([SPY, "inference.py", "--source", wav, "--target", wav, "--output", tmp, "--diffusion-steps", "4",
                   "--f0-condition", "True", "--auto-f0-adjust", "True", "--fp16", "True"], cwd=SV, timeout=1800)
    return rc == 0 and any(p.suffix == ".wav" and p.name != "a.wav" for p in tmp.iterdir()), out


def install_seedvc(cfg: dict) -> None:
    say(f"=== Seed-VC  {time.strftime('%Y-%m-%d %H:%M')}")
    seedvc_source()
    make_venv(SV / ".venv", SPY)
    for attempt in range(1, 6):
        req = build_requirements("seedvc", cfg, cfg["seedvc_extra"])
        st = read_stamp(SV_STAMP)
        if st.get("digest") != digest(req):
            say("… Cài thư viện Seed-VC theo bản khoá (torch dùng chung với app chính, không tải lại)")
            SV_STAMP.unlink(missing_ok=True)
            sync(SPY, req, "seedvc")
        say("✓ " + gpu_test(SPY))
        say(f"… Kiểm tra thư viện Seed-VC (lần {attempt})")
        rc, out = run([SPY, "-c", SEEDVC_IMPORTS], cwd=SV, quiet=True)
        ok = "@@IMPORT_OK" in out
        if ok:
            say("✓ Nạp đủ thư viện. Chạy thử đổi giọng 2 giây (lần đầu tải model ~1GB)…")
            ok, out = seedvc_self_test()
        if ok:
            SV_STAMP.write_text(json.dumps({"digest": digest(req), "tested": True,
                                            "at": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
            say("\n==============================================\n  ✓ SEED-VC CHẠY ĐƯỢC.\n"
                "==============================================")
            return
        m = re.findall(r"No module named '([\w\.]+)'", out)
        if m:                                       # thư viện Seed-VC dùng nhưng file khoá chưa có → thêm, KHÔNG đổi bản gói khác
            mod = m[-1].split(".")[0]
            pkg = PIP_NAME.get(mod, mod.replace("_", "-"))
            if pkg not in cfg["seedvc_extra"]:
                say(f"! Seed-VC cần thêm '{pkg}' → thêm vào danh sách rồi cài lại (báo dev để đưa vào file khoá)")
                cfg["seedvc_extra"].append(pkg)
                save_config(cfg)
                continue
        if re.search(r"huggingface\.co", out) and re.search(
                r"ProxyError|ConnectionError|ConnectTimeout|Max retries|timed out|LocalEntryNotFoundError|getaddrinfo", out):
            raise Fail("Thư viện đã đủ, nhưng không tải được model Seed-VC từ huggingface.co (mạng chặn). Bật VPN rồi chạy lại.")
        if re.search(r"nvrtc|jiterator|no kernel image|CUDA error|sm_\d+ is not compatible", out):
            raise Fail("Lỗi CUDA khi đổi giọng. Cập nhật driver NVIDIA bản mới nhất rồi chạy lại.")
        errs = [l.strip() for l in out.splitlines() if re.search(r"^\s*\w*(Error|Exception)\b.*:|error:", l)]
        raise Fail("Chạy thử Seed-VC lỗi: " + (" | ".join(dict.fromkeys(errs))[-600:] if errs else "\n".join(out.splitlines()[-10:]))
                   + f"\nGửi file log: {LOG}")
    raise Fail(f"Đã thử 5 lần vẫn lỗi. Gửi file log: {LOG}")


# ================================================================== các lệnh khác
def cmd_ytdlp(cfg: dict) -> None:
    """yt-dlp phải cập nhật thường xuyên (Douyin đổi web liên tục) → lấy bản mới nhất, ghi nhớ để lần sau không bị hạ về."""
    install_main(cfg)
    rc, out = run(uv("pip", "install", "--python", PY, "--upgrade", "--no-deps", "yt-dlp"))
    if rc != 0:
        raise Fail("Cập nhật yt-dlp lỗi (xem phía trên).")
    rc, ver = run([PY, "-c", "import yt_dlp.version as v; print(v.__version__)"], quiet=True)
    cfg["overrides"]["yt-dlp"] = ver.strip().splitlines()[-1]
    save_config(cfg)
    STAMP.write_text(json.dumps({"digest": digest(main_req(cfg)), "at": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
    say(f"✓ yt-dlp {cfg['overrides']['yt-dlp']}")


def cmd_vieneu(cfg: dict, on: bool) -> None:
    cfg["vieneu"] = on
    save_config(cfg)
    install_main(cfg)
    ensure_vieneu_model(cfg)
    say("✓ Đã " + ("bật" if on else "tắt") + " VieNeu-TTS")


VIENEU_MODEL_DIR = CACHE / "huggingface" / "hub" / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"


def ensure_vieneu_model(cfg: dict) -> None:
    """VieNeu đang bật mà chưa tải model → tải ngay lúc mở app (1 lần, ~600MB), để video đầu tiên khỏi đứng chờ.
    Dùng đúng đường nạp của app (GPU, lỗi thì CPU). Lỗi chỉ cảnh báo: app vẫn chạy, giọng đọc lùi về Edge."""
    if not cfg.get("vieneu") or (VIENEU_MODEL_DIR / "snapshots").is_dir():
        return
    say("… Tải giọng đọc VieNeu lần đầu (~600MB, chỉ 1 lần)…")
    r = subprocess.call([str(PY), "-c", "from douyin_dub.voice import library; library.vieneu_engine()"],
                        cwd=ROOT, env=paths.python_env())
    say("✓ VieNeu sẵn sàng" if r == 0 else "! Chưa tải được VieNeu (mạng?) — tạm đọc bằng Edge, lần mở sau tự thử lại")


def in_venv(args: list[str]) -> int:
    """Chạy lại chính file này bằng Python của .venv (để kiểm tra / tải model cần torch, funasr…)."""
    return subprocess.call([str(PY), __file__, *args])


def cmd_check() -> int:
    import importlib
    problems = 0

    def line(icon, name, detail=""):
        nonlocal problems
        problems += icon == "❌"
        print(f"{icon} {name:<22} {detail}")

    print(f"\nPython {sys.version.split()[0]}  ({sys.executable})")
    st = read_stamp(STAMP)
    line("✅" if st else "❌", "Thư viện chính", f"đúng bản khoá, cài lúc {st['at']}" if st else "chưa cài xong → chọn Cài / sửa")
    try:
        import torch
        if torch.cuda.is_available():
            p = torch.cuda.get_device_properties(0)
            vram = p.total_memory / 1024 ** 3
            line("✅", "GPU", f"{p.name}, {vram:.1f} GB VRAM, torch {torch.__version__}")
            if vram < 6:
                line("⚠️ ", "VRAM", "dưới 6GB: Demucs/Seed-VC có thể thiếu bộ nhớ → DEVICE=cpu cho bước lỗi")
        else:
            line("❌", "GPU", f"torch {torch.__version__} không thấy CUDA → cập nhật driver NVIDIA")
    except ImportError:
        line("❌", "torch", "chưa cài")
    if shutil.which("ffmpeg"):
        flt = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        line("✅", "ffmpeg", shutil.which("ffmpeg"))
        if "subtitles" not in flt:
            line("❌", "ffmpeg subtitles", "ffmpeg thiếu libass → không burn được phụ đề")
    else:
        line("❌", "ffmpeg", "chưa có")
    for mod, why in [("demucs", "tách giọng"), ("funasr", "nhận dạng tiếng Trung"), ("edge_tts", "giọng edge"),
                     ("piper", "giọng piper"), ("parselmouth", "ngữ điệu"), ("rapidocr_onnxruntime", "dò phụ đề Trung"),
                     ("anthropic", "LLM Claude"), ("openai", "LLM GPT"), ("yt_dlp", "tải video")]:
        try:
            importlib.import_module(mod)
            line("✅", mod, why)
        except Exception as e:  # noqa: BLE001
            line("❌", mod, f"{why} — lỗi {type(e).__name__}: {e}"[:110])
    line("✅" if load_config()["vieneu"] else "➖", "VieNeu", "bật" if load_config()["vieneu"] else "tắt — giọng đọc dùng Edge (bật lại: menu 5)")
    env = {}
    try:
        from dotenv import dotenv_values
        env = dotenv_values(ROOT / ".env")
    except ImportError:
        pass
    prov = env.get("LLM_PROVIDER") or "claude_code"
    key = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(prov)
    if key:
        line("✅" if env.get(key) else "❌", f"LLM {prov}", f"{key} {'đã đặt' if env.get(key) else 'CHƯA đặt'}")
    else:
        line("➖", f"LLM {prov}", "kiểm tra trong giao diện: Cài đặt")
    line("✅" if seedvc_installed() else "➖", "Seed-VC", "đã cài + chạy thử OK" if seedvc_installed() else "chưa cài (chỉ cần cho giọng giống người gốc)")
    size = sum(f.stat().st_size for f in CACHE.rglob("*") if f.is_file()) / 2**30 if CACHE.exists() else 0
    print(f"\nBộ nhớ đệm + model: {CACHE} ({size:.1f} GB) · ổ còn trống {paths.disk_free_gb():.1f} GB")
    print("Sẵn sàng!" if not problems else f"Còn {problems} lỗi (dòng ❌).")
    return 1 if problems else 0


def cmd_models(with_seedvc: bool) -> int:
    def step(name, fn):
        print(f"\n=== {name}", flush=True)
        try:
            fn()
            print("    ✅ xong")
        except Exception as e:  # noqa: BLE001
            print(f"    ❌ lỗi: {type(e).__name__}: {e}")

    def funasr_models():
        from funasr import AutoModel
        for m in ["paraformer-zh", "fsmn-vad", "ct-punc", "cam++", "iic/SenseVoiceSmall"]:
            print(f"    - {m}", flush=True)
            AutoModel(model=m, disable_update=True)

    def demucs_model():
        from demucs.pretrained import get_model
        get_model("htdemucs")
        get_model("htdemucs_ft")      # bản tách sạch hơn, app tự dùng khi lồng tiếng trên GPU (~320MB)

    def piper_voice():
        (ROOT / "models").mkdir(exist_ok=True)
        subprocess.run([sys.executable, "-m", "piper.download_voices", "vi_VN-vais1000-medium",
                        "--data-dir", str(ROOT / "models")], check=True)

    def ocr_model():
        from rapidocr_onnxruntime import RapidOCR
        RapidOCR()

    step("FunASR (nhận dạng tiếng Trung, tách người nói, cảm xúc)", funasr_models)
    step("Demucs htdemucs + htdemucs_ft (tách giọng / nhạc nền)", demucs_model)
    step("Piper giọng tiếng Việt", piper_voice)
    step("RapidOCR (dò phụ đề Trung)", ocr_model)
    if load_config().get("vieneu"):
        def vieneu_model():
            from vieneu import Vieneu
            Vieneu().infer("Xin chào.", voice="Hải Đăng")      # tải model + giọng có sẵn (~600MB), chạy thử 1 câu
        step("VieNeu-TTS v3 Turbo (giọng đọc tiếng Việt chạy trên máy)", vieneu_model)
    if with_seedvc:
        def seedvc_model():
            ok, out = seedvc_self_test()
            if not ok:
                raise RuntimeError("chạy thử Seed-VC lỗi — chọn mục Cài / sửa Seed-VC trong menu")
        step("Seed-VC (chạy thử 1 lần để tự tải model)", seedvc_model)
    return 0


def folder_gb(p: Path) -> float:
    if not p.exists():
        return 0.0
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 2**30


def cmd_clean() -> None:
    before = paths.disk_free_gb()
    say(f"… Dọn file tạm ({paths.TMP})")
    shutil.rmtree(paths.TMP, ignore_errors=True)
    paths.TMP.mkdir(parents=True, exist_ok=True)
    for d in ["sync-app.txt", "sync-seedvc.txt", "seedvc_test", "seedvc_venv_keep", "pip"]:
        p = CACHE / d
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    say("… Dọn bộ nhớ đệm cài đặt (chỉ xoá gói không còn dùng; gói đang dùng vẫn giữ để cài lại không phải tải)")
    try:
        run(uv("cache", "prune"))
    except Fail as e:
        say(str(e))
    for name, p in [("Bộ nhớ đệm cài đặt (uv)", CACHE / "uv"), ("Model nhận dạng (modelscope)", CACHE / "modelscope"),
                    ("Model HuggingFace (Seed-VC)", CACHE / "huggingface"), ("Model Ollama", CACHE / "ollama"),
                    ("Môi trường app (.venv)", VENV), ("Seed-VC", SV), ("Dự án đã dịch (jobs)", ROOT / "jobs")]:
        say(f"   {name:<32} {folder_gb(p):6.1f} GB")
    say(f"✓ Xong. Ổ còn trống {paths.disk_free_gb():.1f} GB (trước: {before:.1f} GB)")
    say("  Muốn giải phóng thêm: xoá dự án cũ trong giao diện, hoặc xoá model Ollama không dùng.")


def cmd_freeze() -> None:
    out = CACHE / f"freeze-{time.strftime('%Y%m%d-%H%M')}.txt"
    parts = []
    for label, py in [("app", PY), ("seed-vc", SPY)]:
        if python_ok(py):
            rc, txt = run(uv("pip", "freeze", "--python", py), quiet=True)
            parts.append(f"# {label}\n{txt}\n")
    out.write_text(f"# {platform.platform()}  config={json.dumps(load_config())}\n" + "\n".join(parts), encoding="utf-8")
    say(f"✓ Đã lưu {out}")


def cmd_lock() -> None:
    """(dev) Tạo lại file khoá cho Windows + Linux từ setup/lock/*.in. Chạy được trên máy bất kỳ có uv."""
    targets = {"windows": "x86_64-pc-windows-msvc", "linux": "x86_64-manylinux_2_28"}
    sets = {"app": ["app.in"], "app-vieneu": ["app.in", "vieneu.in"], "seedvc": ["seedvc.in"]}
    for name, ins in sets.items():
        for tag, plat in targets.items():
            out = LOCK / f"{name}-{tag}.txt"
            # khoá lần trước được dùng làm gợi ý → chỉ đổi bản khi .in đổi (không tự nhảy lên bản mới)
            rc, txt = run(uv("pip", "compile", *[LOCK / i for i in ins], "--python-version", PYVER, "--python-platform", plat,
                             "--no-header", "--no-annotate", "-o", out))
            if rc != 0:
                raise Fail(f"Không khoá được {name} cho {tag}")
            body = out.read_text(encoding="utf-8")
            out.write_text(f"# File khoá — KHÔNG sửa tay. Tạo lại: manager.py lock   ({' + '.join(ins)}, {tag}, Python {PYVER})\n"
                           + body, encoding="utf-8")
    say("✓ Đã tạo lại file khoá")


# ================================================================== main
def main() -> int:
    ap = argparse.ArgumentParser(description="Cài đặt / sửa / dọn dẹp Douyin Dub")
    ap.add_argument("cmd", choices=["ensure", "install", "seedvc", "vieneu", "ytdlp", "check", "models", "clean",
                                    "freeze", "start", "dub", "lock", "status"])
    ap.add_argument("rest", nargs=argparse.REMAINDER)
    ap.add_argument("--cuda", choices=["cu118", "cu126", "cu128"], help="bản CUDA của torch (mặc định cu128)")
    a = ap.parse_args()
    cfg = load_config()
    if a.cuda and a.cuda != cfg["cuda"]:
        cfg["cuda"] = a.cuda
        save_config(cfg)
    if a.cmd in ("install", "seedvc", "vieneu", "ytdlp", "clean"):
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"\n===== {a.cmd} {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    try:
        if a.cmd == "ensure":
            if not main_ready(cfg):
                install_main(cfg)
            ensure_vieneu_model(cfg)
        elif a.cmd == "install":
            install_main(cfg, force=True)
        elif a.cmd == "seedvc":
            install_main(cfg)
            install_seedvc(cfg)
        elif a.cmd == "vieneu":
            cmd_vieneu(cfg, (a.rest[:1] or ["on"])[0] != "off")
        elif a.cmd == "ytdlp":
            cmd_ytdlp(cfg)
        elif a.cmd == "check":
            if Path(sys.prefix).resolve() != VENV.resolve():
                if not python_ok(PY):
                    raise Fail("Chưa cài thư viện chính → chọn Cài / sửa thư viện trong menu.")
                return in_venv(["check"])
            return cmd_check()
        elif a.cmd == "models":
            if Path(sys.prefix).resolve() != VENV.resolve():
                install_main(cfg) if not main_ready(cfg) else None
                return in_venv(["models", *a.rest])
            return cmd_models("--seedvc" in a.rest)
        elif a.cmd == "clean":
            cmd_clean()
        elif a.cmd == "freeze":
            cmd_freeze()
        elif a.cmd == "lock":
            cmd_lock()
        elif a.cmd == "status":                     # cho giao diện web: trạng thái các thành phần
            print(json.dumps({"main": main_ready(cfg), "seedvc": seedvc_installed(), "vieneu": cfg["vieneu"],
                              "cuda": cfg["cuda"]}))
        elif a.cmd == "start":
            if not main_ready(cfg):
                install_main(cfg)
            ensure_vieneu_model(cfg)
            say("Đang mở Douyin Dub… (đóng cửa sổ này để tắt)")
            return subprocess.call([str(PY), "-m", "douyin_dub.web", *a.rest], cwd=ROOT, env=paths.python_env())
        elif a.cmd == "dub":
            if not a.rest:
                raise Fail("Cách dùng: dub <video.mp4 hoặc link> [--burn-subs] [--tts vc|eleven|edge]")
            if not main_ready(cfg):
                install_main(cfg)
            src = a.rest[0]
            out = ["--out", str(ROOT / "jobs" / Path(src).stem)] if "--out" not in a.rest else []
            return subprocess.call([str(PY), "-m", "douyin_dub.pipeline", *a.rest, *out], cwd=ROOT,
                                   env=paths.python_env())
        return 0
    except Fail as e:
        say("\n✖ " + str(e))
        return 1
    except KeyboardInterrupt:
        say("\nĐã dừng.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
