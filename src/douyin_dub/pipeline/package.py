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


def clean_seo_title(t: str) -> str:
    """Tiêu đề đăng: bỏ hashtag lẫn vào, ngoặc kép bao ngoài, khoảng trắng thừa; tối đa 100 ký tự."""
    t = re.sub(r"[#＃]\S+", "", str(t))
    t = re.sub(r"\s+", " ", t).strip().strip('"“”\'')
    return t[:100].rstrip()


def clean_hashtags(tags) -> list[str]:
    """Hashtag chuẩn: bỏ dấu tiếng Việt và khoảng trắng, bắt đầu bằng #, không trùng, ≤ 24 ký tự, không có năm
    (vd #phimhot2025: nhanh cũ), tối đa 10."""
    import unicodedata
    out, seen = [], set()
    for h in tags if isinstance(tags, list) else re.split(r"[\s,]+", str(tags)):
        h = unicodedata.normalize("NFD", str(h).replace("đ", "d").replace("Đ", "D"))
        h = "".join(c for c in h if unicodedata.category(c) != "Mn")
        h = re.sub(r"[^0-9A-Za-z_]", "", h)
        if not h or len(h) > 24 or h.lower() in seen or re.search(r"20\d\d", h):
            continue
        seen.add(h.lower())
        out.append("#" + h)
    return out[:10]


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
    src_vi = source_title_vi(wd, terms)          # trước: prompt SEO dựa vào tiêu đề gốc
    mode = {"dub": "lồng tiếng", "subs": "vietsub"}.get((st.get("options") or {}).get("mode"), "thuyết minh")
    prompt = prompts.render("package", cfg.WD, name=st.get("name", ""), terms=terms, script=script,
                            source_title=src_vi or "(không có)", mode=mode)
    try:
        text = llm(prompt, kind="light")
        pkg = parse_json_object(text)
    except Exception as e:  # noqa: BLE001  — bước phụ: hỏng thì vẫn giữ video, tiêu đề sửa tay lúc duyệt
        print(f"  ! Không viết được tiêu đề/mô tả ({type(e).__name__}: {str(e)[:200]}). Sửa tay lúc duyệt.")
        return
    pkg["title"] = (pkg.get("titles") or [st.get("name", "")])[0]
    seo = clean_seo_title(pkg.get("seo_title") or "")
    if seo:                                      # tiêu đề đăng (chuẩn SEO); chữ trên khung vẫn là "title"
        pkg["seo_title"] = seo
    else:
        pkg.pop("seo_title", None)
    if src_vi:                                   # tiêu đề như trên link gốc (dịch sát); không có (video từ máy) → AI viết
        pkg["source_title_vi"] = src_vi
        pkg["title"] = src_vi
        pkg["titles"] = [src_vi] + [t for t in pkg.get("titles", []) if t != src_vi]
    fixed = clean_hashtags(cfg.POST_HASHTAGS)        # hashtag luôn có của kênh (vd #trungcuafilm) → cuối danh sách
    ai_tags = [h for h in clean_hashtags(pkg.get("hashtags", [])) if h.lower() not in {f.lower() for f in fixed}]
    pkg["hashtags"] = ai_tags[:max(10 - len(fixed), 0)] + fixed
    pkg["keywords"] = [str(k).strip() for k in (pkg.get("keywords") or []) if str(k).strip()][:5]
    write_json(wd / "package.json", pkg)
    print(f"  → {pkg['title']}" + (f"\n  → tiêu đề đăng: {pkg['seo_title']}" if pkg.get("seo_title") else "")
          + (f"\n  → {' '.join(pkg['hashtags'])}" if pkg["hashtags"] else ""))
