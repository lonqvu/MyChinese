"""API cài đặt: .env, cookie Douyin, prompt AI và văn phong, hồ sơ kênh."""
import re
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException

from douyin_dub import profiles
from douyin_dub.ai import prompts as ps
from douyin_dub.sources import douyin
from douyin_dub.sources import watcher
from douyin_dub.web.common import COOKIES_FILE, ENV_FILE, env_values, job_dir, read_json
from douyin_dub.web.jobs import write_ai_style
from douyin_dub.web.system import check_codex, llm_state


router = APIRouter()


# ================================================================== cài đặt
SETTING_KEYS = ["LLM_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LLM_MODEL", "OLLAMA_MODEL",
                "ELEVENLABS_API_KEY", "DEVICE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
                "TELEGRAM_SEND_VIDEO", "TELEGRAM_PROXY", "TELEGRAM_ENABLED", "TELEGRAM_COMMANDS",
                "LLM_LIGHT_PROVIDER", "CODEX_MODEL", "PUBLISH_TARGETS", "TTS_AUTO_VC", "SEEDVC_STEPS", "SEEDVC_FP16", "SEEDVC_REF_SEC", "SEEDVC_BATCH", "LLM_PARALLEL", "LLM_FAST_MODEL", "EDGE_RETRY_WAITS", "EDGE_MAX_PARALLEL", "EDGE_MIN_GAP", "TTS_WORKERS", "TRANSLATE_WHOLE", "TRANSLATE_CHUNK", "SCREEN_FPS", "TELEGRAM_PREVIEW_SEC", "LLM_FALLBACK", "MISSED_FROM_OCR", "SUB_DASH", "SUB_SCALE", "SUB_MATCH_STYLE", "MEME_FPS", "MEME_COLOR", "MEME_COVER", "SCREEN_EXTRA_TEXT",
                "WATCH_ENABLED", "WATCH_HOURS", "WATCH_MAX_NEW", "WATCH_HEADLESS", "PUBLISH_DIR", "PUBLISH_DIR_URL", "FRAME_IMAGE", "FRAME_TITLE", "FRAME_EPISODE", "FRAME_CHANNEL", "FRAME_FIT", "LOGO_IMAGE", "LOGO_POS", "LOGO_SIZE", "POST_HASHTAGS"]


SECRET = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY", "TELEGRAM_BOT_TOKEN"}


@router.get("/api/settings")
def get_settings():
    e = env_values()
    out = {}
    for k in SETTING_KEYS:
        v = e.get(k, "")
        out[k] = {"set": bool(v), "hint": f"…{v[-4:]}" if v and len(v) > 8 else ""} if k in SECRET else v
    return out


@router.put("/api/settings")
def put_settings(body: dict):
    e = env_values()
    for k in SETTING_KEYS:
        if k in body and body[k] is not None:
            if k in SECRET and body[k] == "":
                continue                                    # để trống = giữ key cũ
            e[k] = str(body[k]).strip()
        if body.get(f"clear_{k}"):
            e[k] = ""
    ENV_FILE.write_text("\n".join(f"{k}={v}" for k, v in e.items()) + "\n", encoding="utf-8")
    if e.get("LLM_PROVIDER") == "codex":      # gọi thử ChatGPT mất tới vài phút → kiểm tra nền, không bắt chờ lúc Lưu
        threading.Thread(target=check_codex, daemon=True).start()
        return {"ok": True, "llm": llm_state(e)}
    return {"ok": True, "llm": llm_state(e, fresh=True)}


@router.get("/api/cookies")
def get_cookies():
    info = douyin.cookie_info(COOKIES_FILE)
    info["updated"] = COOKIES_FILE.stat().st_mtime if COOKIES_FILE.exists() else 0
    return info


@router.put("/api/cookies")
def put_cookies(body: dict):
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Chưa dán cookie")
    if "\t" not in text and "=" not in text:
        raise HTTPException(400, "Không giống cookie: cần file cookies.txt (Netscape) hoặc chuỗi dạng ten=gia_tri; ten2=gia_tri2")
    COOKIES_FILE.write_text(text + "\n", encoding="utf-8")
    info = douyin.cookie_info(COOKIES_FILE)
    if info["kind"] == "invalid":
        COOKIES_FILE.unlink(missing_ok=True)
        raise HTTPException(400, "File cookie không đọc được. Xuất lại bằng extension \"Get cookies.txt LOCALLY\" (định dạng Netscape)")
    return get_cookies()


