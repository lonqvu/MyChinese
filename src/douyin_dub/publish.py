"""Đăng video — CHỈ chạy với dự án đã được bạn duyệt (state.json: review = "approved").

Hiện chưa nối nền tảng nào: video đã duyệt được đóng gói sẵn vào publish_queue/<ngày>_<dự án>/
(video + tiêu đề + mô tả + hashtag) để bạn đăng tay, hoặc để bước đăng tự động (YouTube/Facebook/TikTok)
dùng sau này. Mỗi nền tảng sẽ là 1 hàm trong PLATFORMS, đọc từ PUBLISH_TARGETS trong .env.
PUBLISH_DIR trong .env = để thư mục đó (vd trong Google Drive trên máy → Drive tự tải lên, điện thoại mở app Drive là có).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from douyin_dub.paths import ROOT as HERE   # thư mục gốc của app
QUEUE = HERE / "publish_queue"

PLATFORMS: dict = {}          # "youtube": hàm(d, pkg) -> link   (thêm sau)


class NotApproved(Exception):
    pass


def _write_json(p: Path, data) -> None:
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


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
    return usable_frame(p) if p.is_file() else None


def usable_frame(p: Path) -> Path:
    """Ảnh khung không có vùng trong suốt (thường gặp với khung do AI vẽ: giữa là màu trắng đặc) → tự làm 1 bản
    có vùng màu trơn ở giữa thành trong suốt, phóng lên 1080x1920 nếu nhỏ hơn, lưu ở cache/frames (làm 1 lần).
    Không tìm được vùng trơn đủ lớn → trả ảnh gốc (frame_hole sẽ báo lỗi rõ ràng)."""
    import numpy as np
    from PIL import Image
    try:
        im = Image.open(p)
        if ("A" in im.getbands() or im.mode == "P") and (np.array(im.convert("RGBA"))[:, :, 3] < 40).mean() >= 0.05:
            return p                                    # đã có vùng trong suốt
    except Exception:  # noqa: BLE001
        return p
    out = HERE / "cache" / "frames" / f"{p.stem}_{int(p.stat().st_mtime)}_{p.stat().st_size}.png"
    if out.exists():
        return out
    try:
        if make_transparent_hole(p, out):
            return out
    except Exception as e:  # noqa: BLE001
        print(f"! Không tự làm được vùng trong suốt cho khung ({e})", flush=True)
    return p


def make_transparent_hole(src: Path, out: Path) -> bool:
    """Vùng màu trơn (gần 1 màu) chứa tâm ảnh, chiếm ≥ 20% ảnh → trong suốt (nới thêm 2px ăn viền khử răng cưa).
    Ảnh nhỏ hơn 1080 bề ngang thì phóng lên giữ tỉ lệ."""
    import cv2
    import numpy as np
    from PIL import Image
    im = Image.open(src).convert("RGB")
    if abs(im.width / im.height - 9 / 16) < 0.02:          # gần 9:16 → đúng 1080x1920 (lệch 1px ra video 1918)
        im = im.resize((1080, 1920), Image.LANCZOS)
    elif im.width < 1080:
        h = round(im.height * 1080 / im.width / 2) * 2       # chiều cao chẵn (video yuv420 cần số chẵn)
        im = im.resize((1080, h), Image.LANCZOS)
    a = np.array(im)
    H, W = a.shape[:2]
    c = np.median(a[H // 2 - 20:H // 2 + 20, W // 2 - 20:W // 2 + 20].reshape(-1, 3), 0)
    same = (np.abs(a.astype(np.int16) - c).max(2) < 30).astype(np.uint8)
    if not same[H // 2, W // 2]:
        return False
    hole = None
    for k in (1, 9, 21):        # ô cùng màu nền khung: nét viền tối của hình trang trí có thể nối thông trong/ngoài ô
        core = cv2.erode(same, np.ones((k, k), np.uint8)) if k > 1 else same.copy()   # → co lại để cắt chỗ nối mảnh
        if not core[H // 2, W // 2]:
            break
        ff, m = core.copy(), np.zeros((H + 2, W + 2), np.uint8)
        cv2.floodFill(ff, m, (W // 2, H // 2), 2)
        reg = (ff == 2).astype(np.uint8)
        ys, xs = np.where(reg)
        if min(xs.min(), ys.min()) <= 2 or xs.max() >= W - 3 or ys.max() >= H - 3:
            continue                                         # chạm mép ảnh → đã lan ra nền ngoài khung
        if k > 1:
            reg = cv2.dilate(reg, np.ones((k, k), np.uint8)) & same
        hole = cv2.morphologyEx(reg, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        break
    if hole is None or hole.mean() < 0.12:
        return False
    hole = cv2.dilate(hole, np.ones((5, 5), np.uint8))
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.dstack([a, np.where(hole > 0, 0, 255).astype(np.uint8)]), "RGBA").save(out)
    print(f"  Khung không có vùng trong suốt → tự làm vùng giữa trong suốt: {out.name}", flush=True)
    return True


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


# ------------------------------------------------------------------ thay tiêu đề in sẵn trên khung (FRAME_TITLE)
_FONT = HERE / "web" / "fonts" / "BeVietnamPro-SemiBold.ttf"
_OCR = None


def _ocr():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    return _OCR


def clean_title(t: str) -> str:
    """Bỏ emoji / hashtag / ký tự lạ khỏi tiêu đề trước khi in lên khung."""
    t = re.sub(r"#\S+", " ", t or "")
    t = "".join(ch for ch in t if ch.isalnum() or ch.isspace() or ch in ",.!?:;-–—'\"“”‘’()…%&/+")
    return re.sub(r"\s+", " ", t).strip(" -–—,")


def frame_text_lines(png: Path, hole: dict | None = None) -> list[dict]:
    """Các dòng chữ in sẵn PHÍA TRÊN chỗ đặt video (tiêu đề mẫu của khung). Chữ nhỏ (tên kênh…) và chữ
    phía dưới (vd "TẬP 01") giữ nguyên. Mỗi dòng: {box: [x0,y0,x1,y1], poly, color: (r,g,b)}."""
    import numpy as np
    from PIL import Image
    hole = hole or frame_hole(png)
    im = Image.open(png).convert("RGBA").resize((hole["W"], hole["H"]))
    rgba = np.array(im)
    rgb = (rgba[:, :, :3].astype(np.float32) * (rgba[:, :, 3:4] / 255.0)).astype(np.uint8)   # chỗ trong suốt → đen
    res, _ = _ocr()(rgb[:, :, ::-1].copy())
    out = []
    for poly, txt, sc in res or []:
        pts = np.array(poly, dtype=np.float32)
        x0, y0 = pts.min(0)
        x1, y1 = pts.max(0)
        if y1 > hole["y"] + 4 or sc < 0.5:
            continue
        out.append({"box": [int(x0), int(y0), int(x1), int(y1)], "poly": pts.tolist(), "text": txt})
    if not out:
        return []
    hmax = max(l["box"][3] - l["box"][1] for l in out)
    out = [l for l in out if l["box"][3] - l["box"][1] >= hmax * 0.6]    # chữ nhỏ (tên kênh…) để nguyên
    out.sort(key=lambda l: l["box"][1])
    lum = rgb.astype(np.float32).mean(2)
    for l in out:                                   # màu chữ: các điểm khác nền nhiều nhất trong ô chữ
        x0, y0, x1, y1 = l["box"]                   # (chữ sáng trên nền tối, hoặc chữ tối trên ô tiêu đề sáng)
        reg, lr = rgb[y0:y1, x0:x1].reshape(-1, 3), lum[y0:y1, x0:x1].reshape(-1)
        ring = np.concatenate([lum[y0:y1, x0:x0 + 3].reshape(-1), lum[y0:y1, x1 - 3:x1].reshape(-1)])
        bg = float(np.median(ring)) if len(ring) else float(np.median(lr))   # nền: mép trái / phải ô chữ
        dist = np.abs(lr - bg)
        ink = reg[dist > max(40.0, dist.max() * 0.5)]
        l["color"] = tuple(int(v) for v in np.median(ink, 0)) if len(ink) else (255, 255, 255)
    return out


def _wrap(words: list[str], k: int, width) -> list[str]:
    """Chia tiêu đề thành k dòng cân nhau (dòng dài nhất ngắn nhất)."""
    import itertools
    n = len(words)
    if k <= 1 or n < 2:
        return [" ".join(words)]
    k = min(k, n)
    best, bw = None, 1e18
    for cuts in itertools.combinations(range(1, n), k - 1):
        b = (0, *cuts, n)
        lines = [" ".join(words[b[i]:b[i + 1]]) for i in range(k)]
        w = max(width(t) for t in lines) + 0.01 * sum(len(t) for t in lines[:1])   # hoà thì dòng 1 ngắn hơn
        punct = sum(1 for i in range(k - 1) if re.search(r"[,.!?:;…]$", lines[i]))
        w *= 1 - 0.18 * punct / (k - 1)          # ưu tiên xuống dòng sau dấu phẩy / chấm (không cắt giữa cụm)
        if w < bw:
            best, bw = lines, w
    return best


def _erase(rgba, mask):
    """Xoá vùng `mask` (uint8, >0 = xoá) trên ảnh khung RGBA tại chỗ: lấp bằng màu nền làm mượt lấy từ chỗ KHÔNG
    bị xoá ngay quanh đó, bỏ cả điểm sáng (đường kẻ, hoạ tiết) để không loang màu vào (nền khung thường phẳng /
    chuyển màu nhẹ)."""
    import cv2
    import numpy as np
    rgb = np.ascontiguousarray(rgba[:, :, :3])
    ring = (cv2.dilate(mask, np.ones((9, 9), np.uint8)) > 0) & (mask == 0)
    base = np.median(rgb[ring], 0) if ring.any() else np.zeros(3)          # màu nền ngay sát chỗ xoá
    keep = ((mask == 0) & (np.abs(rgb.astype(np.float32) - base).max(2) < 40)).astype(np.float32)
    num = cv2.GaussianBlur(rgb.astype(np.float32) * keep[:, :, None], (0, 0), 18)
    den = cv2.GaussianBlur(keep, (0, 0), 18)[:, :, None]
    fill = np.where(den > 1e-3, num / np.maximum(den, 1e-3), cv2.inpaint(rgb, mask, 5, cv2.INPAINT_TELEA))
    soft = cv2.GaussianBlur((mask > 0).astype(np.float32), (0, 0), 2)[:, :, None]
    rgba[:, :, :3] = np.clip(fill * soft + rgb.astype(np.float32) * (1 - soft), 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.where(mask > 0, 255, rgba[:, :, 3])


def _free_box(rgba, box, y_max: int):
    """Phần trống của ô chứa tiêu đề (sau khi đã xoá chữ mẫu): mở rộng từ giữa ô chữ ra 4 phía, cột (đo ở nửa giữa
    ô chữ) / hàng nào ≥ 92% điểm cùng màu nền ô thì còn trống, gặp mèo / biểu tượng / viền ô thì dừng. Chừa lề bằng 1/4 chiều
    cao. Trả (x0, y0, x1, y1), hoặc None nếu ô trống phủ gần hết bề ngang (khung nền trơn → giữ cách đặt cũ)."""
    import numpy as np
    H, W = rgba.shape[:2]
    x0, y0, x1, y1 = (int(v) for v in box)
    rgb = rgba[:, :, :3].astype(np.int16)
    pc = np.median(rgb[y0:y1, x0:x1].reshape(-1, 3), 0)
    free = np.abs(rgb - pc).max(2) < 40
    q = max(2, (y1 - y0) // 4)                  # đo ở khúc giữa ô chữ: chân mèo / hình đè mép trên ô không chặn
    band = free[(y0 + y1) // 2 - q:(y0 + y1) // 2 + q]
    cx = (x0 + x1) // 2
    L = cx
    while L > 0 and band[:, L - 1].mean() >= 0.92:
        L -= 1
    R = cx
    while R < W - 1 and band[:, R + 1].mean() >= 0.92:
        R += 1
    if R - L >= 0.95 * W:
        return None
    cols = free[:, L:R + 1]
    cy = (y0 + y1) // 2
    T = cy
    while T > 0 and cols[T - 1].mean() >= 0.92:
        T -= 1
    B = cy
    while B < y_max - 1 and cols[B + 1].mean() >= 0.92:
        B += 1
    m = (B - T) * 0.12
    return (L + 2 * m, T + m, R - 2 * m, B - m) if R - L > 4 * m and B - T > 2 * m else None


def frame_with_title(png: Path, title: str, out_png: Path, lines: list[dict] | None = None) -> bool:
    """Ảnh khung mới: xoá tiêu đề mẫu phía trên video, viết tiêu đề của video vào đúng chỗ đó (giữ màu từng dòng,
    căn giữa, tự co chữ). Không thấy chữ trên khung → False (dùng khung gốc)."""
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    hole = frame_hole(png)
    lines = frame_text_lines(png, hole) if lines is None else lines
    if not lines:
        return False
    W, H = hole["W"], hole["H"]
    rgba = np.array(Image.open(png).convert("RGBA").resize((W, H)))
    rgb = np.ascontiguousarray(rgba[:, :, :3])
    lum = rgb.astype(np.float32).mean(2)
    mask = np.zeros((H, W), np.uint8)
    for l in lines:                                 # xoá: chỉ các nét chữ (khác nền) trong ô chữ nới rộng cho dấu
        x0, y0, x1, y1 = l["box"]
        e = int((y1 - y0) * 0.22)
        Y0, Y1 = max(y0 - e, 0), min(y1 + e, hole["y"])
        bg = float(np.median(lum[Y0:Y1, max(x0 - 6, 0):min(x1 + 6, W)]))
        bg_rgb = np.median(rgb[Y0:Y1, max(x0 - 6, 0):min(x1 + 6, W)].reshape(-1, 3), 0)
        X0, X1 = 0, W                               # cả hàng ngang: OCR sót 1 phần chữ mẫu (vd chữ sát hình mèo) vẫn xoá
        reg = lum[Y0:Y1, X0:X1]
        diff = np.abs(reg - bg)
        sub = (diff > 14).astype(np.uint8)
        strong = (diff > 60).astype(np.uint8)      # nét đậm: bóng mờ dưới hình trang trí không nối được dấu chữ vào hình
        n, lab, st, _ = cv2.connectedComponentsWithStats(strong, connectivity=8)
        hh, ww = sub.shape
        kept, accents = [], []
        for k in range(1, n):                       # viền ô / hình chạy ra ngoài vùng chữ → không phải chữ, giữ
            x, y, w, h = st[k, :4]
            cy_ = Y0 + y + h / 2
            col = rgb[Y0:Y1, X0:X1][lab == k].mean(0)
            if (x == 0 or y == 0 or x + w >= ww or y + h >= hh
                    or not (y0 <= cy_ <= y1)                    # nằm ngoài dòng chữ (viền ô phía trên / dưới)
                    or np.abs(col - np.array(l.get("color", col))).max() > 90):   # khác màu chữ (vd đệm chân mèo)
                strong[lab == k] = 0
            elif x + w < x0 - 6 or x > x1 + 6:      # ngoài ô chữ OCR: chỉ xoá nét được nền ô bao quanh (là chữ mẫu
                a0, b0 = max(y - 4, 0), max(x - 4, 0)  # OCR bỏ sót), không xoá mắt / miệng mèo, viền biểu tượng
                comp = (lab[a0:y + h + 4, b0:x + w + 4] == k).astype(np.uint8)
                ring = (cv2.dilate(comp, np.ones((9, 9), np.uint8)) > 0) & (comp == 0)
                near = rgb[Y0 + a0:Y0 + y + h + 4, b0:x + w + 4][ring].astype(np.int16)
                if not len(near) or (np.abs(near - bg_rgb).max(1) < 30).mean() < 0.75:   # viền biểu tượng: 1 nửa là màu bên trong
                    strong[lab == k] = 0
                    if st[k, 4] < (y1 - y0) ** 2 * 0.06:
                        accents.append(k)           # nét nhỏ sát hình (vd dấu mũ chữ Ê dưới chân mèo): xét lại bên dưới
                else:
                    kept.append(k)
            else:
                kept.append(k)
        for k in accents:                           # dấu nhỏ nằm ngay trên / dưới 1 chữ đã xoá → là dấu của chữ đó, xoá luôn
            x, y, w, h = st[k, :4]
            for j in kept:
                xj, yj, wj, hj = st[j, :4]
                if x < xj + wj and xj < x + w and (yj - (y + h) < (y1 - y0) * 0.25) and (y - (yj + hj) < (y1 - y0) * 0.25):
                    strong[lab == k] = 1
                    break
        sub &= cv2.dilate(strong, np.ones((7, 7), np.uint8))   # nét chữ + quầng mờ sát nét
        mask[Y0:Y1, X0:X1] |= sub
    _erase(rgba, cv2.dilate(mask * 255, np.ones((13, 13), np.uint8)))   # cả quầng mờ quanh nét chữ

    title = clean_title(title)
    img = Image.fromarray(rgba, "RGBA")
    if title:
        X0 = min(l["box"][0] for l in lines)
        X1 = max(l["box"][2] for l in lines)
        Y0 = min(l["box"][1] for l in lines)
        Y1 = max(l["box"][3] for l in lines)
        cx, cy = (X0 + X1) / 2, (Y0 + Y1) / 2
        avail_w = max(X1 - X0, W * 0.86)
        avail_w = min(avail_w, 2 * min(cx, W - cx) - W * 0.04)
        lh0 = float(np.median([l["box"][3] - l["box"][1] for l in lines]))
        avail_h = (Y1 - Y0) + lh0 * 0.6          # tiêu đề dài: được lấn lên khoảng trống phía trên một chút
        panel = _free_box(rgba, (X0, Y0, X1, Y1), hole["y"])
        boxed = False
        if panel:                                 # ô tiêu đề có màu riêng (vd ô kem giữa mèo và bàn chân)
            px0, py0, px1, py1 = panel
            if px1 - px0 < avail_w or py1 - py0 < avail_h:
                # căn giữa phần trống của ô (không theo ô chữ OCR: OCR sót 1 phần chữ mẫu → tâm lệch, chữ bị ép hẹp)
                avail_w, avail_h = px1 - px0, min(avail_h, py1 - py0)
                cx, cy, boxed = (px0 + px1) / 2, (py0 + py1) / 2, True
        fs0 = max(12, int(lh0 * 0.74))              # cỡ chữ gốc (ô chữ OCR ≈ 1.35 × cỡ chữ)
        words = title.split()
        best = None
        for k in (1, 2, 3):
            if k > 1 and len(words) < 2 * k:      # mỗi dòng ít nhất 2 chữ ("Bí / mật" trông kỳ)
                continue
            fs = fs0
            while fs >= 12:
                font = ImageFont.truetype(str(_FONT), fs)
                ls = _wrap(words, k, lambda t: font.getlength(t))
                lh = fs * (1.18 if boxed else 1.32)       # chữ trong ô: giãn dòng hẹp hơn cho chữ to
                fits_h = lh * len(ls) <= avail_h or (len(ls) <= len(lines) and not boxed)
                if max(font.getlength(t) for t in ls) <= avail_w and fits_h:
                    break
                fs -= 2
            score = fs + (3 if len(ls) == len(lines) else 0)
            if best is None or score > best[0]:
                best = (score, fs, ls)
        _, fs, ls = best
        font = ImageFont.truetype(str(_FONT), fs)
        lh = fs * (1.18 if boxed else 1.32)
        dr = ImageDraw.Draw(img)
        top = min(cy - lh * len(ls) / 2, Y1 + lh0 * 0.1 - lh * len(ls))   # cao hơn chữ mẫu → đẩy lên, không đè đường kẻ dưới
        top = max(top, Y1 + lh0 * 0.1 - avail_h) if len(ls) > len(lines) else cy - lh * len(ls) / 2
        if boxed:
            top = cy - lh * len(ls) / 2
        cols = [l["color"] for l in lines]
        for i, t in enumerate(ls):
            col = cols[min(i * len(cols) // len(ls), len(cols) - 1)]
            dr.text((cx, top + lh * (i + 0.5)), t, font=font, fill=(*col, 255), anchor="mm",
                    stroke_width=max(1, fs // 36), stroke_fill=(*col, 255))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return True


EPISODE_RE = re.compile(r"(t[aạậâấầ]p|ep\.?|episode|phần)\s*\d+", re.I)


def _lines_below(rgba, hole: dict) -> list[dict]:
    """Các dòng chữ PHÍA DƯỚI chỗ đặt video: {box, text}."""
    import numpy as np
    rgb = (rgba[:, :, :3].astype(np.float32) * (rgba[:, :, 3:4] / 255.0)).astype(np.uint8)
    res, _ = _ocr()(rgb[:, :, ::-1].copy())
    out = []
    for poly, txt, sc in res or []:
        pts = np.array(poly, dtype=np.float32)
        (x0, y0), (x1, y1) = pts.min(0), pts.max(0)
        if y0 >= hole["y"] + hole["h"] - 4 and sc >= 0.5:
            out.append({"box": [int(x0), int(y0), int(x1), int(y1)], "text": txt.strip()})
    return out


def _badge_mask(rgba, box: list[int]):
    """Vùng nhãn chứa dòng chữ `box` (vd ô vàng "TẬP 01") + đường kẻ trang trí cùng hàng hai bên."""
    import cv2
    import numpy as np
    H, W = rgba.shape[:2]
    x0, y0, x1, y1 = box
    h = y1 - y0
    Y0, Y1 = max(int(y0 - 1.5 * h), 0), min(int(y1 + 1.5 * h), H)
    rgb = rgba[Y0:Y1, :, :3].astype(np.int16)
    bg = np.median(rgb.reshape(-1, 3), 0)                      # nền của cả dải hàng này
    diff = (np.abs(rgb - bg).max(2) > 30).astype(np.uint8)      # khác nền: nhãn, chữ, đường kẻ
    n, lab, st, _ = cv2.connectedComponentsWithStats(diff, connectivity=8)
    mask = np.zeros((H, W), np.uint8)
    cy0, cy1 = y0 - Y0, y1 - Y0
    hit = [k for k in range(1, n)                                 # vùng chạm ô chữ: nhãn + chữ
           if st[k, 0] < x1 and st[k, 0] + st[k, 2] > x0 and st[k, 1] < cy1 and st[k, 1] + st[k, 3] > cy0]
    if not hit:
        return mask
    top = min(st[k, 1] for k in hit)
    bot = max(st[k, 1] + st[k, 3] for k in hit)
    for k in range(1, n):
        x, y, w, hh = st[k, :4]
        mid = y + hh / 2
        side = k not in hit and top <= mid <= bot and hh <= (bot - top) * 0.6 and w >= 3 * hh   # đường kẻ ngang cùng hàng
        if k in hit or side:
            mask[Y0:Y1][lab == k] = 255
    return cv2.dilate(mask, np.ones((15, 15), np.uint8))       # cả viền khử răng cưa (không để lại bóng mờ)


def frame_bottom(png: Path, out_png: Path, episode: str = "", channel: str = "") -> bool:
    """Sửa chữ phía dưới video trên khung: episode="bo" → xoá nhãn tập (ô "TẬP 01" + đường kẻ hai bên);
    channel="@ten" → thay dòng tên kênh (@…) bằng tên mới, giữ màu và cỡ chữ. Không đổi gì → False."""
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    hole = frame_hole(png)
    W, H = hole["W"], hole["H"]
    rgba = np.array(Image.open(png).convert("RGBA").resize((W, H)))
    lines = _lines_below(rgba, hole)
    channel = channel.strip()
    if channel and not channel.startswith("@"):
        channel = "@" + channel
    changed, draw = False, None
    if episode.strip().lower() in ("bo", "bỏ", "0", "off", "remove"):
        for l in [l for l in lines if EPISODE_RE.search(l["text"])]:
            m = _badge_mask(rgba, l["box"])
            if m.any():
                _erase(rgba, m)
                changed = True
    if channel:
        for l in [l for l in lines if l["text"].startswith("@")][:1]:
            x0, y0, x1, y1 = l["box"]
            rgb = rgba[:, :, :3]
            lum = rgb.astype(np.float32).mean(2)
            reg, lr = rgb[y0:y1, x0:x1].reshape(-1, 3), lum[y0:y1, x0:x1].reshape(-1)
            bgl = float(np.median(lr))
            ink = reg[np.abs(lr - bgl) > max(40.0, (np.abs(lr - bgl).max()) * 0.5)]
            color = tuple(int(v) for v in np.median(ink, 0)) if len(ink) else (255, 255, 255)
            m = np.zeros((H, W), np.uint8)
            e = int((y1 - y0) * 0.5)                  # ô OCR hay hẹp hơn nét chữ thật → nới rộng khi xoá
            Y0, Y1, X0, X1 = max(y0 - e, 0), min(y1 + e, H), max(x0 - 2 * e, 0), min(x1 + 2 * e, W)
            m[Y0:Y1, X0:X1] = (np.abs(lum[Y0:Y1, X0:X1] - bgl) > 14).astype(np.uint8) * 255
            rows = np.where(m[Y0:Y1, X0:X1].any(1))[0]
            ink_h = (rows[-1] - rows[0] + 1) if len(rows) else (y1 - y0)   # chiều cao nét chữ cũ (cả @, chữ có đuôi)
            _erase(rgba, cv2.dilate(m, np.ones((11, 11), np.uint8)))
            fs = max(12, int(ink_h))                  # cỡ chữ mới: nét chữ cao bằng nét chữ cũ
            while fs > 12:
                font = ImageFont.truetype(str(_FONT), fs)
                b = font.getbbox(l["text"] if l["text"].startswith("@") else channel)
                if b[3] - b[1] <= ink_h * 1.02 and font.getlength(channel) <= W * 0.9:
                    break
                fs -= 1
            font = ImageFont.truetype(str(_FONT), fs)
            draw = ((x0 + x1) / 2, (y0 + y1) / 2, channel, font, color, fs)
            changed = True
    if not changed:
        return False
    img = Image.fromarray(rgba, "RGBA")
    if draw:
        cx, cy, text, font, color, fs = draw
        ImageDraw.Draw(img).text((cx, cy), text, font=font, fill=(*color, 255), anchor="mm",
                                 stroke_width=max(1, fs // 30), stroke_fill=(*color, 255))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return True


def title_frame_for(d: Path, png: Path, title: str, env: dict) -> Path:
    """Khung dùng cho dự án d: có tiêu đề riêng (FRAME_TITLE bật), chữ phía dưới đã sửa (FRAME_EPISODE /
    FRAME_CHANNEL), hoặc khung gốc nếu tắt / lỗi."""
    if (env.get("FRAME_TITLE") or "1").strip().lower() not in ("0", "off", "false", "no", "tat", "tắt"):
        try:
            out = d / "frame_title.png"
            if frame_with_title(png, title, out):
                png = out
        except Exception as e:  # noqa: BLE001
            print(f"! Không thay được tiêu đề trên khung ({e}) → dùng khung gốc", flush=True)
    episode, channel = env.get("FRAME_EPISODE") or "", env.get("FRAME_CHANNEL") or ""
    if episode.strip() or channel.strip():
        try:
            out = d / "frame_final.png"
            if frame_bottom(png, out, episode, channel):
                png = out
        except Exception as e:  # noqa: BLE001
            print(f"! Không sửa được chữ phía dưới khung ({e}) → giữ nguyên", flush=True)
    return png


def _probe_size(mp4: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(mp4)], capture_output=True, text=True).stdout.strip()
    w, h = (int(v) for v in out.split(",")[:2])
    return w, h


def logo_settings(env: dict) -> dict | None:
    """LOGO_IMAGE (PNG nền trong suốt) → logo đánh dấu bản quyền ở 1 góc video khi ghép khung.
    Trống = logo có sẵn của app (assets/logo.png); 0 / tat / khong = không gắn logo.
    LOGO_POS: tr (trên phải, mặc định) | tl | br | bl; LOGO_SIZE: % bề ngang video (mặc định 10: nhỏ, ít che hình)."""
    p = (env.get("LOGO_IMAGE") or "").strip().strip('"').strip("'")
    if p.lower() in ("0", "tat", "tắt", "khong", "không", "off", "no"):
        return None
    if not p:
        p = str(HERE / "assets" / "logo.png")
    if not Path(p).expanduser().is_file():
        return None
    pos = (env.get("LOGO_POS") or "tr").strip().lower()
    try:
        size = min(max(float(env.get("LOGO_SIZE") or 10), 5), 50) / 100
    except ValueError:
        size = 0.10
    return {"path": str(Path(p).expanduser()), "pos": pos if pos in ("tl", "tr", "bl", "br") else "tr", "size": size}


def _with_logo(filt: str, rect: tuple[int, int, int, int], logo: dict | None) -> str:
    """Thêm logo (đầu vào số 2) vào góc khung hình video `rect` = (x, y, rộng, cao), cách mép 2% bề ngang."""
    if not logo:
        return filt
    X, Y, w, h = rect
    lw = max(round(w * logo["size"] / 2) * 2, 16)
    m = max(round(w * 0.02), 6)
    ox = f"{X + m}" if logo["pos"][1] == "l" else f"{X + w - m}-w"
    oy = f"{Y + m}" if logo["pos"][0] == "t" else f"{Y + h - m}-h"
    assert filt.endswith(",format=yuv420p[out]")
    return (filt[:-len(",format=yuv420p[out]")] + f"[nl];[2:v]scale={lw}:-1,format=rgba[lg];"
            f"[nl][lg]overlay={ox}:{oy}:format=auto,format=yuv420p[out]")


def frame_filter_full(hole: dict, vw: int, vh: int, logo: dict | None = None) -> str:
    """Video giữ cỡ như bản xuất (đầy bề ngang khung; cao quá khung thì đầy chiều cao), đặt giữa chỗ ô video và
    nằm TRÊN khung: phần khung bị video che thì không thấy. Phần ô video còn hở (vd video ngang) lấp bằng video
    làm mờ như cũ."""
    W, H, x, y, w, h = (hole[k] for k in ("W", "H", "x", "y", "w", "h"))
    sw, sh = W, round(vh * W / vw / 2) * 2
    if sh > H:
        sw, sh = round(vw * H / vh / 2) * 2, H
    X = (W - sw) // 2
    Y = min(max(round(y + h / 2 - sh / 2), 0), H - sh)
    return _with_logo(f"[0:v]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                      f"gblur=sigma=28,eq=brightness=-0.12,setsar=1[bg];[bg]pad={W}:{H}:{x}:{y}:black[p];"
                      f"[1:v]scale={W}:{H},format=rgba[f];[p][f]overlay=0:0:format=auto[pf];"
                      f"[b]scale={sw}:{sh},setsar=1[v];[pf][v]overlay={X}:{Y}:format=auto,format=yuv420p[out]",
                      (X, Y, sw, sh), logo)


def frame_filter(hole: dict, vw: int, vh: int, logo: dict | None = None) -> str:
    """Video vào chỗ trống của khung: cùng tỷ lệ (lệch < ~8%) → phủ kín, cắt chút mép; lệch nhiều (video ngang
    trong khung dọc) → video nguyên khung ở giữa, phần dư lấp bằng chính video làm mờ. Rồi phủ ảnh khung lên trên."""
    W, H, x, y, w, h = (hole[k] for k in ("W", "H", "x", "y", "w", "h"))
    if abs(math.log((vw / vh) / (w / h))) < 0.08:   # chỉ cắt tối đa ~8% (cắt nhiều mất phụ đề ở đáy video)
        v = f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1[v]"
    else:
        v = (f"[0:v]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
             f"gblur=sigma=28,eq=brightness=-0.12,setsar=1[bg];"
             f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease,setsar=1[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v]")
    return _with_logo(v + f";[v]pad={W}:{H}:{x}:{y}:black[p];[1:v]scale={W}:{H},format=rgba[f];"
                      f"[p][f]overlay=0:0:format=auto,format=yuv420p[out]", (x, y, w, h), logo)


def _duration(mp4: Path) -> float:
    try:
        return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                     str(mp4)], capture_output=True, text=True).stdout.strip() or 0)
    except ValueError:
        return 0.0


def _run_ffmpeg(cmd: list[str], total: float, on_progress=None, on_start=None) -> tuple[int, str]:
    """Chạy ffmpeg, đọc `-progress pipe:1` để báo phần đã xong (0..1). → (mã thoát, dòng lỗi cuối).
    on_start(pid): biết số tiến trình ffmpeg (ghi vào framing.json: app tắt mà ffmpeg còn chạy → lần sau dừng nó)."""
    if on_start:
        total = total if total > 0 else 1e9
        on_progress = on_progress or (lambda f: None)
    if not on_progress or total <= 0:
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.returncode, r.stderr or ""
    import tempfile
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as errf:
        p = subprocess.Popen(cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:], stdout=subprocess.PIPE,
                             stderr=errf, text=True, encoding="utf-8", errors="replace")
        if on_start:
            on_start(p.pid)
        for line in p.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    on_progress(min(int(line.split("=", 1)[1]) / 1e6 / total, 0.99))
                except (ValueError, ZeroDivisionError):
                    pass
        p.wait()
        errf.seek(0)
        return p.returncode, errf.read()


def apply_frame(src: Path, png: Path, dst: Path, fit: str = "full", logo: dict | None = None, on_progress=None,
                on_start=None) -> None:
    """Ghép khung: GPU NVIDIA nếu có, không được thì CPU. Ghi ra file tạm rồi đổi tên (không để file dở).
    fit="full" (mặc định): video giữ cỡ, đè lên khung; fit="fit": thu nhỏ video cho vừa ô trong suốt.
    logo (logo_settings): logo bản quyền ở 1 góc video."""
    hole = frame_hole(png)
    vw, vh = _probe_size(src)
    tmp = dst.with_name(dst.stem + ".tmp.mp4")
    filt = frame_filter(hole, vw, vh, logo) if fit == "fit" else frame_filter_full(hole, vw, vh, logo)
    base = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-i", str(png),
            *(["-i", logo["path"]] if logo else []),
            "-filter_complex", filt, "-map", "[out]", "-map", "0:a?", "-c:a", "copy"]
    err = ""
    total = _duration(src) if on_progress else 0.0
    for enc in (["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "21"], ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]):
        code, stderr = _run_ffmpeg(base + enc + ["-movflags", "+faststart", str(tmp)], total, on_progress, on_start)
        if code == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(dst)
            return
        err = (stderr or "").strip().splitlines()[-1:] or ["?"]
        err = err[0]
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"ffmpeg ghép khung lỗi: {err}")


_FRAMING: dict[str, threading.Thread] = {}       # dự án đang ghép khung (mỗi dự án 1 lần 1 lúc)
_FRAMING_LOCK = threading.Lock()


def framing_busy(d: Path) -> bool:
    with _FRAMING_LOCK:
        t = _FRAMING.get(str(d.resolve()))
        return bool(t and t.is_alive())


def _framed_copy(src: Path, png: Path, out: Path, d: Path | None = None, title: str = "", env: dict | None = None,
                 video: str = "video.mp4"):
    """Chạy nền: ghép khung ra file trong thư mục dự án (ngoài Google Drive: Drive không thấy file đang ghi dở),
    kiểm tra xem được rồi mới chép vào thư mục đăng (tên file `video`, vd Video_29-12-2026_14-05-33.mp4). Lỗi → để video không khung + ghi chú lỗi.
    framing.json trong thư mục dự án đánh dấu đang ghép: tắt app giữa chừng thì lần mở sau làm lại."""
    from douyin_dub.pipeline.util import video_ok
    work = d if d is not None else src.parent
    local = work / "framed.mp4"
    marker = work / "framing.json"
    (out / "video.tmp.mp4").unlink(missing_ok=True)         # file tạm kiểu cũ (từng ghi thẳng trong thư mục Drive)
    last = [0.0]

    def step(phase: str, pct: float) -> None:               # tiến trình cho web / Telegram (ghi ≤ 1 lần / 2 giây)
        now = time.time()
        if phase == "ghep" and now - last[0] < 2 and pct < 0.99:
            return
        last[0] = now
        info = _read(marker, {}) or {}
        if info:
            info.update(phase=phase, pct=round(pct * 100), updated=now)
            _write_json(marker, info)

    def _remember_pid(pid: int) -> None:
        info = _read(marker, {}) or {}
        if info:
            info["ffmpeg_pid"] = pid
            _write_json(marker, info)

    ok, err = False, ""
    try:
        step("ghep", 0)
        if d is not None:
            png = title_frame_for(d, png, title, env or {})
        apply_frame(src, png, local, (env or {}).get("FRAME_FIT") or "full", logo_settings(env or {}),
                    on_progress=lambda f: step("ghep", f), on_start=_remember_pid)
        if not video_ok(local):
            raise RuntimeError("video ghép khung ra không đọc được")
        step("chep", 1)
        _copy_atomic(local, out / video)
        (out / "dang_ghep_khung.txt").unlink(missing_ok=True)
        (out / "loi_ghep_khung.txt").unlink(missing_ok=True)
        ok = True
        print(f"✓ Đã ghép khung: {out / video}", flush=True)
    except Exception as e:  # noqa: BLE001
        err = str(e)[:300]
        print(f"! Ghép khung lỗi ({out.name}): {e}", flush=True)
        try:
            _copy_atomic(src, out / video)
            (out / "dang_ghep_khung.txt").unlink(missing_ok=True)
            (out / "loi_ghep_khung.txt").write_text(f"Không ghép được khung: {e}\nĐã để video không khung.\n",
                                                    encoding="utf-8")
        except OSError as e2:
            err += f" — không chép được video vào {out}: {e2}"
            print(f"! Không chép được video vào {out}: {e2}", flush=True)
    finally:
        local.unlink(missing_ok=True)
        (work / "framed.tmp.mp4").unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
    if d is not None:
        _framing_done(d, out / video, ok, err, env or {})


def _copy_atomic(src: Path, dst: Path) -> None:
    """Chép vào thư mục Drive dưới tên tạm rồi mới đổi tên: máy tắt giữa lúc chép thì không để lại file video
    dở dang mang tên thật (Drive sẽ tải lên file hỏng). Lần mở app sau dọn file tạm và làm lại."""
    tmp = dst.with_name(dst.name + ".dang_chep")
    shutil.copy2(src, tmp)
    tmp.replace(dst)


def _framing_done(d: Path, video: Path, ok: bool, err: str, env: dict) -> None:
    """Ghi kết quả vào state.json (web hiện ✓ / ⚠) và nhắn Telegram (nếu đã cài)."""
    st = _read(d / "state.json", {}) or {}
    st["framing_result"] = {"ok": ok, "error": err, "video": str(video), "at": time.time()}
    _write_json(d / "state.json", st)
    token, chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not (token and chat):
        return
    from html import escape
    from douyin_dub import notify
    name = escape(st.get("name", d.name)[:80])
    text = (f"✅ Đã ghép khung và lưu xong: <b>{name}</b>\n📁 <code>{escape(video.name)}</code>" if ok else
            f"⚠ Ghép khung lỗi: <b>{name}</b>\n{escape(err[:300])}\nĐã để video không khung trong thư mục đăng.")
    try:
        notify.send_message(token, chat, text, env.get("TELEGRAM_PROXY") or None)
    except Exception as e:  # noqa: BLE001
        print(f"! Không nhắn được Telegram: {e}", flush=True)


def _start_framing(d: Path, src: Path, frame: Path, out: Path, title: str, env: dict, video: str = "video.mp4") -> bool:
    """Bắt đầu ghép khung chạy nền. Dự án đang ghép dở → không chạy chồng (2 lần cùng ghi 1 file → hỏng), trả False."""
    key = str(d.resolve())
    with _FRAMING_LOCK:
        t = _FRAMING.get(key)
        if t and t.is_alive():
            return False
        _write_json(d / "framing.json", {"out": str(out), "frame": str(frame), "title": title, "video": video,
                                         "at": time.time(), "phase": "cho", "pct": 0, "app_pid": os.getpid()})
        st = _read(d / "state.json", {}) or {}
        if st.pop("framing_result", None) is not None:
            _write_json(d / "state.json", st)
        t = threading.Thread(target=_framed_copy, args=(src, frame, out, d, title, env, video), daemon=True)
        _FRAMING[key] = t
        t.start()
    return True


def _proc_name(pid) -> str:
    """Tên chương trình đang chạy với số `pid` ("" = không còn chạy)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return ""
    if pid <= 0:
        return ""
    if os.name == "nt":
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        except Exception:  # noqa: BLE001
            return ""
        first = out.strip().splitlines()[:1]
        return first[0].split(",")[0].strip('"').lower() if first and first[0].startswith('"') else ""
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip().lower()
    except OSError:
        try:
            os.kill(pid, 0)
            return "?"
        except OSError:
            return ""


