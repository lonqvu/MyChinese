"""Tiêu đề video lấy theo tiêu đề trên link gốc (Douyin…), dịch sát; không có thì AI tự viết."""
import json

import fake_llm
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
    wd = _job(tmp_path, "别墅被暴风雪困住，凶手竟是厨师？ #悬疑 #推理")
    package.step_package(wd)
    pkg = json.loads((wd / "package.json").read_text(encoding="utf-8"))
    assert pkg["title"] == "VI:别墅被暴风雪困住，凶手竟是厨师？"         # dịch đúng tiêu đề gốc, đã bỏ hashtag
    assert pkg["titles"][0] == pkg["title"] and "Tiêu đề thử 1" in pkg["titles"]   # tiêu đề AI viết vẫn để chọn


def test_title_ai_when_no_source(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "llm", lambda prompt, kind="": fake_llm.answer(prompt))
    wd = _job(tmp_path)                                                   # video tải lên từ máy: không có tiêu đề gốc
    package.step_package(wd)
    assert json.loads((wd / "package.json").read_text(encoding="utf-8"))["title"] == "Tiêu đề thử 1"


def test_publish_named_by_approval_time(tmp_path):
    """Duyệt: thư mục + file video trong thư mục đăng tên Video_<ngày-tháng-năm>_<giờ-phút-giây>;
    lưu lại lần sau dùng lại đúng tên đó (không đẻ thêm thư mục)."""
    import re
    from douyin_dub import publish
    d = tmp_path / "jobs" / "j1"
    d.mkdir(parents=True)
    (d / "output.mp4").write_bytes(b"video")
    (d / "state.json").write_text(json.dumps({"name": "x", "review": "approved"}), encoding="utf-8")
    drive = tmp_path / "Drive"
    drive.mkdir()
    env = {"PUBLISH_DIR": str(drive)}
    publish.publish(d, env)
    dirs = [p.name for p in drive.iterdir()]
    assert len(dirs) == 1 and re.fullmatch(r"Video_\d{2}-\d{2}-\d{4}_\d{2}-\d{2}-\d{2}", dirs[0])
    assert (drive / dirs[0] / f"{dirs[0]}.mp4").read_bytes() == b"video"
    publish.publish(d, env)
    assert [p.name for p in drive.iterdir()] == dirs
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))          # nhớ chỗ đã lưu (hiện trong danh sách / Telegram)
    assert st["publish_dir"] == str(drive / dirs[0]) and st["publish_video"] == str(drive / dirs[0] / f"{dirs[0]}.mp4")


def test_old_project_gets_source_title_on_rerun(tmp_path, monkeypatch):
    """Dự án tải từ link trước khi app lưu tiêu đề gốc: chạy lại → lấy tiêu đề từ link (không tải lại video),
    đổi tiêu đề AI cũ sang bản dịch tiêu đề gốc. Tiêu đề đã sửa tay thì giữ nguyên."""
    from douyin_dub.pipeline import ingest
    from douyin_dub.sources import douyin
    monkeypatch.setattr(package, "llm", lambda prompt, kind="": fake_llm.answer(prompt))
    monkeypatch.setattr(douyin, "douyin_info", lambda url, cookies=None: {"title": "别墅被困 #悬疑 @某人", "author": "x"})
    wd = _job(tmp_path)
    (wd / "state.json").write_text(json.dumps({"name": "v.douyin.com/abc", "source": "https://v.douyin.com/abc/"}), encoding="utf-8")
    (wd / "input.mp4").write_bytes(b"video")
    (wd / "package.json").write_text(json.dumps({"title": "AI cũ", "titles": ["AI cũ", "AI 2"]}), encoding="utf-8")
    ingest.step_ingest(str(wd / "input.mp4"), wd, None, force=True)       # Chạy lại: giữ video, lấy tiêu đề gốc
    assert (wd / "input.mp4").read_bytes() == b"video"
    package.step_package(wd)
    pkg = json.loads((wd / "package.json").read_text(encoding="utf-8"))
    assert pkg["title"] == "VI:别墅被困" and "AI 2" in pkg["titles"]

    (wd / "package.json").write_text(json.dumps({"title": "Tôi tự sửa", "titles": ["AI cũ"]}), encoding="utf-8")
    package.step_package(wd)
    assert json.loads((wd / "package.json").read_text(encoding="utf-8"))["title"] == "Tôi tự sửa"


