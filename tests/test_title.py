"""Tiêu đề video lấy theo tiêu đề trên link gốc (Douyin…), dịch sát; không có thì AI tự viết."""
import json

import fake_llm
from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline import package
from douyin_dub.pipeline.ingest import save_source_info


def _job(tmp_path, title=None):
    wd = tmp_path / "job"
    wd.mkdir()
    (wd / "segments.vi.json").write_text(json.dumps([{"vi": "Ông chủ, bán thế nào?"}]), encoding="utf-8")
    (wd / "state.json").write_text(json.dumps({"name": "v.douyin.com/abc"}), encoding="utf-8")
    if title is not None:
        save_source_info(wd, title, "tác giả")
    return wd


def test_clean_source_title():
    assert package.clean_source_title("别墅被暴风雪困住，凶手竟是厨师？ #悬疑 #推理 @某某") == "别墅被暴风雪困住，凶手竟是厨师？"
    assert package.clean_source_title("  #话题 ") == ""


def test_title_from_source_link(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "llm", lambda prompt, kind="": fake_llm.answer(prompt))
    monkeypatch.setattr(cfg, "TITLE_FROM", "goc")
    wd = _job(tmp_path, "别墅被暴风雪困住，凶手竟是厨师？ #悬疑 #推理")
    package.step_package(wd)
    pkg = json.loads((wd / "package.json").read_text(encoding="utf-8"))
    assert pkg["title"] == "VI:别墅被暴风雪困住，凶手竟是厨师？"         # dịch đúng tiêu đề gốc, đã bỏ hashtag
    assert pkg["titles"][0] == pkg["title"] and "Tiêu đề thử 1" in pkg["titles"]   # tiêu đề AI viết vẫn để chọn


def test_title_ai_when_no_source_or_setting_ai(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "llm", lambda prompt, kind="": fake_llm.answer(prompt))
    monkeypatch.setattr(cfg, "TITLE_FROM", "goc")
    wd = _job(tmp_path)                                                   # video tải lên từ máy: không có tiêu đề gốc
    package.step_package(wd)
    assert json.loads((wd / "package.json").read_text(encoding="utf-8"))["title"] == "Tiêu đề thử 1"
    monkeypatch.setattr(cfg, "TITLE_FROM", "ai")
    wd2 = _job(tmp_path / "b", "别墅被暴风雪困住") if (tmp_path / "b").mkdir() is None else None
    package.step_package(wd2)
    assert json.loads((wd2 / "package.json").read_text(encoding="utf-8"))["title"] == "Tiêu đề thử 1"