def _kill(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.kill(pid, 9)
    except Exception:  # noqa: BLE001
        pass


def _unlink_retry(p: Path, tries: int = 5) -> bool:
    """Xoá file; bị khoá (Windows: chương trình khác đang mở) → chờ chút thử lại. → False nếu vẫn không xoá được."""
    for i in range(tries):
        try:
            p.unlink(missing_ok=True)
            return True
        except PermissionError:
            time.sleep(1 + i)
    return False


def resume_framing(jobs: Path, env: dict, retry: int = 0) -> int:
    """Mở app: dự án còn framing.json = lần ghép khung trước bị ngắt (tắt app / máy tắt) → dọn file tạm, ghép lại.
    Mỗi dự án xử lý riêng: 1 dự án lỗi không chặn các dự án khác."""
    n = 0
    later = False
    for f in sorted(jobs.glob("*/framing.json")):
        try:
            r = _resume_one(f, env)
        except Exception as e:  # noqa: BLE001
            print(f"! Không ghép lại được khung còn dở ({f.parent.name}): {e}", flush=True)
            r = None
        if r is True:
            n += 1
        elif r == "later":
            later = True
    if later and retry < 3:                       # file còn bị khoá → 1 phút sau thử lại (tối đa 3 lần)
        t = threading.Timer(60, resume_framing, args=(jobs, env, retry + 1))
        t.daemon = True
        t.start()
    return n


def _resume_one(f: Path, env: dict):
    """→ True: đã bắt đầu ghép lại; "later": file đang bị khoá, thử lại sau; None: không cần / bỏ qua."""
    d = f.parent
    info = _read(f, {}) or {}
    out, frame = Path(info.get("out") or ""), Path(info.get("frame") or "")
    if not info.get("out") or not (d / "output.mp4").exists():
        f.unlink(missing_ok=True)
        return None
    if framing_busy(d):                       # chính app này đang ghép dự án đó
        return None
    app = info.get("app_pid")
    if app and int(app) != os.getpid() and "python" in _proc_name(app):
        print(f"⏸ Một cửa sổ app khác đang ghép khung {d.name} → để nó làm (đừng mở 2 cửa sổ app cùng lúc)", flush=True)
        return None
    ff = info.get("ffmpeg_pid")
    if ff and "ffmpeg" in _proc_name(ff):     # app tắt nhưng ffmpeg lần trước còn chạy, giữ khoá file → dừng nó
        print(f"  dừng ffmpeg còn sót của lần ghép trước ({d.name}, tiến trình {ff})", flush=True)
        _kill(int(ff))
        time.sleep(1)
    if not out.is_dir():                      # Drive chưa mở / chưa đăng nhập → giữ dấu, lần mở app sau làm tiếp
        info.update(phase="cho_drive", updated=time.time())
        _write_json(f, info)
        print(f"⏸ Chưa thấy thư mục đăng {out} (Google Drive chưa mở?) → để lần sau ghép tiếp: {d.name}", flush=True)
        return None
    if not frame.is_file():
        frame = frame_path(env)
    video = info.get("video") or "video.mp4"
    for p in (d / "framed.mp4", d / "framed.tmp.mp4", out / "video.tmp.mp4", out / (video + ".dang_chep")):
        if not _unlink_retry(p):
            print(f"⏸ {p.name} đang bị chương trình khác mở → 1 phút sau thử ghép lại: {d.name}", flush=True)
            return "later"
    if frame is None:                         # ảnh khung không còn → để video không khung
        _copy_atomic(d / "output.mp4", out / video)
        (out / "dang_ghep_khung.txt").unlink(missing_ok=True)
        f.unlink(missing_ok=True)
        return None
    print(f"↻ Ghép khung bị ngắt lần trước → ghép lại: {d.name}", flush=True)
    st = _read(d / "state.json", {}) or {}
    st["framing_resumed"] = time.time()
    _write_json(d / "state.json", st)
    return True if _start_framing(d, d / "output.mp4", frame, out, info.get("title") or "", env, video) else None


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
    if framing_busy(d):                                 # lần trước còn đang ghép khung → không chạy chồng
        return ("Video này đang được ghép khung (lần xuất trước chưa xong). Chờ 1-3 phút, xong video sẽ có "
                "trong thư mục đăng — không cần bấm lại.")
    pkg = _read(d / "package.json", {}) or {}
    title = pkg.get("title") or st.get("name", d.name)
    desc = (pkg.get("description") or "").strip()
    tags = " ".join(pkg.get("hashtags", []))

    prof = re.sub(r'[<>:"/\\|?*]+', "_", (st.get("options") or {}).get("profile") or "").strip(" .")
    base, note = target_dir(env)
    # tên dễ nhận ra: Video_<ngày-tháng-năm>_<giờ-phút-giây> lúc duyệt lần đầu; lưu lại (ghép lại khung) dùng lại tên cũ
    name = st.get("publish_name") or f"Video_{time.strftime('%d-%m-%Y_%H-%M-%S')}"
    if not st.get("publish_name"):
        st2 = _read(d / "state.json", {}) or {}
        st2["publish_name"] = name
        _write_json(d / "state.json", st2)
    video = f"{name}.mp4"
    out = (base / prof if prof else base) / name     # mỗi hồ sơ (kênh đăng) 1 thư mục
    frame = frame_path(env)
    if (env.get("FRAME_IMAGE") or "").strip() and not frame:
        note = (note + " " if note else "") + "Không thấy ảnh khung (FRAME_IMAGE) → để video không khung."
    put = (lambda o: (o / "dang_ghep_khung.txt").write_text(f"Đang ghép khung, xong sẽ có {video}\n", encoding="utf-8")) \
        if frame else (lambda o: _copy_atomic(d / "output.mp4", o / video))
    try:
        out.mkdir(parents=True, exist_ok=True)
        put(out)
    except OSError as e:                       # ổ Drive đầy / mất kết nối giữa chừng → vẫn có bản trên máy
        if base == QUEUE:
            raise
        note = f"Không chép được vào {base} ({e}) → tạm để trong {QUEUE}."
        out = (QUEUE / prof if prof else QUEUE) / name
        out.mkdir(parents=True, exist_ok=True)
        put(out)
    st3 = _read(d / "state.json", {}) or {}            # nhớ chỗ đã lưu → danh sách dự án / Telegram hiện + mở được
    st3.update(publish_dir=str(out), publish_video=str(out / video), published_at=time.time())
    _write_json(d / "state.json", st3)
    if frame:                                  # ghép khung mất 1-3 phút → chạy nền, không bắt nút Duyệt chờ
        _start_framing(d, d / "output.mp4", frame, out, title, env, video)
    if (d / "vi.srt").exists():
        shutil.copy2(d / "vi.srt", out / "phu_de.srt")
    post_title = pkg.get("seo_title") or title          # tiêu đề đăng chuẩn SEO (chữ trên khung vẫn là title)
    kw = ", ".join(pkg.get("keywords") or [])
    (out / "noi_dung.txt").write_text(f"{post_title}\n\n{desc}\n\n{tags}\n" + (f"\nTừ khoá: {kw}\n" if kw else ""),
                                      encoding="utf-8")

    links = []
    for name in [t.strip() for t in env.get("PUBLISH_TARGETS", "").split(",") if t.strip()]:
        fn = PLATFORMS.get(name)
        if fn:
            links.append(f"{name}: {fn(d, pkg)}")
    msg = "\n".join(links) if links else f"Đã để sẵn trong {out} (video, tiêu đề, mô tả, phụ đề)."
    if frame:
        msg += f"\nĐang ghép khung vào video (1-3 phút), xong {video} sẽ có trong thư mục đó."
    return msg + (f"\n⚠ {note}" if note else "")
