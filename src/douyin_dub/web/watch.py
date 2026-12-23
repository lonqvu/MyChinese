"""API theo dõi kênh Douyin: thêm / bỏ kênh, kiểm tra video mới, tự tạo dự án."""
import re
import time

from fastapi import APIRouter, HTTPException

from douyin_dub import profiles
from douyin_dub import telegram_bot
from douyin_dub.sources import watcher
from douyin_dub.web.common import COOKIES_FILE, env_values
from douyin_dub.web.jobs import list_jobs, new_job_dir, start_new_job
from douyin_dub.web.tasks import save_job_state, start_thread


router = APIRouter()


# ================================================================== theo dõi kênh Douyin
def watch_start_job(v: dict, channel: str, kind: str = "normal", profile: str = "") -> str:
    """Video mới của kênh đang theo dõi → tạo dự án và chạy luôn, cùng tuỳ chọn như gửi link qua Telegram
    (kiểu âm thanh / phụ đề / văn phong của dự án gần nhất; giọng, ghi chú… về mặc định)."""
    last = list_jobs()
    o = telegram_bot.reset_defaults(dict(last[0]["options"]) if last else {})
    prof = profiles.get(profile) if profile else None
    if prof:                                      # kênh gắn hồ sơ: làm đúng theo hồ sơ đó
        o = profiles.apply(prof)
    elif kind == "meme":                          # kênh meme: lời từ chữ trên hình, giữ nhạc gốc
        o.update(video_kind="meme", text_from="screen", mode="subs", burn_subs=True)
    name = (v.get("desc") or "").split("#")[0].strip()[:60] or f"{channel or 'douyin'}-{v['id']}"
    d = new_job_dir(name)
    start_new_job(d, name, f"https://www.douyin.com/video/{v['id']}", o, is_file=False)
    save_job_state(d, watch={"channel": channel, "video_id": v["id"], "posted": v.get("time")})
    return d.name


def watch_notify(text: str):
    """Tin báo của phần theo dõi kênh → Telegram (nếu đã kết nối) + cửa sổ app."""
    print("[watch] " + re.sub(r"<[^>]+>", "", text), flush=True)
    e = env_values()
    if e.get("TELEGRAM_BOT_TOKEN") and e.get("TELEGRAM_CHAT_ID"):
        try:
            telegram_bot.say(text)
        except Exception as err:  # noqa: BLE001
            print(f"[watch] không gửi được Telegram: {err}", flush=True)


def watch_state() -> dict:
    chs = watcher.load()["channels"]
    h = watcher.hours()
    return {"hours": h, "checking": watcher.checking(), "profiles": [p["name"] for p in profiles.load()], "enabled": env_values().get("WATCH_ENABLED", "1") != "0",
            "channels": [{"sec_uid": c["sec_uid"], "url": c["url"], "name": c.get("name", ""), "count": c.get("count", 0),
                          "kind": c.get("kind") or "normal", "profile": c.get("profile") or "",
                          "last_check": c.get("last_check", 0), "last_new": c.get("last_new", 0),
                          "next_check": (c.get("last_check") or 0) + h * 3600, "error": c.get("last_error", ""),
                          "started": c.get("seen") is not None} for c in chs]}


def watch_check_now():
    start_thread(lambda: watcher.check_all(watch_start_job, COOKIES_FILE, watch_notify, force=True))


@router.get("/api/watch")
def get_watch():
    return watch_state()


@router.post("/api/watch")
def add_watch(body: dict):
    try:
        watcher.add(body.get("url") or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    watch_check_now()                          # lần đầu: ghi nhớ video đang có, báo tên kênh
    return watch_state()


@router.patch("/api/watch/{sec_uid}")
def set_watch_kind(sec_uid: str, body: dict):
    """{kind: normal|meme} hoặc {profile: tên hồ sơ | ""}."""
    ok = True
    if "profile" in body:
        if body["profile"] and not profiles.get(body["profile"]):
            raise HTTPException(404, "Không có hồ sơ này")
        ok = watcher.set_profile(sec_uid, body["profile"])
    if "kind" in body:
        ok = ok and watcher.set_kind(sec_uid, body["kind"])
    if not ok:
        raise HTTPException(404, "Không có kênh này")
    return watch_state()


@router.delete("/api/watch/{sec_uid}")
def del_watch(sec_uid: str):
    watcher.remove(sec_uid)
    return watch_state()


@router.post("/api/watch/check")
def check_watch():
    if watcher.checking():
        return watch_state()
    watch_check_now()
    time.sleep(0.3)
    return watch_state()
