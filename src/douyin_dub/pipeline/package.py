"""[9] Đóng gói: tiêu đề, mô tả, hashtag cho video (package.json)."""
import re
from pathlib import Path

from douyin_dub.ai import prompts
from douyin_dub.pipeline import config as cfg
from douyin_dub.ai.llm import llm, parse_json_object
from douyin_dub.pipeline.util import done, read_json, write_json


def clean_source_title(t: str) -> str:
    """Tiêu đề / mô tả gốc trên Douyin: bỏ #chủ đề, @tên, xuống dòng → 1 câu tiêu đề."""
    t = re.sub(r"[#＃]\S+|@\S+", " ", t or "")
    t = re.sub(r"\s+", " ", t).strip(" ，,。.、|-—")
    return t


def source_title_vi(wd: Path, terms: dict) -> str:
    """Dịch sát tiêu đề gốc của video (source_info.json) sang tiếng Việt. Không có / lỗi → "" (dùng tiêu đề AI viết)."""
    info = read_json(wd / "source_info.json") if (wd / "source_info.json").exists() else {}
    src = clean_source_title(info.get("title", ""))
    if not src:
        return ""
    try:
        out = parse_json_object(llm(prompts.render("title_vi", cfg.WD, source_title=src, terms=terms), kind="light"))
        vi = clean_source_title(str(out.get("title", "")))
    except Exception as e:  # noqa: BLE001
        print(f"  ! Không dịch được tiêu đề gốc ({type(e).__name__}: {str(e)[:160]}) → dùng tiêu đề AI viết")
        return ""
    if vi:
        print(f"  tiêu đề gốc: {src[:80]} → {vi}")
    return vi


def _retitle_from_source(wd: Path) -> None:
    """package.json có từ trước (tiêu đề AI viết), giờ mới có tiêu đề gốc → đổi tiêu đề sang bản dịch tiêu đề gốc.
    Tiêu đề đã sửa tay (không nằm trong danh sách AI viết) thì giữ nguyên."""
    pkg = read_json(wd / "package.json")
    if pkg.get("source_title_vi") or not (wd / "source_info.json").exists():
        return
    if pkg.get("title") and pkg["title"] not in (pkg.get("titles") or []):
        return
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    src_vi = source_title_vi(wd, terms)
    if src_vi:
        pkg["source_title_vi"] = src_vi
        pkg["title"] = src_vi
        pkg["titles"] = [src_vi] + [t for t in pkg.get("titles", []) if t != src_vi]
        write_json(wd / "package.json", pkg)
        print(f"  → đổi tiêu đề theo link gốc: {src_vi}")


def step_package(wd: Path, force=False):
    """AI phụ (vd ChatGPT Go) viết tiêu đề / mô tả / hashtag tiếng Việt từ bản dịch → package.json."""
    print("[9] Viết tiêu đề, mô tả, hashtag")
    if (wd / "package.json").exists() and not force:
        _retitle_from_source(wd)
    if done(wd, "package.json", force=force):
        return
    segs = read_json(wd / "segments.vi.json")
    script = "\n".join(s.get("vi", "") for s in segs)[:6000]
    st = read_json(wd / "state.json") if (wd / "state.json").exists() else {}
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    prompt = prompts.render("package", cfg.WD, name=st.get("name", ""), terms=terms, script=script)
    try:
        text = llm(prompt, kind="light")
        pkg = parse_json_object(text)
    except Exception as e:  # noqa: BLE001  — bước phụ: hỏng thì vẫn giữ video, tiêu đề sửa tay lúc duyệt
        print(f"  ! Không viết được tiêu đề/mô tả ({type(e).__name__}: {str(e)[:200]}). Sửa tay lúc duyệt.")
        return
    pkg["title"] = (pkg.get("titles") or [st.get("name", "")])[0]
    src_vi = source_title_vi(wd, terms)
    if src_vi:                                   # tiêu đề như trên link gốc (dịch sát); không có (video từ máy) → AI viết
        pkg["source_title_vi"] = src_vi
        pkg["title"] = src_vi
        pkg["titles"] = [src_vi] + [t for t in pkg.get("titles", []) if t != src_vi]
    pkg["hashtags"] = [h if h.startswith("#") else "#" + h for h in pkg.get("hashtags", [])]
    write_json(wd / "package.json", pkg)
    print(f"  → {pkg['title']}")