def test_republish_cli_retitles_without_force(app_root, app_env, tmp_path):
    """Nút Lưu lại (ghép khung) chạy `--steps ingest,package` không ép: giữ video, đổi tiêu đề AI cũ sang tiêu đề gốc."""
    import subprocess
    import sys
    wd = _job(tmp_path, "相亲还没结束，女孩就被邀请签合同 #短剧")
    (wd / "state.json").write_text(json.dumps({"name": "x", "source": "https://v.douyin.com/abc/"}), encoding="utf-8")
    (wd / "input.mp4").write_bytes(b"video")
    (wd / "package.json").write_text(json.dumps({"title": "AI cũ", "titles": ["AI cũ"], "description": "mô tả"}),
                                     encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "douyin_dub.pipeline", str(wd / "input.mp4"), "--out", str(wd),
                        "--steps", "ingest,package"], cwd=app_root, env=app_env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    pkg = json.loads((wd / "package.json").read_text(encoding="utf-8"))
    assert pkg["title"] == "VI:相亲还没结束，女孩就被邀请签合同" and pkg["description"] == "mô tả"
    assert (wd / "input.mp4").read_bytes() == b"video"


def test_seo_package_and_post_text(tmp_path, monkeypatch):
    """Prompt SEO nhận tiêu đề gốc; tiêu đề đăng (seo_title) riêng, chữ trên khung vẫn là tiêu đề gốc đã dịch;
    hashtag được chuẩn hoá (bỏ dấu, không trùng); noi_dung.txt dùng tiêu đề SEO + từ khoá."""
    seen = []

    def fake(prompt, kind=""):
        seen.append(prompt)
        if "Tiêu đề trên video gốc" in prompt:
            return json.dumps({"seo_title": "  Phim ngắn: cô gái ký hợp đồng và cái kết bất ngờ #phim ",
                               "titles": ["A", "B", "C"], "description": "Mô tả.",
                               "hashtags": ["#phimngắn", "tổng tài", "#PhimNgan", "#fyp"], "keywords": ["phim ngắn"]},
                              ensure_ascii=False)
        return fake_llm.answer(prompt)
    monkeypatch.setattr(package, "llm", fake)
    wd = _job(tmp_path, "相亲还没结束，女孩就被邀请签合同")
    package.step_package(wd)
    pkg = json.loads((wd / "package.json").read_text(encoding="utf-8"))
    assert any("VI:相亲还没结束" in p and "Tiêu đề trên video gốc" in p for p in seen)   # prompt SEO có tiêu đề gốc
    assert pkg["title"] == "VI:相亲还没结束，女孩就被邀请签合同"                           # chữ trên khung
    assert pkg["seo_title"] == "Phim ngắn: cô gái ký hợp đồng và cái kết bất ngờ"
    assert pkg["hashtags"] == ["#phimngan", "#tongtai", "#fyp"]
    assert any("thuyết minh" in p and "Tiêu đề trên video gốc" in p for p in seen)      # kiểu dịch của dự án
    from douyin_dub import publish
    d = wd
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    st["review"] = "approved"
    (d / "state.json").write_text(json.dumps(st), encoding="utf-8")
    (d / "output.mp4").write_bytes(b"v")
    drive = tmp_path / "Drive"
    drive.mkdir()
    publish.publish(d, {"PUBLISH_DIR": str(drive), "LOGO_IMAGE": "0"})
    txt = next(drive.glob("*/noi_dung.txt")).read_text(encoding="utf-8")
    assert txt.startswith("Phim ngắn: cô gái ký hợp đồng và cái kết bất ngờ\n") and "Từ khoá: phim ngắn" in txt


def test_channel_hashtag_and_no_year_tags(tmp_path, monkeypatch):
    """POST_HASHTAGS (hashtag kênh) luôn ở cuối, không trùng; hashtag có năm bị bỏ; dự án lồng tiếng → prompt ghi lồng tiếng."""
    from douyin_dub.pipeline import config as cfg
    seen = []

    def fake(prompt, kind=""):
        seen.append(prompt)
        if "Tiêu đề trên video gốc" in prompt:
            return json.dumps({"seo_title": "T", "titles": ["A"], "description": "M",
                               "hashtags": ["#phimngan", "#phimhot2025", "#TrungCuaFilm", "#tongtai"]})
        return fake_llm.answer(prompt)
    monkeypatch.setattr(package, "llm", fake)
    monkeypatch.setattr(cfg, "POST_HASHTAGS", "#trungcuafilm")
    wd = _job(tmp_path)
    (wd / "state.json").write_text(json.dumps({"name": "x", "options": {"mode": "dub"}}), encoding="utf-8")
    package.step_package(wd)
    pkg = json.loads((wd / "package.json").read_text(encoding="utf-8"))
    assert pkg["hashtags"] == ["#phimngan", "#tongtai", "#trungcuafilm"]
    assert "lồng tiếng" in seen[-1]
