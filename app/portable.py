"""Giữ MỌI thứ app ghi ra trong thư mục app (ổ bạn đặt app, vd D:) thay vì ổ C.
Import module này TRƯỚC khi import funasr / demucs / modelscope / huggingface / tempfile.

- cache/...   model, thư viện tải về, Python do uv tải
- cache/tmp   file tạm (thay cho C:\\Users\\<bạn>\\AppData\\Local\\Temp) — tự dọn file cũ hơn 1 ngày
- tools/...   ffmpeg, uv, Ollama bản riêng của app (được ưu tiên trước bản cài trên ổ C)
"""
import os
import shutil
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parent         # thư mục code (app/)
ROOT = APP.parent                             # thư mục gốc của app: .env, cache/, jobs/, web/, prompts/...
CACHE = ROOT / "cache"
TOOLS = ROOT / "tools"
TMP = CACHE / "tmp"

DIRS = {
    "UV_CACHE_DIR": CACHE / "uv",               # bộ nhớ đệm khi cài thư viện
    "UV_PYTHON_INSTALL_DIR": CACHE / "python",  # Python do uv tải
    "UV_PYTHON_BIN_DIR": CACHE / "python" / "bin",  # uv mặc định để lối tắt python ở C:\Users\<bạn>\.local\bin
    "UV_TOOL_DIR": CACHE / "uv-tools",
    "UV_TOOL_BIN_DIR": CACHE / "uv-tools" / "bin",
    "HF_HOME": CACHE / "huggingface",           # Seed-VC, VieNeu
    "HF_HUB_CACHE": CACHE / "huggingface" / "hub",
    "HUGGINGFACE_HUB_CACHE": CACHE / "huggingface" / "hub",   # tên cũ, thư viện cũ còn đọc
    "TRANSFORMERS_CACHE": CACHE / "huggingface" / "hub",
    "MODELSCOPE_CACHE": CACHE / "modelscope",   # FunASR (nhận dạng tiếng Trung)
    "TORCH_HOME": CACHE / "torch",              # Demucs (tách giọng)
    "XDG_CACHE_HOME": CACHE / "misc",           # yt-dlp và các thư viện kiểu Linux
    "PIP_CACHE_DIR": CACHE / "pip",
    "MPLCONFIGDIR": CACHE / "misc" / "matplotlib",   # Seed-VC dùng matplotlib
    "NUMBA_CACHE_DIR": CACHE / "misc" / "numba",     # librosa
    "TRITON_CACHE_DIR": CACHE / "misc" / "triton",
    "CUDA_CACHE_PATH": CACHE / "misc" / "nvidia",    # NVIDIA mặc định ghi vào %APPDATA%\NVIDIA\ComputeCache
    "OLLAMA_MODELS": CACHE / "ollama",          # model Ollama
}
# cờ cố định: không ghi gì ra ngoài thư mục app, không đọc cấu hình/thư viện lạ trên ổ C
FLAGS = {
    "UV_PYTHON_PREFERENCE": "only-managed",     # luôn dùng Python trong cache/python, bỏ qua Python cài trên máy
    "UV_PYTHON_INSTALL_BIN": "0",               # không tạo lối tắt python.exe ngoài thư mục app
    "UV_PYTHON_INSTALL_REGISTRY": "0",          # không đăng ký Python vào registry Windows
    "UV_NO_CONFIG": "1",                        # bỏ qua uv.toml trong %APPDATA% (cấu hình lạ → cài sai)
    "PYTHONNOUSERSITE": "1",                    # bỏ qua thư viện pip --user ở C:\Users\<bạn>\AppData\Roaming\Python
}
# thư mục chứa file chạy của công cụ riêng (thứ tự = ưu tiên)
TOOL_PATHS = [TOOLS / "ffmpeg" / "bin", TOOLS / "uv", TOOLS / "uv" / "bin", TOOLS / "ollama"]


def apply():
    # LUÔN ghi đè (kể cả khi Windows đã đặt sẵn biến trỏ về ổ C) → mọi thứ nằm trong thư mục app
    os.environ.update(FLAGS)
    for k, v in DIRS.items():
        os.environ[k] = str(v)
        v.mkdir(parents=True, exist_ok=True)
    for k in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "VIRTUAL_ENV", "CONDA_PREFIX", "PIP_TARGET", "PIP_PREFIX"):
        os.environ.pop(k, None)                 # biến của Python/conda khác trên máy → kéo thư viện lạ vào
    # File tạm: LUÔN đưa về thư mục app. TEMP mặc định của Windows nằm ở ổ C, các thư viện (tải model,
    # jieba, ffmpeg, Demucs…) ghi vào đó hàng GB → đầy ổ C, tải model đứng, lỗi khó hiểu.
    TMP.mkdir(parents=True, exist_ok=True)
    for k in ("TEMP", "TMP", "TMPDIR"):
        os.environ[k] = str(TMP)
    tempfile.tempdir = None                     # để tempfile tính lại theo TEMP mới
    # công cụ riêng của app đứng trước PATH hệ thống
    extra = [str(p) for p in TOOL_PATHS if p.exists()]
    if extra:
        os.environ["PATH"] = os.pathsep.join(extra + [os.environ.get("PATH", "")])


def clean_tmp(max_age_h: float = 24) -> int:
    """Xoá file / thư mục tạm cũ hơn max_age_h giờ trong cache/tmp. Trả số mục đã xoá."""
    n, cutoff = 0, time.time() - max_age_h * 3600
    for p in TMP.iterdir() if TMP.exists() else []:
        try:
            if p.stat().st_mtime < cutoff:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
                n += 1
        except OSError:
            pass                                # đang được dùng → để lần sau
    return n


def outside_paths() -> list[tuple[str, str]]:
    """Những thứ app dùng mà KHÔNG nằm trong thư mục app (để báo người dùng)."""
    root = ROOT.resolve()
    bad = []
    def chk(name, p):
        try:
            p = Path(p).resolve()
        except OSError:
            return
        if root != p and root not in p.parents:
            bad.append((name, str(p)))
    for k in DIRS:
        chk(k, os.environ.get(k, ""))
    for k in ("TEMP", "TMP"):
        chk(k, os.environ.get(k, ""))
    for venv in (ROOT / ".venv", ROOT / "seed-vc" / ".venv"):
        cfg = venv / "pyvenv.cfg"
        if cfg.exists():                        # Python gốc mà môi trường ảo trỏ tới
            for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.split("=")[0].strip() == "home":
                    chk(f"Python của {venv.relative_to(ROOT)}", line.split("=", 1)[1].strip())
    return bad


def disk_free_gb(path: Path = ROOT) -> float:
    return shutil.disk_usage(path).free / 2**30


apply()
