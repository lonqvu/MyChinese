"""Kiểm tra môi trường: GPU, ffmpeg, thư viện, API key, Seed-VC. Chạy: python check_env.py"""
import portable  # noqa: F401  (model + cache nằm trong thư mục app)
import sys
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
OK, WARN, BAD = "✅", "⚠️ ", "❌"
problems = 0


def line(icon, name, detail=""):
    global problems
    problems += icon == BAD
    print(f"{icon} {name:<22} {detail}")


print(f"\nPython {sys.version.split()[0]}  ({sys.executable})")
_cache = HERE / "cache"
_size = sum(f.stat().st_size for f in _cache.rglob("*") if f.is_file()) / 1024 ** 3 if _cache.exists() else 0
print(f"Model + bộ nhớ đệm: {_cache}  ({_size:.1f} GB)\n")

# GPU
try:
    import torch
    if torch.cuda.is_available():
        p = torch.cuda.get_device_properties(0)
        vram = p.total_memory / 1024 ** 3
        line(OK, "GPU", f"{p.name}, {vram:.1f} GB VRAM, torch {torch.__version__}, CUDA {torch.version.cuda}")
        if vram < 6:
            line(WARN, "VRAM", "dưới 6GB: Demucs/Seed-VC có thể thiếu bộ nhớ → thử DEVICE=cpu cho bước lỗi")
    else:
        line(BAD, "GPU", f"torch {torch.__version__} không thấy CUDA → cài lại torch bản GPU (xem setup)")
except ImportError:
    line(BAD, "torch", "chưa cài")

# ffmpeg + rubberband (cho --tts piper)
if shutil.which("ffmpeg"):
    filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    line(OK, "ffmpeg", "có rubberband" if "rubberband" in filters else "(không có rubberband: --tts piper sẽ lỗi khi đổi cao độ)")
    if "subtitles" not in filters:
        line(BAD, "ffmpeg subtitles", "ffmpeg thiếu libass → không burn được phụ đề. Cài bản full (Gyan.FFmpeg)")
else:
    line(BAD, "ffmpeg", "chưa có trong PATH")

# thư viện
for mod, why in [("demucs", "tách giọng"), ("funasr", "nhận dạng tiếng Trung"), ("edge_tts", "giọng edge"),
                 ("piper", "giọng piper"), ("parselmouth", "ngữ điệu"), ("rapidocr_onnxruntime", "dò phụ đề Trung"),
                 ("cv2", "dò phụ đề Trung"), ("anthropic", "LLM Claude"), ("openai", "LLM GPT"),
                 ("vieneu", "--tts clone"), ("dotenv", "đọc .env"), ("yt_dlp", "tải video")]:
    try:
        importlib.import_module(mod)
        line(OK, mod, why)
    except Exception as e:
        line(WARN, mod, f"{why} — chưa dùng được ({type(e).__name__})")

# .env / key
try:
    from dotenv import load_dotenv
    load_dotenv(HERE / ".env")
except ImportError:
    pass
prov = os.getenv("LLM_PROVIDER", "anthropic")
key = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(prov)
if prov == "ollama":
    try:
        import requests
        tags = requests.get(os.getenv("OLLAMA_URL", "http://localhost:11434") + "/api/tags", timeout=3).json()
        names = [m["name"] for m in tags.get("models", [])]
        want = os.getenv("OLLAMA_MODEL", "qwen2.5:14b")
        line(OK if want in names else BAD, "Ollama", f"model {want} {'có' if want in names else 'CHƯA pull: ollama pull ' + want}")
    except Exception:
        line(BAD, "Ollama", "không kết nối được — mở app Ollama hoặc chạy: ollama serve")
elif key:
    line(OK if os.getenv(key) else BAD, f"LLM {prov}", f"{key} {'đã đặt' if os.getenv(key) else 'CHƯA đặt trong .env'}")
line(OK if os.getenv("ELEVENLABS_API_KEY") else WARN, "ElevenLabs", "có key" if os.getenv("ELEVENLABS_API_KEY") else "không có key (chỉ cần cho --tts eleven)")

# Seed-VC
sv = HERE / "seed-vc"
spy = next((p for p in [sv / ".venv/Scripts/python.exe", sv / ".venv/bin/python"] if p.exists()), None)
if spy:
    r = subprocess.run([str(spy), "-c", "import torch;print(torch.__version__, torch.cuda.is_available())"],
                       capture_output=True, text=True)
    line(OK if "True" in r.stdout else WARN, "Seed-VC", f"venv riêng: torch {r.stdout.strip() or r.stderr.strip()[-80:]}")
else:
    line(WARN, "Seed-VC", "chưa cài (chỉ cần cho --tts vc)")

print(f"\n{'Sẵn sàng!' if not problems else f'Còn {problems} lỗi cần sửa (dòng ❌).'}\n")
sys.exit(1 if problems else 0)
