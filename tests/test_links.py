"""Dán link: cả đoạn chia sẻ Douyin, link không có https://, chữ Hán dính sát sau link."""
from douyin_dub.sources.douyin import find_url


def test_find_url_from_share_text():
    share = "7.43 复制打开抖音，看看【别墅被暴风雪困住，凶手竟是厨师？】 https://v.douyin.com/iABCdef/ e@F.ul 01/29 ZzA:/"
    assert find_url(share) == "https://v.douyin.com/iABCdef/"
    assert find_url("v.douyin.com/iABCdef/") == "https://v.douyin.com/iABCdef/"
    assert find_url("看看https://v.douyin.com/abc/复制此链接") == "https://v.douyin.com/abc/"
    assert find_url("https://www.youtube.com/watch?v=abc&t=3") == "https://www.youtube.com/watch?v=abc&t=3"


def test_ingest_rerun_same_file(tmp_path):
    """Chạy lại: nguồn là chính input.mp4 (đường dẫn viết khác kiểu) → không lỗi SameFileError, giữ nguyên file."""
    from douyin_dub.pipeline.ingest import step_ingest
    f = tmp_path / "input.mp4"
    f.write_bytes(b"video")
    step_ingest(str(tmp_path / "." / "input.mp4"), tmp_path, None, force=True)
    assert f.read_bytes() == b"video"
