"""Douyin Dub — máy chủ cho giao diện web (FastAPI). Mở bằng DouyinDub.bat / douyin.sh, hoặc: python -m douyin_dub.web

Xử lý video do pipeline (douyin_dub.pipeline) làm trong tiến trình riêng; máy chủ chỉ quản lý dự án,
hàng đợi, tiến độ và các file. API chia theo nhóm: jobs, voices, system, settings, publishing, watch."""
import shutil
import socket
import sys
import threading
import webbrowser

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from douyin_dub import telegram_bot
from douyin_dub.web import bot_api, jobs, publishing, settings, system, tasks, voices, watch
from douyin_dub.web.common import ENV_FILE, HERE, JOBS, read_json, WEB
from douyin_dub.web.tasks import save_job_state

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


app = FastAPI(title="Douyin Dub")


@app.middleware("http")
async def no_stale_ui(request, call_next):
    """Giao diện (html/js/css) luôn hỏi lại server → cập nhật app xong là trình duyệt thấy bản mới ngay,
    không hiện giao diện cũ đã lưu. File không đổi thì server trả 304, vẫn nhanh."""
    resp = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


for group in (jobs, voices, system, settings, publishing, watch):
    app.include_router(group.router)
app.on_event("startup")(system.start_background_checks)   # kiểm tra AI / GPU, theo dõi kênh: chạy nền khi mở app
app.on_event("startup")(publishing.resume_framing)


@app.on_event("startup")
async def _quiet_connection_reset() -> None:
    """Windows: trình duyệt đóng kết nối (tắt tab, tải lại trang) làm asyncio in cả đoạn lỗi
    "ConnectionResetError: [WinError 10054]" — vô hại, chỉ làm rối cửa sổ app → bỏ qua đúng lỗi đó."""
    import asyncio
    loop = asyncio.get_running_loop()
    prev = loop.get_exception_handler()

    def handler(lp, ctx):
        if isinstance(ctx.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
            return
        (prev or (lambda l, c: l.default_exception_handler(c)))(lp, ctx)
    loop.set_exception_handler(handler)        # ghép khung bị ngắt lần trước (tắt app giữa chừng) → làm lại
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")      # giao diện: sau API để không che đường dẫn /api


def free_port(start=7860) -> int:
    for port in range(start, start + 50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def main():
    import uvicorn
    if not ENV_FILE.exists() and (HERE / ".env.example").exists():
        shutil.copy(HERE / ".env.example", ENV_FILE)
    for d in JOBS.iterdir():                     # dự án đang "chạy" khi tắt app → đánh dấu đã dừng
        st = read_json(d / "state.json")
        if st and st.get("status") in ("running", "queued"):
            save_job_state(d, status="stopped")
    port = tasks.PORT = free_port()
    telegram_bot.start(bot_api)
    url = f"http://127.0.0.1:{port}"
    print(f"\n  Douyin Dub đang chạy: {url}\n  Đóng cửa sổ này để tắt.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
