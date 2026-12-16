"""Đăng video — CHỈ chạy với dự án đã được bạn duyệt (state.json: review = "approved").

Hiện chưa nối nền tảng nào: video đã duyệt được đóng gói sẵn vào publish_queue/<ngày>_<dự án>/
(video + tiêu đề + mô tả + hashtag) để bạn đăng tay, hoặc để bước đăng tự động (YouTube/Facebook/TikTok)
dùng sau này. Mỗi nền tảng sẽ là 1 hàm trong PLATFORMS, đọc từ PUBLISH_TARGETS trong .env.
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


def publish(d: Path, env: dict) -> str:
    st = _read(d / "state.json", {})
    if st.get("review") != "approved":                  # chốt chặn: chưa duyệt thì không bao giờ đăng
        raise NotApproved("Dự án chưa được duyệt, không đăng.")
    pkg = _read(d / "package.json", {}) or {}
    title = pkg.get("title") or st.get("name", d.name)
    desc = (pkg.get("description") or "").strip()
    tags = " ".join(pkg.get("hashtags", []))

    prof = re.sub(r'[<>:"/\\|?*]+', "_", (st.get("options") or {}).get("profile") or "").strip(" .")
    out = (QUEUE / prof if prof else QUEUE) / f"{time.strftime('%Y%m%d')}_{d.name}"   # mỗi hồ sơ (kênh đăng) 1 thư mục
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
    return "\n".join(links) if links else f"Đã để sẵn trong {out} (video, tiêu đề, mô tả, phụ đề)."
