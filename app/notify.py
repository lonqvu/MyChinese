"""Gửi thông báo Telegram khi một video xử lý xong hoặc lỗi.

Cấu hình trong .env:
  TELEGRAM_BOT_TOKEN=123456:ABC...      (lấy từ @BotFather)
  TELEGRAM_CHAT_ID=987654321            (app tự lấy khi bạn bấm Start với bot)
  TELEGRAM_SEND_VIDEO=1                 (gửi kèm video nếu <= 50MB)
  TELEGRAM_PROXY=socks5://127.0.0.1:1080  (tuỳ chọn, khi mạng chặn Telegram)
"""
from __future__ import annotations

import time
from pathlib import Path

import requests

API = "https://api.telegram.org/bot{token}/{method}"
MAX_VIDEO = 49 * 1024 * 1024          # Bot API giới hạn ~50MB khi upload


class TelegramError(Exception):
    pass


def _proxies(proxy: str | None):
    return {"http": proxy, "https": proxy} if proxy else None


def call(token: str, method: str, proxy: str | None = None, files=None, http_timeout=20, **params):
    if not token:
        raise TelegramError("Chưa nhập token bot.")
    try:
        r = requests.post(API.format(token=token, method=method), data=params, files=files,
                          proxies=_proxies(proxy), timeout=http_timeout)
    except requests.exceptions.ProxyError:
        raise TelegramError("Không kết nối được proxy. Kiểm tra lại địa chỉ proxy.")
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        raise TelegramError("Không kết nối được Telegram. Mạng ở Việt Nam đang chặn Telegram: "
                            "bật VPN hoặc nhập proxy rồi thử lại.")
    try:
        j = r.json()
    except ValueError:
        raise TelegramError(f"Telegram trả về lỗi HTTP {r.status_code}.")
    if not j.get("ok"):
        desc = j.get("description", "")
        if r.status_code == 401:
            raise TelegramError("Token bot không đúng. Copy lại token từ @BotFather.")
        if "chat not found" in desc:
            raise TelegramError("Bot chưa nhắn được cho bạn. Mở bot trên Telegram và bấm Start.")
        if "blocked by the user" in desc:
            raise TelegramError("Bạn đã chặn bot. Mở bot trên Telegram và bỏ chặn.")
        raise TelegramError(desc or "Telegram báo lỗi.")
    return j["result"]


def get_me(token, proxy=None) -> dict:
    return call(token, "getMe", proxy)


def find_chat_id(token, proxy=None) -> dict | None:
    """Lấy chat_id từ tin nhắn gần nhất người dùng gửi cho bot (sau khi bấm Start)."""
    try:
        ups = call(token, "getUpdates", proxy, http_timeout=20)
    except TelegramError as e:
        if "Conflict" in str(e):      # bot nhận lệnh đang đọc tin → đã kết nối từ trước, giữ chat_id cũ
            return None
        raise
    for u in reversed(ups):
        msg = u.get("message") or u.get("my_chat_member") or {}
        chat = msg.get("chat")
        if chat:
            name = chat.get("first_name") or chat.get("title") or chat.get("username") or ""
            return {"chat_id": str(chat["id"]), "name": name}
    return None


def send_message(token, chat_id, text, proxy=None):
    return call(token, "sendMessage", proxy, chat_id=chat_id, text=text,
                parse_mode="HTML", disable_web_page_preview="true")


def send_video(token, chat_id, path: Path, caption="", proxy=None):
    with open(path, "rb") as fh:
        return call(token, "sendVideo", proxy, files={"video": (path.name, fh, "video/mp4")},
                    http_timeout=600, chat_id=chat_id, caption=caption[:1000], parse_mode="HTML",
                    supports_streaming="true")


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _dur(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60} phút {sec % 60:02d} giây" if sec >= 60 else f"{sec} giây"


def job_text(job: dict, elapsed: float | None, link: str) -> str:
    name = _esc(job.get("name", job.get("id", "")))
    if job["status"] == "done":
        lines = [f"✅ <b>Xong:</b> {name}"]
        if elapsed:
            lines.append(f"Thời gian xử lý: {_dur(elapsed)}")
        s = job.get("sync")
        if s:
            line = f"Đồng bộ: {s['ok']}/{s['parts']} câu khớp"
            if s.get("review"):
                line += f", {s['review']} câu nên xem lại"
            lines.append(line)
    else:
        lines = [f"❌ <b>Lỗi:</b> {name}"]
        if job.get("failed_step_label"):
            lines.append(f"Hỏng ở bước: {_esc(job['failed_step_label'])}")
        if job.get("error"):
            lines.append(_esc(job["error"]))
    lines.append(f'\n<a href="{link}">Mở dự án</a> (trên máy chạy app)')
    return "\n".join(lines)


def notify_job(env: dict, job: dict, output: Path | None, elapsed: float | None, link: str, log=print):
    """Gọi sau khi job kết thúc. Không bao giờ ném lỗi ra ngoài."""
    token, chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat or env.get("TELEGRAM_ENABLED", "1") == "0":
        return
    proxy = env.get("TELEGRAM_PROXY") or None
    text = job_text(job, elapsed, link)
    for attempt in range(3):
        try:
            if (job["status"] == "done" and env.get("TELEGRAM_SEND_VIDEO", "1") == "1"
                    and output and output.exists() and output.stat().st_size <= MAX_VIDEO):
                send_video(token, chat, output, text, proxy)
            else:
                if job["status"] == "done" and output and output.exists() and output.stat().st_size > MAX_VIDEO:
                    text += f"\n(Video {output.stat().st_size // 2**20}MB, quá 50MB nên không gửi kèm.)"
                send_message(token, chat, text, proxy)
            return
        except TelegramError as e:
            log(f"[telegram] {e}")
            if "Token" in str(e) or "Start" in str(e):
                return
        except Exception as e:  # noqa: BLE001
            log(f"[telegram] {type(e).__name__}: {e}")
        time.sleep(5 * (attempt + 1))
