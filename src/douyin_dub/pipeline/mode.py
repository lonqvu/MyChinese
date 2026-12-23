"""Chế độ xử lý của dự án: lời lấy từ chữ trên hình hay giọng nói, video meme, video hội thoại."""
from pathlib import Path

from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.util import read_json


_SCREEN: dict = {}


def screen_mode(wd: Path) -> bool:
    """Dự án đang lấy lời từ chữ trên video (do chọn, hoặc tự chuyển vì video không có lời nói)."""
    key = str(wd)
    if key not in _SCREEN:
        p = wd / "text_source.json"
        _SCREEN[key] = (read_json(p).get("source") == "screen") if p.exists() else cfg.TEXT_FROM == "screen"
    return _SCREEN[key]


def forget_screen_mode(wd: Path):
    """Bước screen chạy lại → tính lại nguồn lời của dự án."""
    _SCREEN.pop(str(wd), None)


def set_screen_mode(wd: Path):
    """Bước screen đã chọn lời từ chữ trên hình."""
    _SCREEN[str(wd)] = True


def meme_mode(wd: Path) -> bool:
    p = wd / "text_source.json"
    return cfg.MEME or bool(p.exists() and read_json(p).get("meme"))


def dialogue_video(wd: Path) -> bool:
    """Chọn meme nhưng chữ chủ yếu là phụ đề hội thoại (phim ngắn có phụ đề) — xem step_screen."""
    p = wd / "text_source.json"
    return bool(p.exists() and read_json(p).get("dialogue"))
