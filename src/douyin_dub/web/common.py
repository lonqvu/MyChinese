"""Dùng chung cho máy chủ: thư mục (jobs/, web/, .env), đọc / ghi JSON và .env, thông tin video."""
import json
import platform
import re
import subprocess
from pathlib import Path

from fastapi import HTTPException

from douyin_dub import paths


HERE = paths.ROOT                 # thư mục gốc (.env, jobs/, web/)


JOBS = HERE / "jobs"


JOBS.mkdir(exist_ok=True)


WEB = HERE / "web"


ENV_FILE = HERE / ".env"


COOKIES_FILE = HERE / "cookies.txt"   # cookie Douyin dán trong Cài đặt — dùng cho mọi link (cả gửi qua Telegram)


IS_WIN = platform.system() == "Windows"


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


def save_env(e: dict):
    ENV_FILE.write_text("\n".join(f"{k}={v}" for k, v in e.items()) + "\n", encoding="utf-8")
