"""[1] Lấy video: file có sẵn hoặc tải từ link (Douyin, Bilibili, YouTube…)."""
import re
import shutil
import subprocess
from pathlib import Path

from douyin_dub.pipeline.util import done, duration, progress, sh


def _valid_video(p: Path) -> bool:
    try:
        return p.exists() and duration(p) > 0.5
    except Exception:  # noqa: BLE001
        return False


def step_ingest(src: str, wd: Path, cookies_browser: str | None, force=False, cookies_file: str | None = None):
    print("[1] Lấy video")
    if done(wd, "input.mp4", force=force):
        return
    from douyin_dub.sources import douyin
    if re.match(r"https?://", src) or re.search(r"https?://\S*douyin\.com", src):
        src = douyin.find_url(src)
        out = wd / "input.mp4"
        if douyin.is_douyin(src):           # Douyin: tự tải trước (yt-dlp hay đòi cookie "fresh")
            try:
                info = douyin.douyin(src, out, cookies_file, on_progress=lambda f: progress(0.9 * f))
                if _valid_video(out):
                    if info.get("title"):
                        print(f"  tiêu đề: {info['title'][:80]}" + (f" — {info['author']}" if info.get("author") else ""))
                    return
                out.unlink(missing_ok=True)
                print("  ! file tải trực tiếp không mở được → thử yt-dlp")
            except douyin.FetchError as e:
                print(f"  ! tự tải Douyin không được: {e} → thử yt-dlp")
            except Exception as e:  # noqa: BLE001
                print(f"  ! tự tải Douyin lỗi lạ: {type(e).__name__}: {str(e)[:160]} → thử yt-dlp")
        cmd = ["yt-dlp", "-f", "mp4/bestvideo+bestaudio/best", "--merge-output-format", "mp4",
               "-o", out, src]
        ck = douyin.netscape_file(cookies_file, wd / "cookies.yt.txt") if cookies_file else None
        if ck:                                    # yt-dlp ghi đè file cookie → đưa bản sao, không đưa file gốc
            cmd[1:1] = ["--cookies", ck]
        if cookies_browser:
            cmd[1:1] = ["--cookies-from-browser", cookies_browser]
        try:
            sh(cmd)
        except FileNotFoundError:
            raise RuntimeError("Không tải được video từ link, máy chưa có yt-dlp để thử cách dự phòng "
                               "(chạy lại cài đặt để cài)") from None
        except subprocess.CalledProcessError:
            raise RuntimeError("Không tải được video từ link (cả tự tải lẫn yt-dlp đều hỏng) — "
                               "xem các dòng ! và ERROR: ở trên") from None
    else:
        shutil.copy(src, wd / "input.mp4")
