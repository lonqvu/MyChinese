"""[2] Tách giọng nói / nhạc nền (Demucs)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from douyin_dub.pipeline.config import DEMUCS_MODEL, DEVICE, SR
from douyin_dub.pipeline.util import done, sh


def demucs_model(dub: bool) -> str:
    """auto: lồng tiếng (tắt hẳn tiếng gốc) trên GPU → htdemucs_ft, để ít tiếng Trung lọt vào nhạc nền;
    thuyết minh (vẫn nghe tiếng gốc nhỏ) hoặc chạy CPU → htdemucs cho nhanh."""
    if DEMUCS_MODEL != "auto":
        return DEMUCS_MODEL
    return "htdemucs_ft" if dub and DEVICE.startswith("cuda") else "htdemucs"


def step_separate(wd: Path, force=False, dub: bool = False):
    print("[2] Tách giọng / nhạc nền (Demucs)")
    if done(wd, "audio/vocals.wav", "audio/no_vocals.wav", force=force):
        return
    (wd / "audio").mkdir(exist_ok=True)
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4",
        "-vn", "-ac", "2", "-ar", SR, wd / "audio/full.wav"])
    jobs = [] if DEVICE.startswith("cuda") else ["-j", str(max(1, (os.cpu_count() or 2) // 2))]
    models = [demucs_model(dub)]
    if models[0] != "htdemucs":
        models.append("htdemucs")                 # model tốt hơn chưa tải được / lỗi → dùng model thường
    for i, name in enumerate(models):
        print(f"  model: {name}", flush=True)
        try:
            sh([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", name, "-d", DEVICE.split(":")[0],
                *jobs, "-o", wd / "audio/sep", wd / "audio/full.wav"])
            break
        except subprocess.CalledProcessError:
            if i + 1 == len(models):
                raise
            print(f"  ! Demucs {name} lỗi → thử {models[i + 1]}", flush=True)
    sep = wd / f"audio/sep/{name}/full"
    shutil.move(sep / "vocals.wav", wd / "audio/vocals.wav")
    shutil.move(sep / "no_vocals.wav", wd / "audio/no_vocals.wav")
    shutil.rmtree(wd / "audio/sep", ignore_errors=True)
