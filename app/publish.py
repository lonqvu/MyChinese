"""Đăng video — CHỈ chạy với dự án đã được bạn duyệt (state.json: review = "approved").

Hiện chưa nối nền tảng nào: video đã duyệt được đóng gói sẵn vào publish_queue/<ngày>_<dự án>/
(video + tiêu đề + mô tả + hashtag) để bạn đăng tay, hoặc để bước đăng tự động (YouTube/Facebook/TikTok)
dùng sau này. Mỗi nền tảng sẽ là 1 hàm trong PLATFORMS, đọc từ PUBLISH_TARGETS trong .env.
PUBLISH_DIR trong .env = để thư mục đó (vd trong Google Drive trên máy → Drive tự tải lên, điện thoại mở app Drive là có).
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent   # thư mục gốc của app
QUEUE = HERE / "publish_queue"

PLATFORMS: dict = {}          # "youtube": hàm(d, pkg) -> link   (thêm sau)


class NotApproved(Exception):
    pass


def _read(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def target_dir(env: dict) -> tuple[Path, str]:
    """Thư mục đóng gói video đã duyệt + ghi chú nếu không dùng được thư mục đã chọn."""
    want = (env.get("PUBLISH_DIR") or "").strip().strip('"')
    if not want:
        return QUEUE, ""
    p = Path(want).expanduser()
    if p.is_dir() or p.parent.is_dir():          # thư mục con chưa có (vd "Video da duyet" trong Drive) → tự tạo
        return p, ""
    return QUEUE, (f"Không thấy thư mục {want} (Google Drive chưa mở / chưa đăng nhập?) → tạm để trong {QUEUE}. "
                   "Mở Google Drive trên máy rồi chép sang sau.")


def drive_folders() -> list[str]:
    """Đoán thư mục Google Drive trên máy (Drive for desktop: ổ G:\\My Drive …) để gợi ý trong Cài đặt."""
    import os
    import string
    names = ["My Drive", "Drive của tôi", "Mon Drive", "Meine Ablage"]
    cand = []
    if os.name == "nt":
        for ch in string.ascii_uppercase:
            for n in names:
                cand.append(Path(f"{ch}:/") / n)
    home = Path.home()
    cand += [home / "Google Drive" / n for n in names] + [home / "Google Drive", home / "GoogleDrive"]
    cand += list((home / "Library" / "CloudStorage").glob("GoogleDrive-*/*")) if (home / "Library").exists() else []
    out = []
    for c in cand:
        try:
            if c.is_dir() and str(c) not in out:
                out.append(str(c))
        except OSError:
            pass
    return out


def publish(d: Path, env: dict) -> str:
    st = _read(d / "state.json", {})
    if st.get("review") != "approved":                  # chốt chặn: chưa duyệt thì không bao giờ đăng
        raise NotApproved("Dự án chưa được duyệt, không đăng.")
    pkg = _read(d / "package.json", {}) or {}
    title = pkg.get("title") or st.get("name", d.name)
    desc = (pkg.get("description") or "").strip()
    tags = " ".join(pkg.get("hashtags", []))

    prof = re.sub(r'[<>:"/\\|?*]+', "_", (st.get("options") or {}).get("profile") or "").strip(" .")
    base, note = target_dir(env)
    out = (base / prof if prof else base) / f"{time.strftime('%Y%m%d')}_{d.name}"   # mỗi hồ sơ (kênh đăng) 1 thư mục
    try:
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(d / "output.mp4", out / "video.mp4")
    except OSError as e:                       # ổ Drive đầy / mất kết nối giữa chừng → vẫn có bản trên máy
        if base == QUEUE:
            raise
        note = f"Không chép được vào {base} ({e}) → tạm để trong {QUEUE}."
        out = (QUEUE / prof if prof else QUEUE) / f"{time.strftime('%Y%m%d')}_{d.name}"
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(d / "output.mp4", out / "video.mp4")
    if (d / "vi.srt").exists():
        shutil.copy2(d / "vi.srt", out / "phu_de.srt")
    (out / "noi_dung.txt").write_text(f"{title}\n\n{desc}\n\n{tags}\n", encoding="utf-8")

    links = []
    for name in [t.strip() for t in env.get("PUBLISH_TARGETS", "").split(",") if t.strip()]:
        fn = PLATFORMS.get(name)
        if fn:
            links.append(f"{name}: {fn(d, pkg)}")
    msg = "\n".join(links) if links else f"Đã để sẵn trong {out} (video, tiêu đề, mô tả, phụ đề)."
    return msg + (f"\n⚠ {note}" if note else "")
