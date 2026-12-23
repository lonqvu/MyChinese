"""
Theo dõi kênh Douyin: định kỳ (mặc định 6 tiếng) mở trang kênh, thấy video mới → tự tạo dự án và chạy.

Douyin không có API công khai cho danh sách video của 1 kênh: trang kênh tự gọi API có chữ ký mã hoá
(a_bogus) và Douyin đổi cách ký thường xuyên. Nên ở đây mở chính trang kênh bằng trình duyệt có sẵn trên máy
(Edge / Chrome, chạy ẩn) qua Playwright, rồi đọc danh sách video mà trang tự tải về — trình duyệt lo phần chữ ký.

Dữ liệu: watch.json ở thư mục app — danh sách kênh, video đã thấy, lần kiểm tra gần nhất, lỗi gần nhất.
Lần đầu kiểm tra 1 kênh chỉ GHI NHỚ các video đang có (không xử lý lại cả kênh); từ lần sau mới lấy video mới.
"""
import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path

from douyin_dub import paths
from douyin_dub.sources import douyin

WATCH_FILE = paths.ROOT / "watch.json"
_LOCK = threading.RLock()                 # watch.json: luồng định kỳ, web và Telegram cùng sửa
_CHECKING = threading.Lock()              # mỗi lúc chỉ 1 lượt kiểm tra (mỗi lượt mở 1 trình duyệt)
POST_API = "/aweme/v1/web/aweme/post/"
PROFILE_URL = "https://www.douyin.com/user/{}"


def _env(k: str, default: str = "") -> str:
    """Giá trị mới nhất trong .env (đổi ở Cài đặt là có hiệu lực, không cần mở lại app)."""
    try:
        from dotenv import dotenv_values
        v = dotenv_values(paths.ROOT / ".env").get(k)
    except Exception:  # noqa: BLE001
        v = None
    return v if v not in (None, "") else os.getenv(k) or default


def hours() -> float:
    try:
        return max(float(_env("WATCH_HOURS", "6")), 0.25)
    except ValueError:
        return 6.0


def max_new() -> int:
    """Tối đa bao nhiêu video mới mỗi kênh mỗi lượt (kênh đăng dồn nhiều video → không xếp hàng cả chục video)."""
    try:
        return max(int(_env("WATCH_MAX_NEW", "3")), 1)
    except ValueError:
        return 3


# ------------------------------------------------------------------ lưu trữ
def load() -> dict:
    with _LOCK:
        try:
            data = json.loads(WATCH_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault("channels", [])
        return data


def save(data: dict):
    with _LOCK:
        tmp = WATCH_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, WATCH_FILE)


def _update(sec_uid: str, **kw):
    with _LOCK:
        data = load()
        for ch in data["channels"]:
            if ch["sec_uid"] == sec_uid:
                ch.update(kw)
        save(data)


# ------------------------------------------------------------------ thêm / bỏ kênh
def resolve(text: str) -> str:
    """Link trang cá nhân (douyin.com/user/…, link chia sẻ v.douyin.com/…) → sec_uid của kênh."""
    url = douyin.find_url(text.strip())
    if re.search(r"douyin\.com/(video|note)/\d+|[?&]modal_id=\d+", url):
        raise ValueError("Đây là link 1 video, không phải link kênh. Mở trang cá nhân của kênh rồi lấy link.")
    m = re.search(r"/user/([\w\-.]+)", url) or re.search(r"[?&]sec_uid=([\w\-.]+)", url)
    if not m and re.match(r"https?://", url):
        try:                                       # link rút gọn → mở để lấy link thật
            r = douyin.session().get(url, timeout=20, allow_redirects=True)
            final = r.url + " " + " ".join(h.headers.get("location", "") for h in r.history)
            m = re.search(r"/user/([\w\-.]+)", final) or re.search(r"sec_uid=([\w\-.]+)", final)
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"Không mở được link: {e}") from None
    if not m:
        if re.fullmatch(r"MS4wLj[\w\-.]+", text.strip()):
            return text.strip()
        raise ValueError("Không phải link trang cá nhân Douyin. Mở kênh → Chia sẻ → Sao chép liên kết, "
                         "hoặc dán link dạng douyin.com/user/…")
    if m.group(1).isdigit() or "/video/" in url:
        raise ValueError("Đây là link 1 video, không phải link kênh. Mở trang cá nhân của kênh rồi lấy link.")
    return m.group(1)


