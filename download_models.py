"""Tải sẵn toàn bộ model về máy (chỉ cần chạy 1 lần, sau đó chạy offline được trừ phần gọi API).
Chạy: python download_models.py           (thêm --seedvc để tải luôn model Seed-VC)"""
import portable  # noqa: F401  (model + cache nằm trong thư mục app)
import sys
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent


def step(name, fn):
    print(f"\n=== {name}")
    try:
        fn()
        print("    ✅ xong")
    except Exception as e:
        print(f"    ❌ lỗi: {type(e).__name__}: {e}")


def funasr_models():
    from funasr import AutoModel
    for m in ["paraformer-zh", "fsmn-vad", "ct-punc", "cam++", "iic/SenseVoiceSmall"]:
        print(f"    - {m}")
        AutoModel(model=m, disable_update=True)


def demucs_model():
    from demucs.pretrained import get_model
    get_model("htdemucs")


def piper_voice():
    (HERE / "models").mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "piper.download_voices", "vi_VN-vais1000-medium",
                    "--data-dir", str(HERE / "models")], check=True)


def ocr_model():
    from rapidocr_onnxruntime import RapidOCR
    RapidOCR()


def seedvc_models():
    sv = HERE / "seed-vc"
    spy = next((p for p in [sv / ".venv/Scripts/python.exe", sv / ".venv/bin/python"] if p.exists()), None)
    if not spy:
        raise RuntimeError("chưa cài Seed-VC (chạy setup)")
    # chạy thử 1 lần với file im lặng → Seed-VC tự tải checkpoint về
    import numpy as np
    import soundfile as sf
    tmp = HERE / "models/_seedvc_warmup"
    tmp.mkdir(parents=True, exist_ok=True)
    sf.write(tmp / "a.wav", (np.random.randn(22050 * 2) * 0.01).astype("float32"), 22050)
    subprocess.run([str(spy), "inference.py", "--source", str((tmp / "a.wav").resolve()),
                    "--target", str((tmp / "a.wav").resolve()), "--output", str(tmp.resolve()),
                    "--diffusion-steps", "4", "--f0-condition", "True", "--fp16", "True"], cwd=sv, check=True)


step("FunASR (nhận dạng tiếng Trung, tách người nói, cảm xúc)", funasr_models)
step("Demucs htdemucs (tách giọng / nhạc nền)", demucs_model)
step("Piper giọng tiếng Việt (cho --tts piper)", piper_voice)
step("RapidOCR (dò phụ đề Trung)", ocr_model)
if "--seedvc" in sys.argv:
    step("Seed-VC (đổi giọng, --tts vc)", seedvc_models)
print("\nXong. Chạy check_env.py để kiểm tra lại.")
