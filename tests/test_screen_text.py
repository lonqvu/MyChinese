"""Đọc chữ trên hình: chỉ lấy phụ đề, không lấy biển hiệu / nhãn hàng / chữ của cảnh."""
import json
import shutil

import numpy as np

from conftest import needs_ocr
from douyin_dub.pipeline import config
from douyin_dub.pipeline.screen import detect, lines, source
from douyin_dub.pipeline.util import sh
from videos import MEME_CAPS, SHOP_SUBS


def _box(x1, y1, x2, y2):
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


def test_keep_subtitle_drops_vertical_and_side_text():
    img = np.full((200, 720, 3), 80, np.uint8)
    result = [(_box(40, 20, 90, 180), "育果", 0.95),          # biển dọc bên trái
              (_box(300, 80, 420, 130), "老板", 0.97),        # phụ đề giữa khung
              (_box(640, 85, 710, 125), "特价", 0.9)]         # nhãn góc phải, cách xa
    keep, dropped = lines._keep_subtitle(result, img, line_h=50)
    assert [t for _, t, _ in keep] == ["老板"]
    assert len(dropped) == 2


@needs_ocr
def test_shop_subtitles_without_signs(media, tmp_path):
    """Cảnh tiệm tạp hoá: biển dọc 育果 / 福酒 và nhãn 特价 cùng hàng với phụ đề không được lẫn vào lời."""
    import cv2
    from rapidocr_onnxruntime import RapidOCR
    wd = tmp_path / "job"
    (wd / "frames").mkdir(parents=True)
    shutil.copy(media["shop"], wd / "input.mp4")
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4", "-vf", "fps=4", wd / "frames" / "%04d.jpg"])
    region = detect._ocr_frames(wd, sorted((wd / "frames").glob("*.jpg")), cv2, RapidOCR, True, 4.0)
    assert [line["zh"] for line in lines.screen_lines(wd, region)] == SHOP_SUBS


@needs_ocr
def test_meme_keeps_captions_and_label(media, tmp_path, monkeypatch):
    wd = tmp_path / "job"
    wd.mkdir()
    shutil.copy(media["meme"], wd / "input.mp4")
    monkeypatch.setattr(config, "MEME", True)
    monkeypatch.setattr(config, "TEXT_FROM", "screen")
    detect.step_hardsub(wd, force=True)
    source.step_screen(wd, force=True)
    texts = [s["zh"] for s in json.loads((wd / "segments.zh.json").read_text())]
    assert all(c in texts for _, _, c in MEME_CAPS)
    assert "保险" in texts


def test_drop_small_off_center_lines():
    """Video thật: chữ 海训 (nhỏ hơn, lệch phải) lọt vào dải phụ đề lúc không có phụ đề → bỏ; câu thật giữ hết,
    kể cả câu ngắn và câu có chữ số."""
    from douyin_dub.pipeline.screen.detect import drop_odd_lines
    rows = [("来柚子柚子", 494, 787), ("太甜了太甜了", 465, 810), ("这个大的40一个", 430, 847), ("海训", 692, 776),
            ("哎好好好", 520, 758), ("我送入", 547, 730), ("海训", 711, 804), ("来哥", 578, 702), ("啊啊", 579, 702),
            ("兄弟们看一看啊", 357, 849), ("好好好好", 521, 759), ("海训", 642, 737), ("我给我给", 521, 760),
            ("个", 569, 704), ("哪张是100的", 474, 806)]
    lines = [{"start": i, "end": i + 1, "zh": z, "x1": a, "x2": b} for i, (z, a, b) in enumerate(rows)]
    kept = [ln["zh"] for ln in drop_odd_lines(lines)]
    assert kept == [z for z, *_ in rows if z != "海训"]
    assert drop_odd_lines(lines[:5]) == lines[:5]          # quá ít dòng để biết cỡ chuẩn → không bỏ gì
