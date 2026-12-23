"""[9] Đóng gói: tiêu đề, mô tả, hashtag cho video (package.json)."""
from pathlib import Path

from douyin_dub.ai import prompts
from douyin_dub.pipeline import config as cfg
from douyin_dub.ai.llm import llm, parse_json_object
from douyin_dub.pipeline.util import done, read_json, write_json


def step_package(wd: Path, force=False):
    """AI phụ (vd ChatGPT Go) viết tiêu đề / mô tả / hashtag tiếng Việt từ bản dịch → package.json."""
    print("[9] Viết tiêu đề, mô tả, hashtag")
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
    pkg["hashtags"] = [h if h.startswith("#") else "#" + h for h in pkg.get("hashtags", [])]
    write_json(wd / "package.json", pkg)
    print(f"  → {pkg['title']}")
