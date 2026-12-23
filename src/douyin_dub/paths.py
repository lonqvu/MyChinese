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

PKG = Path(__file__).resolve().parent         # thư mục code: src/douyin_dub/
SRC = PKG.parent                              # src/ — đặt vào PYTHONPATH khi chạy các tiến trình con
ROOT = SRC.parent                             # thư mục gốc của app: .env, cache/, jobs/, web/, prompts/...
CACHE = ROOT / "cache"
TOOLS = ROOT / "tools"
TMP = CACHE / "tmp"

DIRS = {
    "UV_CACHE_DIR": CACHE / "uv",               # bộ nhớ đệm khi cài thư viện
    "UV_PYTHON_INSTALL_DIR": CACHE / "python",  # Python do uv tải
    "HF_HOME": CACHE / "huggingface",           # Seed-VC, VieNeu
    "MODELSCOPE_CACHE": CACHE / "modelscope",   # FunASR (nhận dạng tiếng Trung)
    "TORCH_HOME": CACHE / "torch",              # Demucs (tách giọng)
    "XDG_CACHE_HOME": CACHE / "misc",
    "PIP_CACHE_DIR": CACHE / "pip",
    "OLLAMA_MODELS": CACHE / "ollama",          # model Ollama
}
# thư mục chứa file chạy của công cụ riêng (thứ tự = ưu tiên)
TOOL_PATHS = [TOOLS / "ffmpeg" / "bin", TOOLS / "uv", TOOLS / "uv" / "bin", TOOLS / "ollama"]


def apply():
    os.environ.setdefault("UV_PYTHON_PREFERENCE", "only-managed")   # luôn dùng Python nằm trong cache/python
    for k, v in DIRS.items():
        if not os.environ.get(k):               # biến người dùng tự đặt thì giữ nguyên
            os.environ[k] = str(v)
            v.mkdir(parents=True, exist_ok=True)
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


def disk_free_gb(path: Path = ROOT) -> float:
    return shutil.disk_usage(path).free / 2**30


def python_env() -> dict:
    """Biến môi trường cho tiến trình Python con (pipeline, kiểm tra giọng…): thấy được gói douyin_dub trong src/."""
    old = os.environ.get("PYTHONPATH", "")
    return dict(os.environ, PYTHONPATH=os.pathsep.join([str(SRC)] + ([old] if old else [])))


apply()