@router.delete("/api/cookies")
def del_cookies():
    COOKIES_FILE.unlink(missing_ok=True)
    return get_cookies()


# ================================================================== Prompt AI (tuỳ chỉnh)
def _prompt_wd(job: str | None) -> Path | None:
    return job_dir(job) if job else None


@router.get("/api/prompts")
def list_prompts(job: str | None = None):
    wd = _prompt_wd(job)
    out = []
    for name, meta in ps.index().items():
        text, src = ps.source(name, wd)
        out.append({"name": name, **meta, "text": text, "source": src,
                    "default": (ps.DEFAULT_DIR / f"{name}.md").read_text(encoding="utf-8"),
                    "format": ps.FORMAT.get(name, "")})
    style = read_json(wd / "ai_style.json", {}) if wd else {}
    return {"prompts": out, "styles": ps.styles(), "job_style": style}


@router.put("/api/prompts/{name}")
def save_prompt(name: str, body: dict):
    if name not in ps.index():
        raise HTTPException(404, "Không có prompt này")
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Prompt trống")
    ps.save_custom(name, text + "\n", _prompt_wd(body.get("job")))
    return {"ok": True}


@router.delete("/api/prompts/{name}")
def reset_prompt(name: str, job: str | None = None):
    ps.reset(name, _prompt_wd(job))
    return {"ok": True}


@router.post("/api/prompts/{name}/preview")
def preview_prompt(name: str, body: dict):
    """Dựng prompt thật (chưa gửi AI) với dữ liệu của 1 dự án, để xem trước khi lưu."""
    wd = _prompt_wd(body.get("job"))
    text = body.get("text")
    sample = {}
    if wd:
        segs = read_json(wd / "segments.vi.json") or read_json(wd / "segments.zh.json") or []
        terms = read_json(wd / "terms.json", {}) or {}
        items = [{"id": x["id"], "spk": x.get("spk", 0),
                  "parts_zh": [c["zh"] for c in (x.get("clauses") or [{"zh": x["zh"]}])],
                  **({"parts_vi": x["vi_parts"]} if name == "review" and x.get("vi_parts") else {})} for x in segs[:3]]
        sheet = ps.sheet_text(read_json(wd / "sheet.json", {}) or {})
        sample = {"terms": terms, "sheet": sheet, "items": items, "context": "(không có)",
                  "transcript": "\n".join(f"[spk{x.get('spk', 0)}] {x['zh']}" for x in segs[:5]),
                  "script": "\n".join(x.get("vi", "") for x in segs[:5]),
                  "name": read_json(wd / "state.json", {}).get("name", "")}
    if text is not None:                       # xem trước bản đang sửa (chưa lưu)
        orig = ps.source
        ps.source = lambda n, w=None: (text, "preview") if n == name else orig(n, w)
        try:
            out = ps.render(name, wd, **sample)
        finally:
            ps.source = orig
    else:
        out = ps.render(name, wd, **sample)
    return {"text": out, "chars": len(out)}


@router.put("/api/styles")
def save_styles(body: dict):
    """body = {"key": {"name": "...", "text": "..."}}: thêm / sửa văn phong; text rỗng = xoá văn phong tự thêm."""
    custom = read_json(ps.CUSTOM_DIR / "styles.json", {}) or {}
    for k, v in body.items():
        k = re.sub(r"[^a-z0-9_]", "_", k.lower())[:40]
        if not v or not (v.get("text") or "").strip():
            custom.pop(k, None)
        else:
            custom[k] = {"name": v.get("name") or k, "text": v["text"].strip()}
    ps.save_styles(custom)
    return {"styles": ps.styles()}


@router.put("/api/jobs/{job_id}/ai-style")
def set_job_style(job_id: str, body: dict):
    write_ai_style(job_dir(job_id), {k: body[k] for k in ("style", "notes") if k in body})
    return {"ok": True}


@router.get("/api/profiles")
def list_profiles():
    return [{**p, "summary": profiles.summary(p)} for p in profiles.load()]


@router.post("/api/profiles")
def save_profile(body: dict):
    try:
        profiles.upsert(body.get("name", ""), body.get("options") or {})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return list_profiles()


@router.delete("/api/profiles/{name}")
def delete_profile(name: str):
    profiles.delete(name)
    for c in watcher.load()["channels"]:          # kênh đang gắn hồ sơ này → về loại video của kênh
        if (c.get("profile") or "").casefold() == name.casefold():
            watcher.set_profile(c["sec_uid"], "")
    return list_profiles()