MEME_WORD = re.compile(r"\bmeme\b|toàn\s*chữ|toan\s*chu", re.I)


def add(text: str) -> dict:
    """Thêm kênh. Có chữ "meme" kèm link → video của kênh làm theo kiểu video meme / toàn chữ."""
    kind = "meme" if MEME_WORD.search(text) else None
    sec_uid = resolve(MEME_WORD.sub(" ", text))
    with _LOCK:
        data = load()
        for ch in data["channels"]:
            if ch["sec_uid"] == sec_uid:
                if kind and ch.get("kind") != kind:
                    ch["kind"] = kind
                    save(data)
                return ch
        ch = {"sec_uid": sec_uid, "url": f"https://www.douyin.com/user/{sec_uid}", "name": "", "kind": kind or "normal",
              "added": time.time(), "seen": None, "last_check": 0, "last_error": "", "last_new": 0, "count": 0}
        data["channels"].append(ch)
        save(data)
    return ch


def set_kind(sec_uid: str, kind: str) -> bool:
    """Đổi loại video của kênh: normal (video thường) | meme (video meme / toàn chữ)."""
    if kind not in ("normal", "meme"):
        return False
    with _LOCK:
        data = load()
        for ch in data["channels"]:
            if ch["sec_uid"] == sec_uid:
                ch["kind"] = kind
                save(data)
                return True
    return False


def set_profile(sec_uid: str, profile: str) -> bool:
    """Gắn hồ sơ cấu hình cho kênh ("" = bỏ, dùng loại video của kênh)."""
    with _LOCK:
        data = load()
        for ch in data["channels"]:
            if ch["sec_uid"] == sec_uid:
                ch["profile"] = profile or ""
                save(data)
                return True
    return False


def remove(sec_uid_or_index: str) -> dict | None:
    with _LOCK:
        data = load()
        chs = data["channels"]
        hit = None
        if str(sec_uid_or_index).isdigit() and 1 <= int(sec_uid_or_index) <= len(chs):
            hit = chs[int(sec_uid_or_index) - 1]
        else:
            hit = next((c for c in chs if c["sec_uid"] == sec_uid_or_index), None)
        if hit:
            chs.remove(hit)
            save(data)
        return hit


# ------------------------------------------------------------------ đọc danh sách video của kênh
def _cookies_for_browser(cookie_file: Path | None) -> list[dict]:
    jar, header = douyin.load_cookies(cookie_file) if cookie_file and Path(cookie_file).exists() else (None, "")
    out = []
    for kv in (header or "").split(";"):          # chuỗi "a=1; b=2" copy từ DevTools
        if "=" in kv:
            k, v = kv.split("=", 1)
            out.append({"name": k.strip(), "value": v.strip(), "domain": ".douyin.com", "path": "/",
                        "secure": False, "httpOnly": False, "sameSite": "Lax"})
    for c in jar or []:
        dom = c.domain or ".douyin.com"
        if "douyin" not in dom:
            continue
        out.append({"name": c.name, "value": c.value or "", "domain": dom, "path": c.path or "/",
                    "secure": bool(c.secure), "httpOnly": False, "sameSite": "Lax"})
    return out


