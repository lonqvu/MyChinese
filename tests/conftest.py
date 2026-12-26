"""Dùng chung cho các bài thử: video giả lập, AI giả, bản sao app trong thư mục tạm."""
import importlib.util
import os
import shutil
from pathlib import Path

import pytest

import fake_llm
import videos

ROOT = Path(__file__).resolve().parent.parent

needs_ocr = pytest.mark.skipif(importlib.util.find_spec("rapidocr_onnxruntime") is None or not videos.cjk_font(),
                               reason="cần rapidocr_onnxruntime và font chữ Trung")
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="cần ffmpeg")


@pytest.fixture(scope="session")
def media(tmp_path_factory) -> dict[str, Path]:
    """Video / ảnh giả lập, tạo 1 lần cho cả lượt thử."""
    if not videos.cjk_font() or not shutil.which("ffmpeg"):
        pytest.skip("cần ffmpeg và font chữ Trung")
    d = tmp_path_factory.mktemp("media")
    return {"shop": videos.shop(d / "shop.mp4"), "meme": videos.meme(d / "meme.mp4"),
            "frame": videos.frame_png(d / "frame.png"), "channel_frame": videos.channel_frame_png(d / "channel_frame.png"),
            "panel_frame": videos.panel_frame_png(d / "panel_frame.png")}


@pytest.fixture(scope="session")
def llm_url() -> str:
    srv, url = fake_llm.start()
    yield url
    srv.shutdown()


@pytest.fixture
def app_root(tmp_path, llm_url) -> Path:
    """Bản sao app trong thư mục tạm (code + giao diện + prompt) với .env trỏ tới AI giả:
    chạy thử không đụng tới jobs/, .env, cache của bạn."""
    root = tmp_path / "app"
    for name in ("src", "web", "prompts", "setup", ".env.example"):
        src = ROOT / name
        (shutil.copytree(src, root / name, ignore=shutil.ignore_patterns("__pycache__"))
         if src.is_dir() else shutil.copy(src, root / name))
    (root / "jobs").mkdir()
    (root / ".env").write_text(f"LLM_PROVIDER=ollama\nOLLAMA_URL={llm_url}\nLLM_CHATGPT_DEFAULT=1\n"
                               "TELEGRAM_BOT_TOKEN=\nDEVICE=cpu\nSCREEN_VOICES=0\n")
    return root


@pytest.fixture
def app_env(app_root, llm_url) -> dict:
    return dict(os.environ, PYTHONPATH=str(app_root / "src"), PYTHONIOENCODING="utf-8",
                LLM_PROVIDER="ollama", OLLAMA_URL=llm_url, SCREEN_VOICES="0", DEVICE="cpu")
