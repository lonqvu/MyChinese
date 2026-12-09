"""Giữ mọi model và bộ nhớ đệm trong thư mục app (<app>/cache) thay vì ổ C.
Import module này TRƯỚC khi import funasr / demucs / modelscope / huggingface."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "cache"

DIRS = {
    "UV_CACHE_DIR": CACHE / "uv",               # bộ nhớ đệm khi cài thư viện
    "UV_PYTHON_INSTALL_DIR": CACHE / "python",  # Python do uv tải
    "HF_HOME": CACHE / "huggingface",           # Seed-VC, VieNeu
    "MODELSCOPE_CACHE": CACHE / "modelscope",   # FunASR (nhận dạng tiếng Trung)
    "TORCH_HOME": CACHE / "torch",              # Demucs (tách giọng)
    "XDG_CACHE_HOME": CACHE / "misc",
    "PIP_CACHE_DIR": CACHE / "pip",
}


def apply():
    os.environ.setdefault("UV_PYTHON_PREFERENCE", "only-managed")   # luôn dùng Python nằm trong cache/python
    for k, v in DIRS.items():
        if not os.environ.get(k):               # biến người dùng tự đặt thì giữ nguyên
            os.environ[k] = str(v)
            v.mkdir(parents=True, exist_ok=True)


apply()