def _items(obj) -> list[dict]:
    """Lấy video từ JSON (API aweme/post hoặc dữ liệu dựng sẵn trong trang): {id, desc, time, author, top}."""
    out, stack = [], [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            vid = o.get("aweme_id") or o.get("awemeId")
            if vid and str(vid).isdigit() and ("desc" in o or "create_time" in o or "createTime" in o):
                author = o.get("author") or {}
                out.append({"id": str(vid), "desc": (o.get("desc") or "").strip(),
                            "time": int(o.get("create_time") or o.get("createTime") or 0),
                            "author": author.get("nickname") or "",
                            "top": bool(o.get("is_top") or o.get("isTop"))})
                continue
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return out


def _launch(p):
    """Trình duyệt có sẵn trên máy trước (không phải tải gì): Edge, rồi Chrome; cuối cùng Chromium của Playwright."""
    headless = _env("WATCH_HEADLESS", "1") != "0"
    errs = []
    opts = [{"channel": "msedge"}, {"channel": "chrome"}, {}]
    if _env("WATCH_BROWSER"):                     # đường dẫn trình duyệt tự chọn (Chrome/Edge/Chromium cài chỗ khác)
        opts.insert(0, {"executable_path": _env("WATCH_BROWSER")})
    for kw in opts:
        try:
            return p.chromium.launch(headless=headless, **kw)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{kw.get('channel') or kw.get('executable_path') or 'chromium'}: {str(e).splitlines()[0][:120]}")
    raise RuntimeError("Không mở được trình duyệt nào (cần Microsoft Edge hoặc Google Chrome). " + " | ".join(errs))


def list_videos(sec_uid: str, cookie_file: Path | None = None, wait: float = 25) -> tuple[str, list[dict]]:
    """(tên kênh, các video đang hiện trên trang kênh, mới nhất trước)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("Chưa cài Playwright: chạy lại cài đặt (menu Cài / sửa thư viện) để cập nhật thư viện.") from None
    found: dict[str, dict] = {}
    name = ""
    with sync_playwright() as p:
        browser = _launch(p)
        try:
            ctx = browser.new_context(locale="zh-CN", viewport={"width": 1280, "height": 900})
            ck = _cookies_for_browser(cookie_file)
            if ck:
                try:
                    ctx.add_cookies(ck)
                except Exception:  # noqa: BLE001  — cookie hỏng không được làm hỏng cả lượt
                    pass
            page = ctx.new_page()

            def on_response(resp):
                if POST_API in resp.url:
                    try:
                        for it in _items(resp.json()):
                            found.setdefault(it["id"], it)
                    except Exception:  # noqa: BLE001
                        pass
            page.on("response", on_response)
            page.goto(PROFILE_URL.format(sec_uid), wait_until="domcontentloaded", timeout=60000)
            t0 = time.time()
            while time.time() - t0 < wait and not found:
                page.wait_for_timeout(1000)
                if time.time() - t0 > 8:
                    page.mouse.wheel(0, 1500)      # trang tải danh sách khi cuộn tới
            if not found:                          # dự phòng: dữ liệu dựng sẵn trong trang (RENDER_DATA)
                html = page.content()
                m = re.search(r'<script id="RENDER_DATA"[^>]*>(.*?)</script>', html, re.S)
                if m:
                    try:
                        for it in _items(json.loads(urllib.parse.unquote(m.group(1)))):
                            found.setdefault(it["id"], it)
                    except ValueError:
                        pass
            title = page.title() or ""
            name = next((v["author"] for v in found.values() if v["author"]), "") or re.sub(r"的抖音.*$", "", title).strip()
            if not found:
                text = (page.inner_text("body") or "")[:3000]
                if re.search(r"验证|captcha|滑块|安全验证", text + title, re.I):
                    raise RuntimeError("Douyin bắt xác minh (captcha). Dán cookie Douyin mới ở Cài đặt → Tải video Douyin, "
                                       "hoặc đặt WATCH_HEADLESS=0 để mở trình duyệt thấy được và tự bấm xác minh.")
                if re.search(r"登录", text) and len(text) < 600:
                    raise RuntimeError("Douyin đòi đăng nhập để xem kênh: dán cookie Douyin (đã đăng nhập) ở Cài đặt.")
                raise RuntimeError("Không đọc được danh sách video trên trang kênh (kênh không có video, để riêng tư, "
                                   "hoặc Douyin đổi giao diện).")
        finally:
            browser.close()
    vids = sorted(found.values(), key=lambda v: v["time"], reverse=True)
    return name, vids


# ------------------------------------------------------------------ kiểm tra định kỳ
def check(ch: dict, start_job, cookie_file: Path | None) -> list[dict]:
    """Kiểm tra 1 kênh → [video mới đã cho chạy]. Lỗi thì ghi last_error và ném lại."""
    try:
        name, vids = list_videos(ch["sec_uid"], cookie_file)
    except Exception as e:
        _update(ch["sec_uid"], last_check=time.time(), last_error=str(e)[:300])
        raise
    seen = ch.get("seen")
    if seen is None:                             # lần đầu: chỉ nhớ video đang có, trừ video đăng sau lúc thêm kênh
        new = [v for v in vids if v["time"] > ch.get("added", 0)]
        seen = []
    else:
        known = set(seen)
        new = [v for v in vids if v["id"] not in known]
    new = sorted(new, key=lambda v: v["time"])[-max_new():]   # cũ trước, tối đa WATCH_MAX_NEW video mới nhất
    started = []
    for v in new:
        try:
            start_job(v, name or ch.get("name") or "", ch.get("kind") or "normal", ch.get("profile") or "")
            started.append(v)
        except Exception as e:  # noqa: BLE001
            print(f"[watch] không tạo được dự án cho video {v['id']}: {e}", flush=True)
    seen = ([v["id"] for v in vids] + [x for x in seen if x not in {v["id"] for v in vids}])[:500]
    _update(ch["sec_uid"], name=name or ch.get("name", ""), seen=seen, last_check=time.time(), last_error="",
            count=len(vids), **({"last_new": time.time()} if started else {}))
    return started


def due(ch: dict) -> bool:
    return time.time() - (ch.get("last_check") or 0) >= hours() * 3600


def check_all(start_job, cookie_file: Path | None, notify=print, force: bool = False) -> dict:
    """Kiểm tra các kênh tới hạn (force: tất cả). Trả {sec_uid: số video mới | 'lỗi: …'}."""
    if not _CHECKING.acquire(blocking=False):
        return {}
    out = {}
    try:
        for ch in load()["channels"]:
            if not force and not due(ch):
                continue
            label = ch.get("name") or ch["sec_uid"][:16]
            old_err = ch.get("last_error", "")
            try:
                started = check(ch, start_job, cookie_file)
                out[ch["sec_uid"]] = len(started)
                label = next((c.get("name") for c in load()["channels"] if c["sec_uid"] == ch["sec_uid"]), "") or label
                if started:
                    notify(f"📡 Kênh <b>{label}</b> có {len(started)} video mới → đang xử lý:\n"
                           + "\n".join(f"• {v['desc'][:80] or v['id']}" for v in started))
                elif ch.get("seen") is None:
                    notify(f"📡 Đã bắt đầu theo dõi kênh <b>{label}</b>. Từ giờ có video mới là app tự làm.")
            except Exception as e:  # noqa: BLE001
                out[ch["sec_uid"]] = f"lỗi: {e}"
                if str(e)[:300] != old_err:      # cùng 1 lỗi chỉ báo 1 lần, khỏi nhắn mỗi 6 tiếng
                    notify(f"⚠️ Không kiểm tra được kênh <b>{label}</b>: {e}")
            time.sleep(5)                        # giữa các kênh nghỉ chút, đỡ bị Douyin chặn
    finally:
        _CHECKING.release()
    return out


def checking() -> bool:
    return _CHECKING.locked()


def start_loop(start_job, cookie_file: Path, notify):
    def loop():
        time.sleep(60)                           # mở app xong 1 phút mới kiểm tra, không tranh lúc khởi động
        while True:
            try:
                if _env("WATCH_ENABLED", "1") != "0" and any(due(c) for c in load()["channels"]):
                    check_all(start_job, cookie_file, notify)
            except Exception as e:  # noqa: BLE001
                print(f"[watch] {type(e).__name__}: {e}", flush=True)
            time.sleep(300)
    threading.Thread(target=loop, daemon=True, name="douyin-watch").start()
