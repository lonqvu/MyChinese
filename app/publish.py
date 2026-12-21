"""Đăng video — CHỈ chạy với dự án đã được bạn duyệt (state.json: review = "approved").

Hiện chưa nối nền tảng nào: video đã duyệt được đóng gói sẵn vào publish_queue/<ngày>_<dự án>/
(video + tiêu đề + mô tả + hashtag) để bạn đăng tay, hoặc để bước đăng tự động (YouTube/Facebook/TikTok)
dùng sau này. Mỗi nền tảng sẽ là 1 hàm trong PLATFORMS, đọc từ PUBLISH_TARGETS trong .env.
PUBLISH_DIR trong .env = để thư mục đó (vd trong Google Drive trên máy → Drive tự tải lên, điện thoại mở app Drive là có).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import threading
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


# ------------------------------------------------------------------ khung bao quanh video (FRAME_IMAGE)
def frame_path(env: dict) -> Path | None:
    """FRAME_IMAGE trong .env: đường dẫn ảnh PNG khung (có vùng trong suốt để đặt video). Trống / không có → None."""
    raw = (env.get("FRAME_IMAGE") or "").strip().strip('"').strip("'")
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_file() else None


def frame_hole(png: Path) -> dict:
    """Tìm chỗ đặt video trong ảnh khung: vùng trong suốt chứa tâm ảnh (không có thì vùng trong suốt lớn nhất).
    Trả {W, H, x, y, w, h} (số chẵn cho ffmpeg). Lỗi rõ ràng nếu ảnh không có chỗ trong suốt."""
    import numpy as np
    from PIL import Image
    try:
        im = Image.open(png)
    except Exception:  # noqa: BLE001
        raise ValueError("File này không phải ảnh (cần ảnh PNG có nền trong suốt).") from None
    if "A" not in im.getbands() and im.mode != "P":
        raise ValueError("Ảnh khung không có vùng trong suốt (cần PNG nền trong suốt ở chỗ đặt video).")
    a = np.array(im.convert("RGBA"))[:, :, 3]
    H, W = a.shape
    clear = (a < 40).astype(np.uint8)
    if clear.sum() < W * H * 0.05:
        raise ValueError("Vùng trong suốt của ảnh khung quá nhỏ (dưới 5% ảnh) để đặt video.")
    import cv2
    n, lab, stats, _ = cv2.connectedComponentsWithStats(clear, connectivity=4)
    k = lab[H // 2, W // 2]
    if k == 0:                                     # tâm ảnh không trong suốt → lấy vùng trong suốt lớn nhất
        k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = (int(stats[k, i]) for i in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
    pad = 2                                        # lấn 2px dưới viền khung → không hở mép
    x, y = max(x - pad, 0), max(y - pad, 0)
    w, h = min(w + 2 * pad, W - x), min(h + 2 * pad, H - y)
    ev = lambda v: v // 2 * 2                      # noqa: E731
    return {"W": ev(W), "H": ev(H), "x": ev(x), "y": ev(y), "w": ev(w), "h": ev(h)}


def _probe_size(mp4: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(mp4)], capture_output=True, text=True).stdout.strip()
    w, h = (int(v) for v in out.split(",")[:2])
    return w, h


def frame_filter(hole: dict, vw: int, vh: int) -> str:
    """Video vào chỗ trống của khung: cùng tỷ lệ (lệch < ~20%) → phủ kín, cắt chút mép; lệch nhiều (video ngang
    trong khung dọc) → video nguyên khung ở giữa, phần dư lấp bằng chính video làm mờ. Rồi phủ ảnh khung lên trên."""
    W, H, x, y, w, h = (hole[k] for k in ("W", "H", "x", "y", "w", "h"))
    if abs(math.log((vw / vh) / (w / h))) < 0.18:
        v = f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1[v]"
    else:
        v = (f"[0:v]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
             f"gblur=sigma=28,eq=brightness=-0.12,setsar=1[bg];"
             f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v]")
    return (v + f";[v]pad={W}:{H}:{x}:{y}:black[p];[1:v]scale={W}:{H},format=rgba[f];"
            f"[p][f]overlay=0:0:format=auto,format=yuv420p[out]")


def apply_frame(src: Path, png: Path, dst: Path) -> None:
    """Ghép khung: GPU NVIDIA nếu có, không được thì CPU. Ghi ra file tạm rồi đổi tên (không để file dở)."""
    hole = frame_hole(png)
    vw, vh = _probe_size(src)
    tmp = dst.with_name(dst.stem + ".tmp.mp4")
    base = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-i", str(png),
            "-filter_complex", frame_filter(hole, vw, vh), "-map", "[out]", "-map", "0:a?", "-c:a", "copy"]
    err = ""
    for enc in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "21"], ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]):
        r = subprocess.run(base + enc + ["-movflags", "+faststart", str(tmp)], capture_output=True, text=True)
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(dst)
            return
        err = (r.stderr or "").strip().splitlines()[-1:] or ["?"]
        err = err[0]
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"ffmpeg ghép khung lỗi: {err}")


def _framed_copy(src: Path, png: Path, out: Path):
    """Chạy nền: ghép khung vào video trong thư mục đăng; lỗi thì để video không khung + ghi chú lỗi."""
    try:
        apply_frame(src, png, out / "video.mp4")
        (out / "dang_ghep_khung.txt").unlink(missing_ok=True)
        (out / "loi_ghep_khung.txt").unlink(missing_ok=True)
        print(f"✓ Đã ghép khung: {out / 'video.mp4'}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"! Ghép khung lỗi ({out.name}): {e}", flush=True)
        shutil.copy2(src, out / "video.mp4")
        (out / "dang_ghep_khung.txt").unlink(missing_ok=True)
        (out / "loi_ghep_khung.txt").write_text(f"Không ghép được khung: {e}\nĐã để video không khung.\n", encoding="utf-8")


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
    frame = frame_path(env)
    if (env.get("FRAME_IMAGE") or "").strip() and not frame:
        note = (note + " " if note else "") + "Không thấy ảnh khung (FRAME_IMAGE) → để video không khung."
    put = (lambda o: (o / "dang_ghep_khung.txt").write_text("Đang ghép khung, xong sẽ có video.mp4\n", encoding="utf-8")) \
        if frame else (lambda o: shutil.copy2(d / "output.mp4", o / "video.mp4"))
    try:
        out.mkdir(parents=True, exist_ok=True)
        put(out)
    except OSError as e:                       # ổ Drive đầy / mất kết nối giữa chừng → vẫn có bản trên máy
        if base == QUEUE:
            raise
        note = f"Không chép được vào {base} ({e}) → tạm để trong {QUEUE}."
        out = (QUEUE / prof if prof else QUEUE) / f"{time.strftime('%Y%m%d')}_{d.name}"
        out.mkdir(parents=True, exist_ok=True)
        put(out)
    if frame:                                  # ghép khung mất 1-3 phút → chạy nền, không bắt nút Duyệt chờ
        threading.Thread(target=_framed_copy, args=(d / "output.mp4", frame, out), daemon=True).start()
    if (d / "vi.srt").exists():
        shutil.copy2(d / "vi.srt", out / "phu_de.srt")
    (out / "noi_dung.txt").write_text(f"{title}\n\n{desc}\n\n{tags}\n", encoding="utf-8")

    links = []
    for name in [t.strip() for t in env.get("PUBLISH_TARGETS", "").split(",") if t.strip()]:
        fn = PLATFORMS.get(name)
        if fn:
            links.append(f"{name}: {fn(d, pkg)}")
    msg = "\n".join(links) if links else f"Đã để sẵn trong {out} (video, tiêu đề, mô tả, phụ đề)."
    if frame:
        msg += "\nĐang ghép khung vào video (1-3 phút), xong video.mp4 sẽ có trong thư mục đó."
    return msg + (f"\n⚠ {note}" if note else "")
