"""
douyin_dub.py — Video tiếng Trung → thuyết minh tiếng Việt (+ phụ đề)

Luồng:
  [1] lấy video (file mp4 hoặc URL qua yt-dlp)
  [2] tách giọng / nhạc nền (Demucs)
  [3] nhận dạng tiếng Trung + timestamp + người nói (FunASR Paraformer)
  [3e] chọn nguồn lời: giọng nói, hoặc chữ Trung in trên video (video không người nói → tự đọc chữ, 4 khung/giây)
  [3b] AI đọc cả bài → sheet.json (tóm tắt, ai là ai, xưng hô từng cặp) + terms.json (tên riêng) — sửa tay được
  [4] dịch 2 lượt bằng LLM: dịch cả bài theo bộ quy ước → soát lại cả bài (chỉ sửa câu sai) → rút gọn câu quá dài
  [5] xuất phụ đề vi.srt
  [6] TTS tiếng Việt (edge-tts), co giãn cho khớp thời lượng
  [7] trộn: nhạc nền + giọng Việt (+ giọng gốc nhỏ kiểu thuyết minh)
  [8] ghép vào video (tuỳ chọn burn phụ đề)

Mỗi bước ghi file vào thư mục job; chạy lại sẽ bỏ qua bước đã có output (dùng --force để chạy lại).

Ví dụ:
  python douyin_dub.py video.mp4 --out jobs/test01
  python douyin_dub.py "https://www.douyin.com/video/xxx" --cookies-from-browser chrome --burn-subs
"""
from douyin_dub import paths  # model, cache, file tạm, ffmpeg nằm trong thư mục app
from douyin_dub.ai import prompts
from douyin_dub.voice import library as voices_lib
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import atexit
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from pathlib import Path

import numpy as np
import soundfile as sf

try:                                   # đọc key / cấu hình từ file .env (nếu có)
    from dotenv import load_dotenv
    load_dotenv(paths.ROOT / ".env")
except ImportError:
    pass


def _device() -> str:
    if os.getenv("DEVICE"):
        return os.environ["DEVICE"]
    try:
        import torch
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


DEVICE = _device()
SR = 44100
VI_CHARS_PER_SEC = 14          # tốc độ đọc tiếng Việt ước lượng
MAX_SPEEDUP = float(os.getenv("MAX_SPEEDUP") or "1.25")   # tăng tốc TTS tối đa (1.35 nghe đã gấp); dài hơn → AI viết lại câu ngắn hơn
VOICES = ["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"]   # luân phiên theo người nói


# ---------------------------------------------------------------- helpers
def sh(cmd: list[str]):
    print("  $", " ".join(map(str, cmd))[:160])
    subprocess.run(list(map(str, cmd)), check=True)


_P = {"t": 0.0, "v": -1.0}


def progress(frac: float):
    """Báo tiến độ TRONG bước hiện tại (0..1) cho app → thanh %. Dòng "@@P" không hiện trong nhật ký."""
    if threading.current_thread() is not threading.main_thread():
        return                                     # bước chạy nền (song song) không báo % kẻo lẫn với bước đang hiện
    frac = max(0.0, min(1.0, float(frac)))
    now = time.time()
    if frac < 1 and now - _P["t"] < 0.7 and frac - _P["v"] < 0.05:
        return
    _P["t"], _P["v"] = now, frac
    print(f"@@P {frac:.3f}", flush=True)


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def done(wd: Path, *files: str, force=False) -> bool:
    ok = all((wd / f).exists() for f in files)
    if ok and not force:
        print(f"  (skip — đã có {', '.join(files)})")
    return ok and not force


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write_json(p, data):
    """Ghi qua file tạm rồi thay 1 lần → bên đọc (bước chạy song song, giao diện web) không bao giờ thấy file ghi dở."""
    p = Path(p)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for i in range(20):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:                  # Windows: file đang được mở đọc ở nơi khác → chờ chút rồi thử lại
            time.sleep(0.05 * (i + 1))
    p.write_text(tmp.read_text(encoding="utf-8"), encoding="utf-8")
    tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- [1] ingest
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


# ---------------------------------------------------------------- [2] separate
DEMUCS_MODEL = os.getenv("DEMUCS_MODEL") or "auto"   # auto | htdemucs (nhanh) | htdemucs_ft (sạch hơn, chậm ~4x)


def demucs_model(dub: bool) -> str:
    """auto: lồng tiếng (tắt hẳn tiếng gốc) trên GPU → htdemucs_ft, để ít tiếng Trung lọt vào nhạc nền;
    thuyết minh (vẫn nghe tiếng gốc nhỏ) hoặc chạy CPU → htdemucs cho nhanh."""
    if DEMUCS_MODEL != "auto":
        return DEMUCS_MODEL
    return "htdemucs_ft" if dub and DEVICE.startswith("cuda") else "htdemucs"


def step_separate(wd: Path, force=False, dub: bool = False):
    print("[2] Tách giọng / nhạc nền (Demucs)")
    if done(wd, "audio/vocals.wav", "audio/no_vocals.wav", force=force):
        return
    (wd / "audio").mkdir(exist_ok=True)
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4",
        "-vn", "-ac", "2", "-ar", SR, wd / "audio/full.wav"])
    jobs = [] if DEVICE.startswith("cuda") else ["-j", str(max(1, (os.cpu_count() or 2) // 2))]
    models = [demucs_model(dub)]
    if models[0] != "htdemucs":
        models.append("htdemucs")                 # model tốt hơn chưa tải được / lỗi → dùng model thường
    for i, name in enumerate(models):
        print(f"  model: {name}", flush=True)
        try:
            sh([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", name, "-d", DEVICE.split(":")[0],
                *jobs, "-o", wd / "audio/sep", wd / "audio/full.wav"])
            break
        except subprocess.CalledProcessError:
            if i + 1 == len(models):
                raise
            print(f"  ! Demucs {name} lỗi → thử {models[i + 1]}", flush=True)
    sep = wd / f"audio/sep/{name}/full"
    shutil.move(sep / "vocals.wav", wd / "audio/vocals.wav")
    shutil.move(sep / "no_vocals.wav", wd / "audio/no_vocals.wav")
    shutil.rmtree(wd / "audio/sep", ignore_errors=True)


# ---------------------------------------------------------------- [2b] hardsub
HAN = re.compile(r"[一-鿿]")


def step_hardsub(wd: Path, force=False):
    """Dò phụ đề Trung in cứng bằng OCR → hardsub.json {x,y,w,h,W,H} hoặc {} nếu không có."""
    print("[2b] Dò phụ đề Trung in cứng (OCR)")
    if done(wd, "hardsub.json", "screen_overlay_text.json", force=force):
        return
    if (wd / "hardsub.json").exists() and not force:
        # Dự án cũ (trước khi có chữ riêng trên hình): không OCR lại cả video, giữ kết quả cũ.
        write_json(wd / "screen_overlay_text.json", [])
        print("  (skip — đã có hardsub.json)")
        return
    try:
        import cv2
        from rapidocr_onnxruntime import RapidOCR
    except Exception as e:  # noqa: BLE001  — thiếu gói hoặc lỗi DLL onnxruntime trên Windows
        print(f"  ! Bỏ qua dò phụ đề in cứng: không nạp được OCR ({type(e).__name__}: {e})")
        write_json(wd / "hardsub.json", {})
        write_json(wd / "screen_overlay_text.json", [])
        return
    try:
        region = _detect_hardsub(wd, cv2, RapidOCR)
    except Exception as e:  # noqa: BLE001  — bước phụ: lỗi thì bỏ qua, không làm hỏng cả video
        print(f"  ! Không dò được phụ đề in cứng ({type(e).__name__}: {e}). Bỏ qua bước này, "
              "phụ đề Việt vẫn được in nhưng không che phụ đề Trung.")
        region = {}
    write_json(wd / "hardsub.json", region)


def fast_ocr(ocr, side: int = 960):
    """Mặc định RapidOCR phóng ảnh cho cạnh NGẮN ≥ 736px → dải phụ đề rộng (1080x200) bị phóng thành ~4000x736,
    dò chữ rất chậm. Đổi thành cạnh DÀI ≤ `side`: nhanh hơn nhiều lần, phụ đề vẫn đọc đúng.
    RapidOCR 1.4 tạo lại bước phóng ảnh MỖI lần đọc từ limit_type / limit_side_len của bộ dò → phải đặt ở đó
    (đặt ở preprocess_op như trước sẽ bị ghi đè)."""
    try:
        det = getattr(ocr, "text_det", None) or ocr.text_detector     # 1.4: text_det; bản cũ: text_detector
        if hasattr(det, "limit_type"):
            det.limit_type, det.limit_side_len = "max", side
        ops = getattr(det, "preprocess_op", None)
        for o in (ops if isinstance(ops, (list, tuple)) else [ops]):
            if hasattr(o, "limit_type") and hasattr(o, "limit_side_len"):
                o.limit_type, o.limit_side_len = "max", side
        ocr.use_cls = ocr.use_angle_cls = False    # phụ đề luôn nằm ngang, bỏ bước xoay chữ
    except Exception:  # noqa: BLE001
        pass
    return ocr


def _kmeans(px, k: int):
    """Gom màu: trả (tâm các cụm BGR, số điểm mỗi cụm), cụm đông nhất trước."""
    import cv2
    px = px.reshape(-1, 3).astype(np.float32)
    if len(px) > 3000:
        px = px[np.random.default_rng(0).choice(len(px), 3000, replace=False)]
    k = max(1, min(k, len(px)))
    _, lab, cen = cv2.kmeans(px, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 2,
                             cv2.KMEANS_PP_CENTERS)
    cnt = np.bincount(lab.ravel(), minlength=k)
    order = np.argsort(-cnt)
    return cen[order], cnt[order]


def text_colors(img, x1, y1, x2, y2):
    """Màu chữ + màu viền của 1 dòng chữ trên hình (ảnh BGR) → ("RRGGBB" chữ, "RRGGBB" viền hoặc None).
    Nền = vành quanh hộp chữ (có thể 2 màu); điểm khác nền = nét chữ → gom 2 màu chính; màu nào nằm sát nền nhiều
    hơn là viền, màu còn lại là chữ."""
    import cv2
    Hh, Ww = img.shape[:2]
    x1, y1, x2, y2 = int(max(x1, 0)), int(max(y1, 0)), int(min(x2, Ww)), int(min(y2, Hh))
    h = y2 - y1
    if h < 10 or x2 - x1 < 10:
        return None
    p, q = max(int(h * 0.35), 4), max(int(h * 0.12), 2)   # viền chữ có thể lấn ra ngoài hộp OCR → vành nền lùi ra
    X1, Y1, X2, Y2 = max(x1 - p, 0), max(y1 - p, 0), min(x2 + p, Ww), min(y2 + p, Hh)
    big = img[Y1:Y2, X1:X2].astype(np.float32)
    ring = np.ones(big.shape[:2], bool)
    ring[max(y1 - Y1 - q, 0):y2 - Y1 + q, max(x1 - X1 - q, 0):x2 - X1 + q] = False
    if ring.sum() < 40:
        return None
    cen, cnt = _kmeans(big[ring], 2)
    bgs = [c for c, n in zip(cen, cnt) if n >= 0.15 * cnt.sum()]
    box = big[y1 - Y1:y2 - Y1, x1 - X1:x2 - X1]
    dist = np.min([np.abs(box - c).sum(axis=2) for c in bgs], axis=0)
    mask = dist > 100
    if not 0.05 <= mask.mean() <= 0.92:
        return None
    cen, cnt = _kmeans(box[mask], 3)
    keep = [i for i, n in enumerate(cnt) if n >= 0.12 * cnt.sum()][:2]
    main, mcnt = [cen[i] for i in keep], [cnt[i] for i in keep]
    hexc = lambda c: "%02X%02X%02X" % (int(c[2]), int(c[1]), int(c[0]))   # noqa: E731  BGR → RRGGBB
    if len(main) < 2 or np.abs(main[0] - main[1]).sum() < 200:
        return hexc(main[0]), None
    d = lambda a, b: float(np.abs(a - b).sum())   # noqa: E731
    # màu thứ 2 ít điểm và nằm "giữa" màu chữ với nền → chỉ là răng cưa ở mép chữ, chữ không có viền
    bg = min(bgs, key=lambda c: d(c, main[1]))
    if mcnt[1] < 0.6 * mcnt[0] and d(main[0], main[1]) + d(main[1], bg) < 1.08 * d(main[0], bg):
        return hexc(main[0]), None
    # màu nằm sâu bên trong nét (xa nền hơn) là màu chữ, màu bao ngoài là viền
    depth = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 3)[mask]
    pix = box[mask]
    lab = np.argmin([np.abs(pix - c).sum(axis=1) for c in main], axis=0)
    deep = [depth[lab == i].mean() if (lab == i).any() else 0 for i in range(2)]
    fill, out = (main[0], main[1]) if deep[0] > deep[1] else (main[1], main[0])
    return hexc(fill), hexc(out)


def _vote_colors(cols: list) -> dict:
    """Nhiều lần đo màu của cùng 1 dòng chữ → màu hay gặp nhất (bỏ lần đo lệch do nền lẫn vào)."""
    from collections import Counter
    cols = [c for c in cols if c]
    if len(cols) < 2:
        return {}
    q = lambda h: tuple(int(h[i:i + 2], 16) // 48 for i in (0, 2, 4))   # noqa: E731  gom màu gần nhau
    best, n = Counter(q(c[0]) for c in cols).most_common(1)[0]
    if n < max(2, 0.4 * len(cols)):
        return {}
    same = [c for c in cols if q(c[0]) == best]
    fill = same[len(same) // 2][0]
    outs = [c[1] for c in same if c[1]]
    out = Counter(q(o) for o in outs).most_common(1)[0] if outs else None
    res = {"fill": fill}
    if out and out[1] >= max(2, 0.4 * len(same)):
        res["outline"] = next(o for o in outs if q(o) == out[0])
    return res


def _track(pts: list, W: int, H: int) -> list | None:
    """Vị trí 1 dòng chữ qua các khung [(giây, x1, y1, x2, y2)] → None nếu đứng yên; chữ chạy → các mốc
    [giây, x1, y1, x2, y2] (tỉ lệ khung) đã làm mượt, bỏ bớt mốc nằm trên đường thẳng giữa 2 mốc kề."""
    a = np.array(pts, dtype=float)
    cx, cy = (a[:, 1] + a[:, 3]) / 2, (a[:, 2] + a[:, 4]) / 2
    if max(np.abs(cx - np.median(cx)).max() / W, np.abs(cy - np.median(cy)).max() / H) < 0.025:
        return None
    if len(a) >= 3:                                   # trung vị 3 điểm: bỏ lần OCR lệch hộp
        sm = a.copy()
        for i in range(1, len(a) - 1):
            sm[i, 1:] = np.median(a[i - 1:i + 2, 1:], axis=0)
        a = sm
    keep = [0]
    for i in range(1, len(a) - 1):
        t0, t1 = a[keep[-1], 0], a[i + 1, 0]
        f = (a[i, 0] - t0) / max(t1 - t0, 1e-6)
        guess = a[keep[-1], 1:] + (a[i + 1, 1:] - a[keep[-1], 1:]) * f
        if np.abs(guess - a[i, 1:]).max() > min(W, H) * 0.008:
            keep.append(i)
    keep.append(len(a) - 1)
    keep = keep[::max(1, len(keep) // 60 + 1)] if len(keep) > 60 else keep
    return [[round(a[i, 0], 2), round(a[i, 1] / W, 4), round(a[i, 2] / H, 4), round(a[i, 3] / W, 4),
             round(a[i, 4] / H, 4)] for i in keep]


def _insert_signs(g: dict) -> dict:
    """Dấu hiệu chữ CHÈN bằng phần mềm (khác chữ có sẵn trong cảnh: biển hiệu, tạp dề, nhãn chai):
    - still: đứng yên tuyệt đối (hoặc chạy đều theo đường thẳng) — chữ trong cảnh rung theo tay cầm máy / người;
    - outline: có viền màu khác hẳn màu chữ;
    - straight: nằm thẳng (chữ trên đồ vật hay nghiêng, méo theo góc máy)."""
    a = np.array(g["pts"], dtype=float)
    hgt = float(np.median(a[:, 4] - a[:, 2])) or 1.0
    cx, cy = (a[:, 1] + a[:, 3]) / 2, (a[:, 2] + a[:, 4]) / 2
    still = None
    if len(a) >= 4:      # rung = giật lắc khung này sang khung kế (sai phân bậc 2); chạy mượt có chủ ý ≈ 0
        # chữ chạy: lấy mẫu 4 khung/giây trên video 25-30 khung → bước nhích lệch nhau chút → cho phép theo tốc độ
        still = all(float(np.median(np.abs(v[1:-1] - (v[:-2] + v[2:]) / 2)))
                    < hgt * 0.08 + 0.2 * float(np.median(np.abs(np.diff(v)))) for v in (cx, cy))
    elif len(a) >= 2:
        still = bool(max(np.ptp(cx), np.ptp(cy)) < hgt * 0.08)
    ang = float(np.median(np.abs(g.get("ang") or [0.0])))
    return {"still": still, "outline_seen": bool(_vote_colors(g["cols"]).get("outline")), "straight": ang < 2.0}


def _overlay_events(found: list[tuple], H: int, W: int = 0, fps: float = 1.0) -> list[dict]:
    """Stable centered/top on-screen text events.
    Mỗi dòng kèm vị trí (tỉ lệ khung hình: x1, y1, x2, y2) để chế độ meme in chữ Việt đúng chỗ chữ Trung;
    meme: chữ chạy trên hình → theo dấu từng khung (track), màu chữ / màu viền gốc (fill / outline)."""
    groups = []
    step = 1.0 / fps
    for row in sorted(found, key=lambda r: r[:6]):
        t, text, x1, y1, x2, y2 = row[:6]
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        if (cy >= H * 0.70 and not MEME) or _han_count(text) < (1 if MEME else 2):   # meme: cả chữ 1 ký tự ("我")
            continue
        # meme: chữ có thể chạy → nhận là cùng dòng nếu cùng chữ và chỉ dịch đi một quãng hợp lý mỗi khung
        near = (lambda g: abs(cy - g["cy"]) < H * 0.18 and abs(cx - g["cx"]) < W * 0.25) if MEME else \
            (lambda g: abs(cy - g["cy"]) < H * 0.05)
        group = next((g for g in reversed(groups)
                      if 0 < t - g["last"] <= max(1.6, 2.5 * step) and near(g)
                      and _same_line(text, g["votes"][-1])), None)
        if group:
            group["votes"].append(text)
            group["last"] = t
            group["box"].append((x1, y1, x2, y2))
            group["pts"].append((t, x1, y1, x2, y2))
            group["cols"].append(row[6] if len(row) > 6 else None)
            group["ang"].append(row[7] if len(row) > 7 else 0.0)
            if MEME:
                group["cx"], group["cy"] = cx, cy
        else:
            groups.append({"first": t, "last": t, "cx": cx, "cy": cy, "votes": [text], "box": [(x1, y1, x2, y2)],
                           "pts": [(t, x1, y1, x2, y2)], "cols": [row[6] if len(row) > 6 else None],
                           "ang": [row[7] if len(row) > 7 else 0.0]})
    from collections import Counter
    lines = []
    half = max(0.5 * step, 0.15)
    for g in groups:
        if len(g["votes"]) < 2 and _han_count(Counter(g["votes"]).most_common(1)[0][0]) < 3:
            continue
        if _han_count(Counter(g["votes"]).most_common(1)[0][0]) == 1 and len(g["votes"]) < 3:
            continue                              # chữ 1 ký tự: phải thấy ở ≥ 3 khung liền nhau (không phải đọc nhầm)
        text = Counter(g["votes"]).most_common(1)[0][0]
        start, end = max(g["first"] - half, 0), g["last"] + half
        if end - start < 0.8:
            end = start + 0.8
        line = {"start": round(start, 2), "end": round(end, 2), "zh": text}
        line.update(_insert_signs(g))
        if W and H:
            b = np.median(np.array(g["box"], dtype=float), axis=0)
            line["box"] = [round(b[0] / W, 4), round(b[1] / H, 4), round(b[2] / W, 4), round(b[3] / H, 4)]
            if MEME:
                tr = _track(g["pts"], W, H)
                if tr:
                    line["track"] = tr
                line.update(_vote_colors(g["cols"]))
        lines.append(line)
    return lines


def _detect_hardsub(wd: Path, cv2, RapidOCR) -> dict:
    """OCR one frame per second; keep bottom subtitles for masking and save centered text separately."""
    wide = TEXT_FROM == "screen"
    fps = MEME_FPS if MEME else 1.0           # meme: đọc dày hơn để theo kịp chữ chạy trên hình
    fdir = wd / "frames"
    shutil.rmtree(fdir, ignore_errors=True)       # ảnh cũ của lần chạy trước (video khác độ dài) không lẫn vào
    fdir.mkdir()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4", "-vf", f"fps={fps}",
        fdir / "%05d.jpg"])
    try:
        return _ocr_frames(wd, sorted(fdir.glob("*.jpg")), cv2, RapidOCR, wide, fps)
    finally:
        shutil.rmtree(fdir, ignore_errors=True)   # 1 ảnh/giây: video dài tốn hàng trăm MB, đọc xong là bỏ


def _drop_scene_repeats(events: list[dict], strict: bool) -> list[dict]:
    """Chữ trên hình biến mất rồi hiện lại nhiều lần (cảnh quay qua lại thấy lại biển hiệu, tủ "可口可乐", nhãn chai)
    là chữ của cảnh, không phải chữ chèn vào video → bỏ cả. Meme thật: ≥ 3 lần mới bỏ (meme có thể cố ý lặp 1 câu
    2 lần); phim / video thường: ≥ 2 lần."""
    from collections import defaultdict
    groups = defaultdict(list)
    for e in events:
        groups["".join(HAN.findall(e["zh"]))].append(e)
    need = 2 if strict else 3
    drop = set()
    for key, es in groups.items():
        es.sort(key=lambda e: e["start"])
        apart = 1 + sum(1 for a, b in zip(es, es[1:]) if b["start"] - a["end"] >= 1.0)
        if key and apart >= need:
            drop.add(key)
    if drop:
        print(f"  Bỏ {len(drop)} chữ có sẵn trong cảnh (hiện đi hiện lại nhiều lần: biển hiệu, nhãn…): "
              + ", ".join(list(drop)[:5]))
    for e in events:
        e["once"] = len(groups["".join(HAN.findall(e["zh"]))]) == 1
    return [e for e in events if "".join(HAN.findall(e["zh"])) not in drop]


def _ocr_frames(wd: Path, frames: list, cv2, RapidOCR, wide: bool, fps: float = 1.0) -> dict:
    if not frames:
        print("  Không trích được khung hình để đọc chữ")
        write_json(wd / "screen_overlay_text.json", [])
        return {}
    ocr = fast_ocr(RapidOCR())
    found, overlay_found, H, W = [], [], 0, 0
    for k, f in enumerate(frames):
        progress(k / len(frames))
        img = cv2.imdecode(np.fromfile(str(f), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        H, W = img.shape[:2]
        result, _ = ocr(img)
        for box, text, score in (result or []):
            if not HAN.search(text) or float(score) <= 0.7:
                continue
            ys, xs = [pt[1] for pt in box], [pt[0] for pt in box]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            ang = float(np.degrees(np.arctan2(box[1][1] - box[0][1], box[1][0] - box[0][0])))   # độ nghiêng cạnh trên
            row = ((k + 0.5) / fps, text.strip(), x1, y1, x2, y2,
                   text_colors(img, x1, y1, x2, y2) if SUB_MATCH_STYLE else None, ang)   # màu chữ / viền gốc
            if MEME or (abs(cx - W / 2) < W * 0.35 and cy < H * 0.70):   # meme: chữ ở đâu trên hình cũng lấy
                overlay_found.append(row)
            vertical = _han_count(text) >= 2 and (x2 - x1) < (y2 - y1) * 0.9     # chữ dọc: biển hiệu, bao bì
            if abs(cx - W / 2) < W * (0.35 if wide else 0.2) and (wide or y1 >= H // 2) and not vertical:
                found.append(row)
    def save_overlays(band: tuple[float, float] | None = None, line_h: float = 0, skit: bool = False):
        # Chữ nằm trong dải phụ đề Trung là phụ đề của lời nói, không phải chữ riêng trên hình
        # → bỏ ra, nếu không cùng 1 câu sẽ bị dịch và hiện 2 lần.
        rows = [r for r in overlay_found
                if not band or not band[0] <= (r[3] + r[5]) / 2 <= band[1]]
        if skit and MEME:
            # Chọn meme nhưng video là phim / tiểu phẩm có phụ đề lời thoại: chữ khắp nơi trên hình là biển hiệu,
            # nhãn chai, tủ lạnh "可口可乐"… của cảnh quay → chỉ lấy chữ chèn kiểu tiêu đề (giữa, nửa trên) như video thường
            rows = [r for r in rows if abs((r[2] + r[4]) / 2 - W / 2) < W * 0.35 and (r[3] + r[5]) / 2 < H * 0.70]
        if line_h:
            # Chữ nhỏ hơn hẳn phụ đề = chữ có sẵn trong cảnh (bảng biểu treo tường, biển hiệu, màn hình máy tính),
            # không phải chữ người làm video chèn vào → không dịch (cảnh quay lại là thêm 1 dòng thừa).
            # Meme: giữ nhãn ngắn trên đồ vật ("保险" trên tờ giấy) vì meme cố ý cho xem.
            small = [r for r in rows if r[5] - r[3] < line_h * OVERLAY_MIN_H
                     and not (MEME and not skit and _han_count(r[1]) <= 4)]
            if small:
                print(f"  Bỏ {len({r[1] for r in small})} chữ nhỏ có sẵn trong cảnh (bảng, biển hiệu…): "
                      + ", ".join(list(dict.fromkeys(r[1] for r in small))[:4]))
                rows = [r for r in rows if r not in small]
        events = _overlay_events(rows, H, W, fps) if H else []
        write_json(wd / "screen_overlay_text.json", _drop_scene_repeats(events, strict=skit or not MEME))

    if not found:
        save_overlays()
        print(f"  Không thấy phụ đề Trung lặp lại ({len(frames)} khung đã đọc)")
        return {}
    cy = np.array([(f[3] + f[5]) / 2 for f in found])
    hh = np.array([f[5] - f[3] for f in found])
    bins = np.round(cy / (H * 0.02))
    mode = np.bincount(bins.astype(int)).argmax()
    near = np.abs(bins - mode) <= 1
    keep = [f for f, ok in zip(found, np.abs(cy - np.median(cy[near])) < np.median(hh[near]) * 0.6) if ok]
    frames_with_text = len({f[0] for f in keep})
    half = 0.5 / fps
    if frames_with_text < len(frames) * 0.2:
        save_overlays()
        print(f"  Không thấy phụ đề Trung lặp lại ({frames_with_text}/{len(frames)} khung)")
        return {}
    texts = []
    for t, text, x1, _, x2, *_ in sorted(keep, key=lambda r: r[:6]):
        if texts and texts[-1]["zh"] == text and t - texts[-1]["end"] <= 1.5:
            texts[-1]["end"] = t + half
            texts[-1]["xs"].append((x1, x2))
        else:
            texts.append({"start": max(t - half, 0), "end": t + half, "zh": text, "xs": [(x1, x2)]})
    for tx in texts:              # bề ngang riêng từng câu (px ảnh OCR) → vùng mờ vừa khít câu, không theo câu dài nhất
        xs = np.array(tx.pop("xs"), dtype=float)
        tx["x1"], tx["x2"] = int(np.median(xs[:, 0])), int(np.median(xs[:, 1]))
    write_json(wd / "hardsub_text.json", texts)
    b = np.array([f[2:6] for f in keep])
    pad = int(H * 0.015)
    y1 = int(max(np.percentile(b[:, 1], 3) - pad, 0))
    y2 = int(min(np.percentile(b[:, 3], 97) + pad, H))
    save_overlays((y1, y2), float(np.median([f[5] - f[3] for f in keep])), skit=len(texts) >= 6)
    # chỉ che đúng bề ngang chữ Trung (dòng dài nhất + lề), không kéo dải mờ hết khung hình
    xpad = int(W * 0.04)
    x1 = int(max(np.percentile(b[:, 0], 2) - xpad, 0)) // 2 * 2
    x2 = min(int(np.percentile(b[:, 2], 98) + xpad), W)
    if x2 - x1 > W * 0.85:
        x1, x2 = 0, W
    print(f"  Có phụ đề Trung trong {frames_with_text}/{len(frames)} khung, x={x1}..{x2}/{W} y={y1}..{y2}/{H}px")
    line_h = int(np.median([f[5] - f[3] for f in keep]))       # cao 1 dòng chữ Trung → chữ Việt in cùng cỡ
    out = {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1, "W": W, "H": H, "line_h": line_h,
           "dialogue": len(texts) >= 6}               # dải phụ đề lời thoại (≥ 6 câu) → chỉ tin chữ trong dải
    out.update(_vote_colors([f[6] for f in keep]))       # màu chữ / màu viền của phụ đề gốc
    if out.get("fill"):
        print(f"  Kiểu chữ gốc: chữ #{out['fill']}" + (f", viền #{out['outline']}" if out.get("outline") else ""))
    return out


def attach_ocr(wd: Path, segs: list) -> int:
    """Gắn chữ phụ đề gốc (OCR) vào từng câu theo thời gian. Trả số câu có OCR."""
    p = wd / "hardsub_text.json"
    texts = read_json(p) if p.exists() and not screen_mode(wd) else []
    n = 0
    for s in segs:
        hit = [t["zh"] for t in texts if t["end"] > s["start"] - 0.3 and t["start"] < s["end"] + 0.3]
        hit = list(dict.fromkeys(hit))
        if hit:
            s["ocr"] = " / ".join(hit)
            n += 1
    return n


# ---------------------------------------------------------------- [3e] lời từ chữ trên video
MISSED_FROM_OCR = os.getenv("MISSED_FROM_OCR", "1") != "0"   # bổ sung câu bị nhận dạng giọng nói bỏ sót từ phụ đề in sẵn
MEME = False               # --meme: video meme/chữ — lời lấy từ chữ trên hình, chữ Việt in đè đúng chỗ chữ Trung,
                           # kiểu chữ meme (đậm, màu, viền dày), chữ nhỏ trên đồ vật chỉ in không đọc
MEME_COLOR = os.getenv("MEME_COLOR", "FFE100").lstrip("#")     # màu chữ meme khi không đo được màu gốc (RRGGBB)
MEME_COVER = (os.getenv("MEME_COVER") or "box").lower()   # meme: box = ô nền trắng bó sát chữ Trung + chữ Việt đen | blur = làm mờ
MEME_FPS = float(os.getenv("MEME_FPS") or "4")      # meme: số khung/giây đọc chữ (dày → theo kịp chữ chạy)
SUB_MATCH_STYLE = os.getenv("SUB_MATCH_STYLE", "1") != "0"   # chữ Việt dùng màu chữ / màu viền như chữ Trung gốc
TEXT_FROM = "auto"         # --text-from: auto | speech (giọng nói) | screen (chữ Trung in trên video)
SCREEN_FPS = float(os.getenv("SCREEN_FPS", "4"))     # số khung/giây khi đọc chữ để lấy lời (dày → mốc hiện/tắt chuẩn hơn)
SUBS_ONLY = False          # --subs-only (đặt trong main)
# Chỉ phụ đề + video có phụ đề Trung in sẵn → lời và mốc hiện/tắt lấy theo đúng từng dòng chữ Trung (không mất ý,
# chữ Việt hiện lâu đúng bằng chữ gốc). 0 = theo giọng nói như cũ.
SUBS_FOLLOW_SCREEN = os.getenv("SUBS_FOLLOW_SCREEN", "1") != "0"
SUB_READ_CPS = float(os.getenv("SUB_READ_CPS") or "16")   # chỉ phụ đề: tốc độ đọc chữ (ký tự/giây) để tính độ dài câu
_SCREEN: dict = {}


def screen_mode(wd: Path) -> bool:
    """Dự án đang lấy lời từ chữ trên video (do chọn, hoặc tự chuyển vì video không có lời nói)."""
    key = str(wd)
    if key not in _SCREEN:
        p = wd / "text_source.json"
        _SCREEN[key] = (read_json(p).get("source") == "screen") if p.exists() else TEXT_FROM == "screen"
    return _SCREEN[key]


def _han_count(text: str) -> int:
    return len(HAN.findall(text))


def _frame_text(result, y0: int) -> str:
    """Các dòng chữ Trung trong 1 khung: trên xuống dưới, trái sang phải (phụ đề 2 dòng → nối liền)."""
    boxes = []
    for box, text, score in (result or []):
        if HAN.search(text) and float(score) > 0.6:
            ys, xs = [p[1] for p in box], [p[0] for p in box]
            boxes.append((min(ys) + y0, min(xs), max(ys) - min(ys), text.strip()))
    if not boxes:
        return ""
    boxes.sort()
    rows = []
    for y, x, h, t in boxes:
        if rows and abs(y - rows[-1][0]) < h * 0.6:
            rows[-1][1].append((x, t))
        else:
            rows.append([y, [(x, t)]])
    return "".join("".join(t for _, t in sorted(r)) for _, r in rows)


def _keep_subtitle(result, img, line_h: float = 0, fill: str | None = None) -> tuple[list, list]:
    """Trong dải phụ đề chỉ giữ chữ của PHỤ ĐỀ, bỏ chữ của cảnh lọt vào cùng hàng (biển dọc 育果 / 福酒 trên kệ,
    nhãn 特价 ở góc): bỏ chữ dọc (ô hẹp hơn cao), chữ cao / thấp lệch hẳn cỡ phụ đề; mỗi hàng lấy ô gần giữa khung
    nhất (phụ đề luôn căn giữa) rồi chỉ ghép thêm ô sát bên CÙNG MÀU với phụ đề. Trả (giữ, các ô đã bỏ)."""
    W = img.shape[1]
    items, drop = [], []
    for box, text, score in (result or []):
        if not HAN.search(text) or float(score) <= 0.6:
            continue
        xs, ys = [q[0] for q in box], [q[1] for q in box]
        x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
        if (_han_count(text) >= 2 and x2 - x1 < (y2 - y1) * 0.9) or \
                (line_h and not 0.55 * line_h <= y2 - y1 <= 1.6 * line_h):   # chữ dọc / lệch cỡ → chữ của cảnh
            drop.append((x1, x2, y1, y2))
            continue
        items.append((x1, x2, y1, y2, box, text, score))
    ref = np.array([int(fill[i:i + 2], 16) for i in (0, 2, 4)]) if fill else None

    def same_color(it) -> bool:
        if ref is None:
            return True
        c = text_colors(img, it[0], it[2], it[1], it[3])
        if not c or not c[0]:
            return True
        return int(np.abs(np.array([int(c[0][i:i + 2], 16) for i in (0, 2, 4)]) - ref).sum()) < 150

    rows = []
    for it in sorted(items, key=lambda i: (i[2] + i[3]) / 2):
        cy, hh = (it[2] + it[3]) / 2, it[3] - it[2]
        hit = next((r for r in rows if abs(cy - r[0]) < hh * 0.6), None)
        (hit[1].append(it) if hit else rows.append([cy, [it]]))
    out = []
    for _, row in rows:
        row.sort()
        hh = float(np.median([i[3] - i[2] for i in row]))
        k = min(range(len(row)), key=lambda i: abs((row[i][0] + row[i][1]) / 2 - W / 2))
        if abs((row[k][0] + row[k][1]) / 2 - W / 2) > W * 0.3:      # không có chữ nào gần giữa → không phải phụ đề
            drop += [i[:4] for i in row]
            continue
        lo = hi = k
        while lo > 0 and row[lo][0] - row[lo - 1][1] <= hh * 1.5 and same_color(row[lo - 1]):
            lo -= 1
        while hi < len(row) - 1 and row[hi + 1][0] - row[hi][1] <= hh * 1.5 and same_color(row[hi + 1]):
            hi += 1
        out += [(i[4], i[5], i[6]) for i in row[lo:hi + 1]]
        drop += [i[:4] for i in row[:lo] + row[hi + 1:]]
    return out, drop


def _line_text(ocr, img, result, avoid: list = ()) -> str:
    """Như _frame_text, nhưng mỗi hàng chữ được cắt cả hàng (nới ngang ~1 chữ) và đọc lại 1 lần: bộ dò hay cắt
    chữ cuối (了) thành ô riêng rồi đọc thành "1", hoặc bỏ sót luôn. Đọc lại kém tin cậy / ít chữ hơn thì giữ cũ."""
    rows = []
    for box, text, score in (result or []):
        ys, xs = [p[1] for p in box], [p[0] for p in box]
        y1, y2 = min(ys), max(ys)
        hit = next((r for r in rows if abs((y1 + y2) / 2 - (r[0] + r[1]) / 2) < (y2 - y1) * 0.6), None)
        item = (min(xs), max(xs), y1, y2, text.strip(), float(score))
        (hit[2].append(item) if hit else rows.append([y1, y2, [item]]))
    out = []
    for _, _, items in sorted(rows, key=lambda r: r[0]):
        items.sort()
        parts = "".join(t for *_, t, s in items if HAN.search(t) and s > 0.6)
        if not parts:
            continue
        if getattr(ocr, "text_rec", None) is not None:
            hh = max(i[3] - i[2] for i in items)
            pad, side = int(hh * 0.15), int(hh * 0.9)        # nới ngang ~1 chữ: chữ cuối bộ dò bỏ sót vẫn được đọc
            x1, x2 = int(max(min(i[0] for i in items) - side, 0)), int(min(max(i[1] for i in items) + side, img.shape[1]))
            y1, y2 = int(max(min(i[2] for i in items) - pad, 0)), int(min(max(i[3] for i in items) + pad, img.shape[0]))
            lx, rx = min(i[0] for i in items), max(i[1] for i in items)
            for ax1, ax2, ay1, ay2 in avoid:              # không nới lấn sang chữ của cảnh đã bỏ (biển hiệu, nhãn)
                if ay1 < y2 and y1 < ay2:
                    if ax2 <= lx:
                        x1 = max(x1, int(ax2) + 1)
                    elif ax1 >= rx:
                        x2 = min(x2, int(ax1) - 1)
            try:
                (whole, sc), = ocr.text_rec([img[y1:y2, x1:x2]])[0]
                if sc > 0.8 and _han_count(whole) >= _han_count(parts) and HAN.search(whole):
                    whole = "".join(ch for ch in whole if not ch.isspace())
                    keep = "？！?!…"                     # bỏ ký tự rác ở 2 đầu do nới khung (：, 1, |…)
                    while whole and not HAN.match(whole[-1]) and whole[-1] not in keep:
                        whole = whole[:-1]
                    while whole and not HAN.match(whole[0]):
                        whole = whole[1:]
                    parts = whole or parts
            except Exception:  # noqa: BLE001
                pass
        out.append(parts)
    return "".join(out)


def _same_line(a: str, b: str) -> bool:
    """2 lần đọc của cùng 1 dòng chữ (OCR mỗi khung đọc sai lệch vài chữ vẫn tính là một)."""
    import difflib
    if a == b:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.7


OCR_SKIP_SAME = os.getenv("OCR_SKIP_SAME", "1") != "0"   # khung có nét chữ y hệt khung vừa đọc → không đọc lại
SCREEN_EXTRA_TEXT = os.getenv("SCREEN_EXTRA_TEXT", "0") == "1"   # video có phụ đề lời thoại: lấy cả chữ ngoài dải phụ đề
OVERLAY_MIN_H = float(os.getenv("OVERLAY_MIN_H") or "0.7")   # chữ trên hình thấp hơn 0.7 × phụ đề = chữ có sẵn trong cảnh → bỏ
OCR_RECHECK = 8                                            # dù giống, cứ 8 khung liền (2 giây) đọc lại 1 lần cho chắc


def _text_mask(img, fill_bgr=None):
    """Nét chữ phụ đề trong ảnh dải chữ (thu nhỏ 1/4): điểm gần màu chữ gốc, không biết màu thì điểm rất sáng.
    So nét chữ chứ không so cả ảnh: nền video phía sau chạy liên tục nhưng chữ đứng yên."""
    import cv2
    small = cv2.resize(img, (max(img.shape[1] // 4, 1), max(img.shape[0] // 4, 1)), interpolation=cv2.INTER_AREA)
    if fill_bgr is not None:
        return np.abs(small.astype(np.int16) - fill_bgr).max(axis=2) < 40
    return small.min(axis=2) > 200


def _same_mask(a, b) -> bool:
    """2 khung cùng dòng chữ: phần nét chữ khác nhau < 12% (hoặc cả 2 gần như không có nét chữ)."""
    if a.shape != b.shape:
        return False
    union = np.logical_or(a, b).sum()
    if union < a.size * 0.002:
        return True
    return np.logical_xor(a, b).sum() / union < 0.12


def screen_lines(wd: Path, region: dict, fps: float = SCREEN_FPS) -> list[dict]:
    """Đọc chữ trong dải phụ đề ở `fps` khung/giây → [{start, end, zh}]: mỗi dòng chữ hiện liền nhau là 1 câu,
    mốc hiện/tắt chính xác ~1/fps giây; chữ mỗi câu lấy bản đọc xuất hiện nhiều nhất (bớt lỗi OCR)."""
    import cv2
    from rapidocr_onnxruntime import RapidOCR
    from collections import Counter
    H, W = region["H"], region["W"]
    pad = int(region["h"] * 0.25)
    y1, y2 = max(region["y"] - pad, 0), min(region["y"] + region["h"] + pad, H)
    fdir = wd / "frames_text"
    shutil.rmtree(fdir, ignore_errors=True)
    fdir.mkdir()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4",
        "-vf", f"fps={fps},crop={W}:{y2 - y1}:0:{y1}", "-q:v", "3", fdir / "%05d.jpg"])
    frames = sorted(fdir.glob("*.jpg"))
    ocr = fast_ocr(RapidOCR())
    reads = []                                        # (giây, chữ, (x trái, x phải) của chữ)
    fill = region.get("fill")
    fill_bgr = np.array([int(fill[i:i + 2], 16) for i in (4, 2, 0)], np.int16) if fill else None
    line_h = float(region.get("line_h") or 0)
    last_mask, last, same_run, skipped = None, ("", None), 0, 0
    for k, f in enumerate(frames):
        progress(0.9 * k / max(len(frames), 1))
        img = cv2.imdecode(np.fromfile(str(f), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        mask = _text_mask(img, fill_bgr)
        if (OCR_SKIP_SAME and last_mask is not None and same_run < OCR_RECHECK
                and _same_mask(mask, last_mask)):
            same_run += 1                            # nét chữ y hệt khung vừa đọc (nền có chạy cũng kệ) → dùng lại
            skipped += 1
            reads.append(((k + 0.5) / fps, *last, False))
            continue
        result, _ = ocr(img)
        result, avoid = _keep_subtitle(result, img, line_h, fill)   # bỏ biển hiệu / nhãn hàng lọt vào hàng phụ đề
        xs = [(min(q[0] for q in b), max(q[0] for q in b)) for b, tx, sc in (result or [])
              if HAN.search(tx) and float(sc) > 0.6]
        ext = (min(a for a, _ in xs), max(b for _, b in xs)) if xs else None
        last, last_mask, same_run = (_line_text(ocr, img, result, avoid), ext), mask, 0
        reads.append(((k + 0.5) / fps, *last, True))   # khung thứ k ứng với giữa khoảng [k, k+1]/fps
    shutil.rmtree(fdir, ignore_errors=True)
    if skipped:
        print(f"  Đọc chữ {len(frames) - skipped}/{len(frames)} khung (bỏ {skipped} khung chữ không đổi)", flush=True)
    lines, cur, miss = [], None, 0
    for t, text, ext, fresh in reads:
        if text and cur and _same_line(text, cur["votes"][-1]):
            cur["votes"].append(text)
            cur["xs"] += [ext] if ext else []
            cur["last"], miss = t, 0
            cur["fresh"] += fresh
            continue
        if not text and cur and miss < 1:            # 1 khung đọc trượt giữa chừng → chưa coi là chữ đã tắt
            miss += 1
            continue
        if cur:
            lines.append(cur)
        cur, miss = ({"first": t, "last": t, "votes": [text], "xs": [ext] if ext else [], "fresh": int(fresh)}
                     if text else None), 0
    if cur:
        lines.append(cur)
    out, half = [], 0.5 / fps
    for c in lines:
        zh = Counter(c["votes"]).most_common(1)[0][0]
        if (len(c["votes"]) < 2 or c["fresh"] < 2) and _han_count(zh) < 2:   # lóe 1 lần đọc, 1 chữ → nhiễu
            continue
        st, en = max(c["first"] - half, 0.0), c["last"] + half
        if out and out[-1]["zh"] == zh and st - out[-1]["end"] < 0.6:   # cùng câu bị ngắt quãng ngắn
            out[-1]["end"] = round(en, 2)
            continue
        line = {"start": round(st, 2), "end": round(en, 2), "zh": zh}
        if c["xs"]:                   # bề ngang câu (px) → vùng mờ vừa khít câu này
            xs = np.array(c["xs"], dtype=float)
            line["x1"], line["x2"] = int(np.percentile(xs[:, 0], 20)), int(np.percentile(xs[:, 1], 80))
        out.append(line)
    return out


# ghép tối đa ngần này dòng phụ đề liền nhau (cùng giọng) thành 1 câu. Mặc định TẮT (1): máy nhận giọng hay gộp nhiều
# người thành 1 giọng → ghép nhầm lời của nhiều người vào 1 câu, dịch sai hẳn.
SCREEN_GROUP = int(os.getenv("SCREEN_GROUP") or "1")


def group_screen_lines(segs: list, max_lines: int | None = None, gap: float = 0.45, max_sec: float = 9.0) -> list:
    """1 câu thoại hay bị cắt thành 2-3 dòng phụ đề (接待甲方能力 / 下降一万倍): dịch rời từng dòng thì sai nghĩa.
    Gộp các dòng liền nhau (cách ≤ `gap` giây, CÙNG GIỌNG — không biết giọng thì không gộp, kẻo gộp lời 2 người) thành 1 câu nhiều vế: AI dịch trọn câu rồi
    chia lại đúng số vế, mỗi vế vẫn hiện đúng thời gian dòng chữ gốc. Dòng in đúng chỗ (meme) / nhãn chữ thì để riêng."""
    max_lines = SCREEN_GROUP if max_lines is None else max_lines
    if max_lines <= 1:
        return segs
    out = []
    for s in segs:
        prev = out[-1] if out else None
        ok = (prev is not None and not (s.get("box") or s.get("overlay_text") or prev.get("box") or prev.get("overlay_text"))
              and s["start"] - prev["end"] <= gap and len(prev["clauses"]) < max_lines
              and s["end"] - prev["start"] <= max_sec
              and s.get("vspk") is not None and s.get("vspk") == prev.get("vspk"))   # không biết giọng: không ghép
        if ok:
            prev["clauses"] = prev["clauses"] + s["clauses"]
            prev["end"] = s["end"]
            prev["zh"] = prev["zh"] + "，" + s["zh"]
        else:
            out.append(dict(s))
    for i, s in enumerate(out):
        s["id"] = i
    return out


def _merge_screen_lines(primary: list[dict], extras: list[dict]) -> list[dict]:
    out = list(primary)
    for line in extras:
        duplicate = any(_same_line(line["zh"], old["zh"])
                        and line["start"] <= old["end"] + 0.8
                        and old["start"] <= line["end"] + 0.8 for old in out)
        if not duplicate:
            out.append(dict(line))
    return sorted(out, key=lambda x: (x["start"], x["end"]))


def _covers(line: str, other: str) -> bool:
    """Dòng chữ trên hình trùng (hoặc nằm trong) 1 câu khác: câu ASR dài thường gồm nhiều dòng phụ đề."""
    a, b = "".join(HAN.findall(line)), "".join(HAN.findall(other))
    return bool(a) and (_same_line(a, b) or (len(a) >= 2 and a in b))


def _add_overlay_segments(segs: list[dict], lines: list[dict], subtitle_lines: list[dict] = ()) -> int:
    """Thêm chữ riêng trên hình (tiêu đề, thẻ chữ) vào câu ASR; bỏ dòng trùng lời nói hoặc phụ đề Trung."""
    added = 0
    next_id = max((int(s.get("id", -1)) for s in segs), default=-1) + 1
    for line in lines:
        duplicate = any(_covers(line["zh"], s.get("zh", "")) and
                        line["start"] <= s["end"] + 0.5 and s["start"] <= line["end"] + 0.5
                        for s in [*segs, *subtitle_lines])
        if duplicate:
            continue
        start, end, text = line["start"], line["end"], line["zh"]
        segs.append({"id": next_id, "start": start, "end": end, "spk": 0, "zh": text,
                     "from_screen": True, "overlay_text": True,
                     "clauses": [whole_clause(text, start, end)]})
        next_id += 1
        added += 1
    segs.sort(key=lambda s: (s["start"], s["end"]))
    return added


def _fuzzy_in(a: str, b: str, need: float = 0.6) -> bool:
    """Phần lớn chữ Hán của a có trong b (theo thứ tự) — chịu được lỗi nhận dạng / OCR vài chữ."""
    import difflib
    a, b = "".join(HAN.findall(a)), "".join(HAN.findall(b))
    if not a or not b:
        return False
    hit = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return hit >= need * len(a)


def _add_missed_lines(segs: list[dict], ocr: list[dict]) -> tuple[int, int]:
    """Phụ đề Trung in sẵn có câu mà nhận dạng giọng nói bỏ sót → thêm câu đó, nhưng CHỈ khi chắc chắn:
    lúc đó không ai đang nói (nằm trong khoảng lặng giữa các câu), đủ dài / đủ chữ để không phải OCR đọc nhầm khung
    chuyển cảnh, và không giống lời nào trong ±2 giây quanh đó (nhận dạng hay sai chữ đồng âm, lệch giờ).
    Câu nằm đè lên lời người khác thì KHÔNG thêm: thêm vào thành 2 dòng chồng nhau / trùng câu, rất rối mắt.
    Trả (số câu thêm, 0)."""
    speech = [s for s in segs if not s.get("overlay_text")]
    next_id = max((int(s.get("id", -1)) for s in segs), default=-1) + 1
    added = 0
    for t in ocr:
        han, dur = _han_count(t["zh"]), t["end"] - t["start"]
        if han < 3 or (dur < 1.5 and han < 6):              # 1 khung OCR + ít chữ → dễ là đọc nhầm
            continue
        st, en = t["start"], t["end"]
        if any(s["start"] < en + 0.3 and st - 0.3 < s["end"] for s in speech):
            continue                                         # đang có người nói → không chen thêm dòng
        around = "".join(s.get("zh", "") for s in speech if s["start"] < en + 2.0 and st - 2.0 < s["end"])
        if _fuzzy_in(t["zh"], around, 0.5):
            continue                                         # đã có trong lời nhận dạng (lệch giờ / sai vài chữ)
        ref = min(speech, key=lambda s: min(abs(s["start"] - st), abs(s["end"] - st)), default=None)
        seg = {"id": next_id, "start": st, "end": en, "spk": ref["spk"] if ref else 0, "zh": t["zh"],
               "from_screen": True, "ocr_fill": True, "clauses": [whole_clause(t["zh"], st, en)]}
        segs.append(seg)
        speech.append(seg)
        next_id += 1
        added += 1
    segs.sort(key=lambda s: (s["start"], s["end"]))
    return added, 0


def _speech_near(asr: list[dict], start: float, end: float, pad: float = 1.0) -> str:
    return "".join(s.get("zh", "") for s in asr if s["start"] < end + pad and start - pad < s["end"])


def _filter_overlays(wd: Path, overlays: list[dict], region: dict, asr: list[dict]) -> list[dict]:
    """Chữ NGOÀI dải phụ đề chính: chỉ giữ chữ chắc là chữ chèn / lời thoại.
    Lớp 1 — video có dải phụ đề lời thoại: mặc định chỉ tin chữ trong dải (SCREEN_EXTRA_TEXT=1 để lấy thêm).
    Lớp 2 — chữ khớp với tiếng nói lúc đó (±1 giây) là lời thoại in chỗ khác (bong bóng thoại) → giữ.
    Lớp 3 — còn lại: phải có ≥ 2 dấu hiệu chữ chèn (đứng yên / có viền / nằm thẳng) và không lặp theo cảnh quay."""
    if not overlays:
        return overlays
    ht = wd / "hardsub_text.json"
    skit = region.get("dialogue", bool(region) and ht.exists() and len(read_json(ht)) >= 6) if region else False
    kept, cut, spoken = [], [], 0
    for o in overlays:
        said = bool(asr) and _han_count(o["zh"]) >= 2 and _fuzzy_in(o["zh"], _speech_near(asr, o["start"], o["end"]), 0.6)
        if said:
            spoken += 1
            kept.append(o)
            continue
        if skit and not SCREEN_EXTRA_TEXT:
            cut.append(o["zh"])
            continue
        if "straight" in o:                       # dự án cũ không có dấu hiệu → giữ như trước
            signs = sum(bool(o.get(k)) for k in ("still", "outline_seen", "straight"))
            if signs < 2:
                cut.append(o["zh"])
                continue
        kept.append(o)
    if cut:
        why = ("video có phụ đề lời thoại → chỉ lấy chữ trong dải phụ đề" if skit and not SCREEN_EXTRA_TEXT
               else "không giống chữ chèn: rung theo cảnh / không viền / nghiêng")
        print(f"  Bỏ {len(cut)} chữ ngoài phụ đề ({why}): " + ", ".join(list(dict.fromkeys(cut))[:5]))
    if spoken:
        print(f"  Giữ {spoken} chữ ngoài dải vì khớp tiếng nói (lời thoại in chỗ khác)")
    return kept


def _mark_unspoken(segs: list[dict], asr: list[dict], voices: list) -> int:
    """Dòng phụ đề trong dải mà KHÔNG khớp tiếng nói và lúc đó không ai nói → đánh dấu "Cần xem" (không tự xoá:
    có thể máy nghe sót). Chỉ làm khi nhận dạng giọng nói ra đủ lời để so."""
    if sum(_han_count(s.get("zh", "")) for s in asr) < 20:
        return 0
    n = 0
    for sg in segs:
        if not sg.get("band") or _han_count(sg["zh"]) < 2:
            continue
        if _fuzzy_in(sg["zh"], _speech_near(asr, sg["start"], sg["end"], 1.5), 0.5):
            continue
        dur = max(sg["end"] - sg["start"], 0.3)
        said = sum(max(0.0, min(s["end"], sg["end"]) - max(s["start"], sg["start"])) for s in asr)
        heard = sum(max(0.0, min(b, sg["end"]) - max(a, sg["start"])) for a, b, _ in voices)
        talking = max(said, heard) >= 0.4 * dur      # có người nói trong phần lớn lúc dòng chữ hiện
        if not talking:
            sg["check"] = "Không nghe thấy ai nói câu này — có thể là chữ trên hình, không phải lời thoại"
            n += 1
    return n


def step_screen(wd: Path, force=False):
    """Use speech when present, supplementing it with independent OCR title cards."""
    print("[3e] Chọn nguồn lời: giọng nói hoặc chữ trên video")
    if done(wd, "text_source.json", force=force):
        state = read_json(wd / "text_source.json")
        if not state.get("hybrid_ocr"):
            # Dự án cũ: giữ nguyên nguồn lời đã chọn, không chèn câu mới vào bản đã dịch.
            write_json(wd / "text_source.json", {**state, "hybrid_ocr": True})
        print(f"  Nguồn lời: {'chữ trên video' if screen_mode(wd) else 'giọng nói'}")
        return
    _SCREEN.pop(str(wd), None)
    region = read_json(wd / "hardsub.json") if (wd / "hardsub.json").exists() else {}
    overlays = read_json(wd / "screen_overlay_text.json") if (wd / "screen_overlay_text.json").exists() else []
    segs = read_json(wd / "segments.zh.json") if (wd / "segments.zh.json").exists() else []
    asr = [s for s in segs if not s.get("from_screen")]          # lời máy nghe được (so với chữ trên hình)
    overlays = _filter_overlays(wd, overlays, region, asr)
    if TEXT_FROM == "speech":
        write_json(wd / "text_source.json", {"source": "speech", "hybrid_ocr": True})
        print("  Nguồn lời: giọng nói (đã chọn)")
        return
    follow = (TEXT_FROM == "auto" and SUBS_ONLY and SUBS_FOLLOW_SCREEN and not MEME and region
              and (wd / "hardsub_text.json").exists() and read_json(wd / "hardsub_text.json"))
    if follow:
        print("  Chỉ phụ đề + video có phụ đề Trung in sẵn → dịch theo từng dòng chữ Trung, "
              "chữ Việt hiện / tắt đúng lúc chữ gốc")
    elif TEXT_FROM == "auto":
        asr_chars = sum(_han_count(s["zh"]) for s in segs)
        ocr = read_json(wd / "hardsub_text.json") if (wd / "hardsub_text.json").exists() else []
        ocr_chars = sum(_han_count(t["zh"]) for t in {t["zh"]: t for t in ocr}.values())
        ocr_chars += sum(_han_count(t["zh"]) for t in overlays)
        if segs and (not region and not overlays or asr_chars >= max(8, 0.35 * ocr_chars)):
            voiced, silent = _add_missed_lines(segs, ocr) if MISSED_FROM_OCR else (0, 0)
            if voiced or silent:
                print(f"  Phụ đề Trung có {voiced} câu nằm trong khoảng lặng mà nhận dạng giọng nói bỏ sót → bổ sung")
            added = _add_overlay_segments(segs, overlays, ocr)
            if added:
                print(f"  Bổ sung {added} dòng chữ riêng trên hình")
            if added or voiced or silent:
                write_json(wd / "segments.zh.json", segs)
            write_json(wd / "text_source.json", {"source": "speech", "overlay_lines": added, "missed_lines": voiced + silent,
                                                 "hybrid_ocr": True})
            print(f"  Nguồn lời: giọng nói ({asr_chars} ký tự nhận dạng)")
            return
        if not segs and not region and not overlays:
            raise RuntimeError("Không tìm thấy lời nói hoặc chữ đọc được trên video.")
        if not region and not overlays and segs:
            write_json(wd / "text_source.json", {"source": "speech", "hybrid_ocr": True})
            return
        print(f"  Nhận dạng được ít lời ({asr_chars} ký tự); chuyển sang chữ trên video")
    primary = screen_lines(wd, region) if region else []
    for line in primary:
        line["band"] = True
    lines = _merge_screen_lines(primary, overlays)
    if not lines:
        raise RuntimeError("Không có lời Trung hoặc chữ trên video đọc được.")
    write_json(wd / "hardsub_text.json", primary)
    segs = [{"id": i, "start": line["start"], "end": line["end"], "spk": 0,
             "zh": line["zh"], "from_screen": True, **({"band": True} if line.get("band") else {}),
             "clauses": [whole_clause(line["zh"], line["start"], line["end"])]}
            for i, line in enumerate(lines)]
    voices = read_json(wd / "asr_voices.json") if (wd / "asr_voices.json").exists() else []
    nck = _mark_unspoken(segs, asr, voices)
    if nck:
        print(f"  {nck} dòng phụ đề không khớp tiếng nói và lúc đó không ai nói → đánh dấu Cần xem")
    if voices and not MEME:
        n = 0
        for sg in segs:
            ov: dict = {}
            for a, b, v in voices:
                o = min(b, sg["end"]) - max(a, sg["start"])
                if o > 0:
                    ov[v] = ov.get(v, 0) + o
            if ov:
                sg["vspk"] = max(ov, key=ov.get)
                n += 1
        print(f"  Khớp giọng nói với chữ: {n}/{len(segs)} dòng biết giọng ai, {len({x[2] for x in voices})} giọng")
    if MEME:
        for s, line in zip(segs, lines):
            if line.get("box"):                   # chữ ngoài dải chính: in đúng chỗ của nó (chạy theo nếu chữ chạy)
                s.update({k: line[k] for k in ("box", "track", "fill", "outline") if k in line})
                if _han_count(line["zh"]) <= 4:   # chữ nhỏ trên đồ vật ("保险" trên tờ giấy): chỉ in, không đọc
                    s["overlay_text"] = True
    n0 = len(segs)
    segs = group_screen_lines(segs)
    if len(segs) < n0:
        print(f"  Ghép {n0} dòng phụ đề thành {len(segs)} câu (dòng liền nhau cùng giọng dịch chung cho trọn ý, "
              "mỗi dòng vẫn hiện đúng lúc chữ gốc)")
    write_json(wd / "segments.zh.json", segs)
    if not (wd / "audio/no_vocals.wav").exists():
        (wd / "audio").mkdir(exist_ok=True)
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4", "-vn", "-ac", "2", "-ar", SR,
            wd / "audio/no_vocals.wav"])
    # chọn meme nhưng đa số dòng là phụ đề ở 1 dải cố định → thực ra là phim / tiểu phẩm có thoại:
    # vẫn chốt nhân vật + xưng hô cho từng câu (need_roles), chỉ giữ cách in chữ của meme
    dialogue = bool(MEME and len(primary) >= 6 and len(primary) >= 0.6 * n0)
    if dialogue:
        print(f"  {len(primary)}/{n0} dòng là phụ đề hội thoại → vẫn chốt nhân vật và xưng hô từng câu"
              " (video phim có phụ đề nên chọn Chỉ phụ đề, kiểu thường)")
    write_json(wd / "text_source.json", {"source": "screen", "lines": len(segs), "hybrid_ocr": True, "meme": MEME,
                                         "dialogue": dialogue})
    _SCREEN[str(wd)] = True
    print(f"  Nguồn lời: chữ trên video ({len(segs)} dòng)")


def video_size(wd: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(wd / "input.mp4")], capture_output=True, text=True).stdout.strip()
    try:
        w, h = map(int, out.split(",")[:2])
        return w, h
    except ValueError:
        return 1080, 1920


def ass_play_x(W: int, H: int) -> int:
    """Bề ngang hệ toạ độ của vi.ass: cao 288 (như SRT qua libass), ngang theo đúng tỉ lệ khung → toạ độ không méo."""
    return max(int(round(288 * W / H)), 1)


def ass_color(hexrgb: str) -> str:
    """"RRGGBB" → màu ASS &HBBGGRR&."""
    return f"&H{hexrgb[4:6]}{hexrgb[2:4]}{hexrgb[0:2]}&"


def outline_for(fill: str, outline: str | None) -> str:
    """Màu viền: của chữ gốc nếu đo được; không có viền → màu tương phản để chữ vẫn nổi trên nền đã làm mờ."""
    if outline:
        return outline
    r, g, b = (int(fill[i:i + 2], 16) for i in (0, 2, 4))
    return "101010" if 0.299 * r + 0.587 * g + 0.114 * b > 110 else "F2F2F2"


def color_tags(seg: dict | None) -> str:
    if MEME_COVER == "box" and seg and seg.get("box"):   # chữ đen, viền trắng (đọc được cả khi tràn ra ngoài ô)
        return "\\1c&H101010&\\3c&HFFFFFF&"
    if not (SUB_MATCH_STYLE and seg and seg.get("fill")):
        return ""
    return "\\1c%s\\3c%s" % (ass_color(seg["fill"]), ass_color(outline_for(seg["fill"], seg.get("outline"))))


_PX_FONT: dict = {}


def text_px(text: str, size_px: float) -> float:
    """Bề ngang (px) libass vẽ `text` với FontSize = size_px (libass co font theo cao chữ ascent+descent, PIL theo em)."""
    from PIL import ImageFont
    k = max(int(size_px), 8)
    if k not in _PX_FONT:
        try:
            _PX_FONT[k] = ImageFont.truetype(str(_FONT_FILE), k)
        except OSError:
            _PX_FONT[k] = None
    f = _PX_FONT[k]
    if f is None:
        return 0.55 * size_px * len(text)
    asc, desc = f.getmetrics()
    return f.getlength(text) * k / max(asc + desc, 1) * 0.84    # 0.84: đo thật trên video libass xuất ra


def meme_fs(box: list, W: int, H: int, text: str = "") -> float:
    """Cỡ chữ (FontSize, hệ toạ độ cao 288) của 1 dòng chữ Việt in vào chỗ chữ Trung `box`."""
    x1, y1, x2, y2 = box
    k = H / 288
    em = float(np.clip((y2 - y1) * H * 0.92, H * 0.022, min(H * 0.075, W * 0.05)))
    if text:              # chữ Việt dài hơn chữ Trung nhiều → thu nhỏ cho vừa chỗ
        wide = 1.25 if MEME_COVER == "box" else 1.8      # ô trắng: chữ Việt gọn quanh ô (ô chỉ nới ra chút ít)
        fit = max((x2 - x1) * W * wide, W * 0.1) / (0.55 * max(len(text), 1))
        em = max(min(em, fit), H * 0.03)
    return em * SUB_SCALE / 0.65 / k


def box_tags(box: list, W: int, H: int, text: str = "", seg: dict | None = None, pos: str = "") -> str:
    """Thẻ libass đặt 1 dòng chữ Việt vào giữa chỗ chữ Trung `box` (tỉ lệ x1,y1,x2,y2), cùng cỡ, cùng màu chữ gốc.
    `pos` (vd "\\move(…)") thay cho vị trí đứng yên. Chỉ dùng trong vi.ass (ffmpeg bỏ thẻ {\\…} trong SRT trừ {\\anN})."""
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2 * ass_play_x(W, H), (y1 + y2) / 2 * 288
    fs = meme_fs(box, W, H, text)
    where = pos or "\\pos(%.1f,%.1f)" % (cx, cy)
    if MEME_COVER == "box":       # ô trắng: viền trắng mỏng (chỉ lộ khi chữ tràn ra ngoài ô), không đổ bóng
        return "{\\an5%s\\fs%.1f\\bord%.1f\\shad0%s}" % (where, fs, max(fs * 0.08, 1), color_tags(seg))
    return "{\\an5%s\\fs%.1f\\bord%.1f\\shad%.1f%s}" % (where, fs, max(fs * (0.14 if MEME else 0.09), 1),
                                                     max(fs * 0.06, 0.6), color_tags(seg))


def moving_events(seg: dict, start: float, end: float, text: str, W: int, H: int) -> list:
    """Chữ Trung chạy trên hình → chữ Việt chạy theo: tách thành từng đoạn giữa 2 mốc, mỗi đoạn \\move từ mốc
    trước tới mốc sau (libass nội suy từng khung), trước mốc đầu / sau mốc cuối thì đứng yên."""
    px = ass_play_x(W, H)
    pts = [(t, (x1 + x2) / 2 * px, (y1 + y2) / 2 * 288) for t, x1, y1, x2, y2 in seg["track"]]
    out, box = [], seg["box"]
    tag = lambda where: box_tags(box, W, H, text, seg, where)   # noqa: E731
    if start < pts[0][0]:
        out.append((start, pts[0][0], tag("\\pos(%.1f,%.1f)" % pts[0][1:]) + text))
    for (ta, xa, ya), (tb, xb, yb) in zip(pts, pts[1:]):
        a, b = max(ta, start), min(tb, end)
        if b - a < 0.02:
            continue
        f0, f1 = (a - ta) / (tb - ta), (b - ta) / (tb - ta)          # đoạn bị cắt bớt → nội suy lại 2 đầu
        p0 = (xa + (xb - xa) * f0, ya + (yb - ya) * f0)
        p1 = (xa + (xb - xa) * f1, ya + (yb - ya) * f1)
        out.append((a, b, tag("\\move(%.1f,%.1f,%.1f,%.1f)" % (*p0, *p1)) + text))
    if end > pts[-1][0]:
        out.append((max(pts[-1][0], start), end, tag("\\pos(%.1f,%.1f)" % pts[-1][1:]) + text))
    return out


def write_ass(path: Path, events: list, W: int, H: int):
    """Phụ đề có vị trí riêng từng dòng (meme) → file ASS. Kiểu mặc định giống SRT qua ffmpeg để force_style
    (cỡ chữ, viền, màu…) áp y như với vi.srt."""
    def t(x):
        cs = int(round(x * 100))
        return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {ass_play_x(W, H)}", "PlayResY: 288",
            "ScaledBorderAndShadow: yes", "WrapStyle: 0", "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
            "MarginR, MarginV, Encoding",
            "Style: Default,Arial,16,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1",
            "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    body = ["Dialogue: 0,%s,%s,Default,,0,0,0,,%s" % (t(a), t(b), x.replace("\n", "\\N")) for a, b, x in events]
    path.write_text("\n".join(head + body) + "\n", encoding="utf-8")


def meme_mode(wd: Path) -> bool:
    p = wd / "text_source.json"
    return MEME or bool(p.exists() and read_json(p).get("meme"))


def dialogue_video(wd: Path) -> bool:
    """Chọn meme nhưng chữ chủ yếu là phụ đề hội thoại (phim ngắn có phụ đề) — xem step_screen."""
    p = wd / "text_source.json"
    return bool(p.exists() and read_json(p).get("dialogue"))


def _piecewise(pts: list) -> str:
    """[(giây, giá trị)] → biểu thức ffmpeg theo t, nội suy thẳng giữa các mốc (đứng yên ngoài 2 đầu)."""
    expr = f"{pts[-1][1]:.1f}"
    for (ta, va), (tb, vb) in reversed(list(zip(pts, pts[1:]))):
        expr = f"if(lt(t,{tb:.3f}),{va:.1f}+({vb - va:.1f})*(t-{ta:.3f})/{max(tb - ta, 1e-3):.3f},{expr})"
    return f"if(lt(t,{pts[0][0]:.3f}),{pts[0][1]:.1f},{expr})"


def _blur_box(src: str, dst: str, x: int, y: int, w: int, h: int, line_h: float, W: int, H: int,
              spans: list[tuple[float, float]], track: list | None = None) -> str:
    """Làm mờ vừa khít 1 vùng chữ Trung: che kín vùng chữ, mép mờ dần ra NGOÀI (không lấn vào chữ, không cạnh cắt),
    tối nhẹ, chỉ bật trong `spans` (trống = suốt video). Trả 1 đoạn filtergraph [src] → [dst]."""
    # mép mờ theo cỡ chữ (không theo bề ngang khung hình) → câu dài không bị mờ lố ra hai bên
    fy = max(int(min(h * 0.45, line_h * 0.6)), 4)
    fx = max(int(min(w * 0.12, line_h * 0.8)), 4)
    x0, x1 = max(x - fx, 0) // 2 * 2, min(x + w + fx, W)
    y0, y1 = max(y - fy, 0) // 2 * 2, min(y + h + fy, H)
    bw, bh = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    if bw < 8 or bh < 8:
        return f"[{src}]null[{dst}]"
    sides = [(x - x0, "X"), (x0 + bw - (x + w), "(W-1-X)"), (y - y0, "Y"), (y0 + bh - (y + h), "(H-1-Y)")]
    rad = max(2, min(int(line_h * 0.35), bh // 4 - 1, bw // 4 - 1, 24))   # đủ để không đọc được chữ Trung
    enable = f":enable='{'+'.join(f'between(t,{a:.2f},{b:.2f})' for a, b in spans)}'" if spans else ""
    px, py = str(x0), str(y0)
    if track:             # chữ chạy: vùng mờ chạy theo (toạ độ góc trên-trái của hộp chữ theo thời gian)
        ex = _piecewise([(t, vx - fx) for t, vx, _ in track])
        ey = _piecewise([(t, vy - fy) for t, _, vy in track])
        px = f"'clip(2*floor(({ex})/2),0,{W - bw})'"
        py = f"'clip(2*floor(({ey})/2),0,{H - bh})'"
    head = f"[{src}]split[{dst}a][{dst}b];[{dst}b]crop={bw}:{bh}:{px}:{py},boxblur={rad}:2,eq=brightness=-0.06,"
    if BLUR_MODE == "geq":     # kiểu cũ: tính độ trong từng điểm ảnh mỗi khung — chậm, dự phòng
        alpha = "*".join(f"clip({v}/{d},0,1)" for d, v in sides if d > 2) or "1"
        mid = f"format=yuva444p,geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='255*{alpha}'[{dst}m];"
    else:   # mặt nạ dựng ngay trong ffmpeg từ chính vùng cắt: trắng, mép đen, nhoè ra → mép mờ dần; nhanh, không cần file
        dl, dr, dt, db = (d if d > 2 else 0 for d, _ in sides)
        strips = []
        for cond, box in ((dl, f"x=0:y=0:w={int(dl * 0.45)}:h=ih"), (dr, f"x=iw-{int(dr * 0.45)}:y=0:w={int(dr * 0.45)}:h=ih"),
                          (dt, f"x=0:y=0:w=iw:h={int(dt * 0.45)}"), (db, f"x=0:y=ih-{int(db * 0.45)}:w=iw:h={int(db * 0.45)}")):
            if int(cond * 0.45) > 0:
                strips.append(f"drawbox={box}:color=black:t=fill")
        sx = max(dl, dr) / 4
        sy = max(dt, db) / 4
        if strips:
            mid = (f"split[{dst}c][{dst}k0];[{dst}k0]format=gray,lut=c0=255," + ",".join(strips)
                   + f",gblur=sigma={max(sx, 0.5):.1f}:sigmaV={max(sy, 0.5):.1f}[{dst}k];"
                   f"[{dst}c]format=yuva420p[{dst}c2];[{dst}c2][{dst}k]alphamerge[{dst}m];")
        else:
            mid = f"format=yuva420p[{dst}m];"
    return head + mid + f"[{dst}a][{dst}m]overlay={px}:{py}:format=auto{enable}[{dst}]"


BLUR_MODE = os.getenv("BLUR_MODE", "soft")      # soft: mép mờ tạo trong ffmpeg (nhanh) | geq: kiểu cũ (chậm, chắc)


def _band_boxes(wd: Path, x: int, y: int, w: int, h: int, sx: float, W: int) -> list[dict]:
    """Dải phụ đề Trung → vài vùng mờ theo bề ngang từng câu (câu ngắn không bị mờ cả dải dài). Gom các câu dài gần
    bằng nhau vào 1 vùng (tối đa 4 vùng cho ffmpeg nhanh). Dữ liệu cũ không có bề ngang từng câu → 1 vùng cả dải."""
    p = wd / "hardsub_text.json"
    lines = [t for t in (read_json(p) if p.exists() else []) if "x1" in t]
    if not lines:
        return [{"x": x, "w": w, "spans": hardsub_spans(wd)}]
    pad = int(h * 0.12)
    items = []
    for t in lines:
        a, b = max(int(t["x1"] * sx) - pad, x), min(int(t["x2"] * sx) + pad, x + w)
        if b - a > 8:
            items.append((b - a, a, b, t))
    if not items:
        return [{"x": x, "w": w, "spans": hardsub_spans(wd)}]
    items.sort(key=lambda r: r[0])
    groups = [[items[0]]]
    for it in items[1:]:                       # câu rộng hơn câu hẹp nhất nhóm quá 12% → nhóm mới
        (groups[-1].append(it) if it[0] <= groups[-1][0][0] * 1.12 else groups.append([it]))
    while len(groups) > 4:                     # quá nhiều nhóm → gộp 2 nhóm liền kề chênh nhau ít nhất
        i = min(range(len(groups) - 1), key=lambda k: groups[k + 1][-1][0] / groups[k][0][0])
        groups[i:i + 2] = [groups[i] + groups[i + 1]]
    out = []
    for g in groups:
        a, b = min(it[1] for it in g), max(it[2] for it in g)
        spans = []
        for s0, s1 in sorted((max(it[3]["start"] - 0.6, 0), it[3]["end"] + 0.6) for it in g):
            if spans and s0 - spans[-1][1] < 1.0:
                spans[-1] = (spans[-1][0], max(spans[-1][1], s1))
            else:
                spans.append((s0, s1))
        out.append({"x": a, "w": b - a, "spans": spans})
    return out


def _meme_boxes(wd: Path, W: int, H: int) -> list[dict]:
    """Các chỗ chữ Trung ngoài dải chính (meme) → vùng làm mờ: chữ đứng yên gộp theo chỗ, chữ chạy mỗi dòng 1 vùng
    chạy theo nó."""
    p = wd / "segments.vi.json"
    places: dict = {}
    moving = []
    vw: dict = {}                                # ô trắng: bề ngang chữ Việt (px) → ô nới ra vừa đủ chứa chữ Việt
    for s in (read_json(p) if p.exists() else []):
        b = s.get("box")
        if not b:
            continue
        span = (max(s["start"] - 0.3, 0), s["end"] + 0.3)
        tw = text_px(s.get("vi") or "", meme_fs(b, W, H, s.get("vi") or "") * H / 288) if MEME_COVER == "box" else 0
        if s.get("track"):
            moving.append((s["track"], span, tw))
            continue
        key = (round(b[0], 2), round(b[1], 2), round(b[2], 2), round(b[3], 2))
        places.setdefault(key, []).append(span)
        vw[key] = max(vw.get(key, 0), tw)
    out = []
    for (x1, y1, x2, y2), spans in places.items():
        pad = (y2 - y1) * H * 0.2
        cw = max((x2 - x1) * W, vw.get((x1, y1, x2, y2), 0) + (y2 - y1) * H * 0.2)
        x, y = int((x1 + x2) / 2 * W - cw / 2 - pad), int(y1 * H - pad)
        w, h = int(cw + 2 * pad), int((y2 - y1) * H + 2 * pad)
        x, y = max(x, 0), max(y, 0)
        out.append({"x": x, "y": y, "w": min(w, W - x), "h": min(h, H - y), "line_h": (y2 - y1) * H,
                    "spans": sorted(spans)})
    for track, span, tw in moving:
        bh = max((y2 - y1) for _, _, y1, _, y2 in track) * H
        bw = max(max((x2 - x1) for _, x1, _, x2, _ in track) * W, tw + bh * 0.2)
        pad = bh * 0.2
        w, h = int(min(bw + 2 * pad, W)), int(min(bh + 2 * pad, H))
        pts = [(t, (x1 + x2) / 2 * W - w / 2, (y1 + y2) / 2 * H - h / 2) for t, x1, y1, x2, y2 in track]
        out.append({"x": int(pts[0][1]), "y": int(pts[0][2]), "w": w, "h": h, "line_h": bh, "spans": [span],
                    "track": pts})
    return out                                    # làm mờ chung 1 lượt (_meme_blur) → nhiều vùng vẫn nhanh


def _simplify(pts: list, tol: float) -> list:
    """Bớt mốc của quỹ đạo chữ chạy (Douglas-Peucker trên x, y): giữ mốc ở chỗ đổi hướng, bỏ mốc nằm trên đường thẳng."""
    if len(pts) <= 2:
        return list(pts)
    (t0, x0, y0), (t1, x1, y1) = pts[0], pts[-1]
    best, k = -1.0, 0
    for i in range(1, len(pts) - 1):
        t, x, y = pts[i]
        f = (t - t0) / max(t1 - t0, 1e-6)
        dev = max(abs(x - (x0 + (x1 - x0) * f)), abs(y - (y0 + (y1 - y0) * f)))
        if dev > best:
            best, k = dev, i
    if best <= tol:
        return [pts[0], pts[-1]]
    return _simplify(pts[:k + 1], tol)[:-1] + _simplify(pts[k:], tol)


def _meme_rects(bx: dict, W: int, H: int) -> list[tuple]:
    """1 vùng chữ meme → các ô (x, y, w, h, [(bắt đầu, kết thúc)]) cho mặt nạ làm mờ. Chữ chạy: mỗi quãng giữa 2 mốc
    (đã bớt mốc) là 1 ô phủ hết đường chữ đi trong quãng đó, quãng đi xa thì chia nhỏ để ô không quá to."""
    # lề: làm mờ thì mờ dần ra ngoài chữ; ô trắng thì bó sát (vùng chữ đã nới 0.2 × cỡ chữ mỗi bên → còn 0.08)
    m = int(bx["line_h"] * 0.3) if MEME_COVER != "box" else -int(bx["line_h"] * 0.12)
    w, h = bx["w"] + 2 * m, bx["h"] + 2 * m

    def rect(x0, y0, x1, y1, spans):
        x0, y0 = max(int(x0), 0), max(int(y0), 0)
        x1, y1 = min(int(x1), W), min(int(y1), H)
        return (x0, y0, x1 - x0, y1 - y0, spans) if x1 - x0 > 4 and y1 - y0 > 4 else None

    if not bx.get("track"):
        return [r for r in [rect(bx["x"] - m, bx["y"] - m, bx["x"] - m + w, bx["y"] - m + h, bx["spans"])] if r]
    a0, a1 = bx["spans"][0]
    pts = _simplify([(t, x - m, y - m) for t, x, y in bx["track"]], max(bx["line_h"] * 0.15, 3))
    out = [rect(pts[0][1], pts[0][2], pts[0][1] + w, pts[0][2] + h, [(a0, pts[0][0])]) if a0 < pts[0][0] else None,
           rect(pts[-1][1], pts[-1][2], pts[-1][1] + w, pts[-1][2] + h, [(pts[-1][0], a1)]) if a1 > pts[-1][0] else None]
    for (ta, xa, ya), (tb, xb, yb) in zip(pts, pts[1:]):
        step = 6 if MEME_COVER == "box" else 2    # ô trắng: mẩu ngắn hơn để ô không phình khi chữ chạy
        n = max(1, int(max(abs(xb - xa) / max(w, 1), abs(yb - ya) / max(h, 1)) * step) + 1)
        n = min(n, 80)
        for i in range(n):
            f0, f1 = i / n, (i + 1) / n
            px0, py0 = xa + (xb - xa) * f0, ya + (yb - ya) * f0
            px1, py1 = xa + (xb - xa) * f1, ya + (yb - ya) * f1
            out.append(rect(min(px0, px1), min(py0, py1), max(px0, px1) + w, max(py0, py1) + h,
                            [(ta + (tb - ta) * f0 - 0.04, ta + (tb - ta) * f1 + 0.04)]))
    return [r for r in out if r]


def _meme_blur(src: str, dst: str, boxes: list[dict], W: int, H: int) -> str:
    """Làm mờ TẤT CẢ chỗ chữ meme trong 1 lượt: 1 bản mờ cả khung + 1 mặt nạ (ô trắng ở chỗ chữ, chỉ bật lúc chữ hiện,
    nhoè mép) → phủ 1 lần. Trước đây mỗi chỗ chữ là 1 chuỗi lọc riêng chạy suốt video: 40 chỗ = chậm gấp ~40 lần,
    chữ chạy lâu còn làm biểu thức vị trí quá sâu, ffmpeg không đọc nổi."""
    rects = [r for bx in boxes for r in _meme_rects(bx, W, H)]
    if not rects:
        return f"[{src}]null[{dst}]"
    if MEME_COVER == "box":                       # ô nền trắng vừa khít chữ Trung (chữ Việt đen in lên trên)
        return f"[{src}]" + ",".join(
            "drawbox=x=%d:y=%d:w=%d:h=%d:color=white:t=fill:enable='%s'"
            % (x, y, w, h, "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans))
            for x, y, w, h, spans in rects) + f"[{dst}]"
    lh = float(np.median([bx["line_h"] for bx in boxes]))
    rad = max(2, min(int(lh * 0.35), 24))
    sig = max(lh * 0.12, 1.5)
    draws = []
    for x, y, w, h, spans in rects:
        en = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans)
        draws.append(f"drawbox=x={x}:y={y}:w={w}:h={h}:color=white:t=fill:enable='{en}'")
    return (f"[{src}]split[{dst}a][{dst}b];[{dst}b]split[{dst}c][{dst}k0];"
            f"[{dst}c]boxblur={rad}:2,eq=brightness=-0.06,format=yuva420p[{dst}bl];"
            f"[{dst}k0]format=yuv420p,lutyuv=y=0:u=128:v=128," + ",".join(draws)
            + f",format=gray,gblur=sigma={sig:.1f}[{dst}k];"
            f"[{dst}bl][{dst}k]alphamerge[{dst}m];[{dst}a][{dst}m]overlay=0:0:format=auto[{dst}]")


SUB_SCALE = float(os.getenv("SUB_SCALE") or "0.8")     # cỡ chữ Việt so với chữ Trung gốc (câu Việt dài gấp ~2 → nhỏ hơn)


def _band_white_rects(wd: Path, cy: float, line_h: float, em: float, sx: float, W: int, H: int,
                      top: bool) -> list[tuple]:
    """Meme kiểu ô trắng: mỗi dòng chữ Trung của dải chính → 1 ô (x, y, w, h, bắt đầu, kết thúc) bó sát chữ Trung,
    nới ra vừa đủ nếu câu Việt cùng lúc dài hơn (câu quá dài xuống dòng → ô cao thêm theo hướng chữ tràn)."""
    p = wd / "hardsub_text.json"
    lines = [t for t in (read_json(p) if p.exists() else []) if "x1" in t]
    pv = wd / "segments.vi.json"
    vis = [v for v in (read_json(pv) if pv.exists() else []) if not v.get("box") and v.get("vi")]
    out = []
    pad = line_h * 0.12
    for t in lines:
        cn_w = (t["x2"] - t["x1"]) * sx
        cx = (t["x1"] + t["x2"]) / 2 * sx
        vi = [v["vi"] for v in vis if v["start"] < t["end"] and t["start"] < v["end"]]
        tw = max((text_px(v, em / 0.65) for v in vi), default=0)
        n = max(1, int(np.ceil(tw / (W - 24 * H / 288)))) if tw else 1   # libass xuống dòng khi quá bề ngang trừ lề 12+12
        bw = min(max(cn_w, tw / n) + 2 * pad, W)
        bh = max(line_h, em * 1.15) + 2 * pad
        x0 = min(max(cx - bw / 2, 0), W - bw)
        y0 = cy - bh / 2
        bh += em * 0.3                             # chữ Việt (đáy ở cy + 0.62 em) lệch xuống → ô dài xuống chút
        if n > 1:                                  # xuống dòng: an8 (nửa trên) tràn xuống, còn lại tràn lên
            extra = (n - 1) * em * 1.25
            y0 = y0 if top else y0 - extra
            bh += extra
        y0 = max(y0, 0)
        out.append((int(x0), int(y0), int(bw), int(min(bh, H - y0)), max(t["start"] - 0.1, 0), t["end"] + 0.1))
    return out


def cover_filter(wd: Path, style: str, W: int = 0, H: int = 0) -> str:
    """Filter ffmpeg. Có phụ đề Trung in sẵn → làm mờ VỪA KHÍT dòng chữ Trung (mép mờ dần vào hình, tối nhẹ, chỉ lúc
    chữ Trung hiện), rồi in chữ Việt CÙNG CỠ chữ Trung, căn giữa đúng chỗ đó; chữ trắng viền đen + bóng nên câu dài
    xuống dòng vẫn đọc rõ mà không cần nền to. Không có chữ Trung → chỉ in phụ đề.
    Video meme: chữ Việt kiểu meme (đậm, màu, viền dày); chữ Trung ở chỗ khác trên hình cũng được làm mờ."""
    r = read_json(wd / "hardsub.json") if (wd / "hardsub.json").exists() else {}
    meme = meme_mode(wd)
    if meme:
        c = MEME_COLOR if re.fullmatch(r"[0-9A-Fa-f]{6}", MEME_COLOR) else "FFE100"
        style = re.sub(r"(PrimaryColour|Bold)=[^,]*,?", "", style).rstrip(",")
        style += f",PrimaryColour=&H00{c[4:6]}{c[2:4]}{c[0:2]},Bold=1"          # ASS: &HAABBGGRR
    boxes = _meme_boxes(wd, W, H) if meme and W and H else []
    if not r:
        if meme:                                  # meme không có dải chữ cố định: chữ Việt dày viền hơn
            style = re.sub(r"Outline=[^,]*", "Outline=2.2", style)
        if not boxes:
            return f"subtitles=vi.srt:force_style='{style}'"
        return _meme_blur("in", "v1", boxes, W, H) + f";[v1]subtitles=vi.srt:force_style='{style}'[out]"
    x, y, w, h = r["x"], r["y"], r["w"], r["h"]
    H = H or r["H"]
    W = W or r.get("W") or int(H * 9 / 16)
    sx, sy = W / r.get("W", W), H / r["H"]                    # hardsub đo trên ảnh OCR → đổi sang cỡ video thật
    x, w, y, h = int(x * sx), int(w * sx), int(y * sy), int(h * sy)
    k = H / 288                                               # SRT: libass dùng hệ toạ độ cao 288
    line_h = (r.get("line_h") or min(h - 2 * int(r["H"] * 0.015), H * 0.07)) * sy
    # cỡ chữ Việt (px) ≈ chữ Trung; nhưng câu Việt dài hơn câu Trung ~1.6 lần → khung dọc hẹp giới hạn theo bề ngang
    # (≈ 26 ký tự/dòng) để câu thường vẫn 1 dòng
    em = float(np.clip(line_h * 0.92, H * 0.022, min(H * 0.07, W * 0.042))) * SUB_SCALE
    size = em / 0.65 / k                                      # libass: cỡ em ≈ 0.65 × FontSize (đo thật với font đi kèm)
    cy = y + h / 2
    if cy < H * 0.45:                 # chữ Trung ở nửa trên: dòng Việt có {\\an8} (step_subtitle) → MarginV tính từ mép trên
        margin_v = max(int((cy - em * 0.62) / k), 2)
    else:
        margin_v = max(int((H - (cy + em * 0.62)) / k), 2)    # đáy dòng chữ Việt → nằm giữa vùng chữ Trung
    style = re.sub(r"(FontSize|MarginV|Outline|Shadow|BorderStyle|OutlineColour|BackColour)=[^,]*,?", "",
                   style).rstrip(",")
    style += (f",FontSize={size:.1f},MarginV={margin_v},BorderStyle=1,"
              f"Outline={max(size * (0.14 if meme else 0.09), 1):.1f},"
              f"Shadow={max(size * 0.06, 0.6):.1f},OutlineColour=&H00101010,BackColour=&H96000000")
    if SUB_MATCH_STYLE and r.get("fill"):          # chữ Việt cùng màu chữ / màu viền với phụ đề Trung gốc
        fill, out = r["fill"], outline_for(r["fill"], r.get("outline"))
        style = re.sub(r"(PrimaryColour|OutlineColour)=[^,]*,?", "", style).rstrip(",")
        style += f",PrimaryColour=&H00{fill[4:6]}{fill[2:4]}{fill[0:2]},OutlineColour=&H00{out[4:6]}{out[2:4]}{out[0:2]}"
    if meme and MEME_COVER == "box":              # meme: ô trắng vừa khít từng dòng chữ Trung, chữ Việt đen viền trắng mảnh
        style = re.sub(r"(PrimaryColour|OutlineColour|Outline|Shadow)=[^,]*,?", "", style).rstrip(",")
        style += f",PrimaryColour=&H00101010,OutlineColour=&H00FFFFFF,Outline={max(size * 0.08, 1):.1f},Shadow=0"
        rects = _band_white_rects(wd, cy, line_h, em, sx, W, H, cy < H * 0.45)
        chain = ["[in]" + ",".join(
            "drawbox=x=%d:y=%d:w=%d:h=%d:color=white:t=fill:enable='between(t,%.2f,%.2f)'" % r for r in rects)
            + "[v1]"] if rects else []
    else:
        chain = [_blur_box("in" if i == 0 else f"v{i}", f"v{i + 1}", b["x"], y, b["w"], h, line_h, W, H, b["spans"])
                 for i, b in enumerate(_band_boxes(wd, x, y, w, h, sx, W))]
    if boxes:                                     # chữ meme ở chỗ khác trên hình: làm mờ tất cả trong 1 lượt
        chain.append(_meme_blur(f"v{len(chain)}", f"v{len(chain) + 1}", boxes, W, H))
    return ";".join(chain) + f";[v{len(chain)}]format=yuv420p,subtitles=vi.srt:force_style='{style}'[out]"


def hardsub_spans(wd: Path, pad: float = 0.6, gap: float = 1.0) -> list[tuple[float, float]]:
    """Các khoảng thời gian có chữ Trung trên màn hình (OCR 1 khung/giây → nới thêm `pad` giây mỗi bên,
    khoảng trống < `gap` giây thì nối liền để vùng mờ không nhấp nháy). Trả [] = làm mờ suốt video."""
    p = wd / "hardsub_text.json"
    if not p.exists():
        return []
    out = []
    for t in sorted(read_json(p), key=lambda t: t["start"]):
        a, b = max(t["start"] - pad, 0), t["end"] + pad
        if out and a - out[-1][1] < gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


# ---------------------------------------------------------------- [3] asr
FUNASR_MODELS = {                 # tên ngắn của FunASR → mã model trên ModelScope
    "paraformer-zh": "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
    "fsmn-vad": "iic/speech_fsmn_vad_zh-cn-16k-common-pytorch",
    "ct-punc": "iic/punc_ct-transformer_cn-en-common-vocab471067-large",
    "cam++": "iic/speech_campplus_sv_zh-cn_16k-common",
    "sensevoice": "iic/SenseVoiceSmall",
}


def local_model(name: str) -> str:
    """Model đã có trên máy → trả đường dẫn thư mục (FunASR dùng thẳng, KHÔNG hỏi lại ModelScope).
    FunASR 1.4 mỗi lần nạp đều hỏi server ModelScope "có bản mới không"; hỏi lỗi (mạng, ổ đầy) thì nó
    nuốt lỗi và báo khó hiểu "'paraformer-zh' is not registered". Chưa có trên máy → trả tên để tải."""
    mid = FUNASR_MODELS.get(name, name)
    org, repo = mid.split("/", 1)
    ms = Path(os.environ.get("MODELSCOPE_CACHE", Path.home() / ".cache/modelscope"))
    cands = []
    for root in (ms / "models", ms / "hub" / "models", ms / "hub", ms):
        cands += [root / org / repo, root / f"{org}--{repo}" / "snapshots" / "master"]
        snap = root / f"{org}--{repo}" / "snapshots"
        if snap.is_dir():
            cands += sorted(snap.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    for c in cands:
        if (c / "configuration.json").exists() and (any(c.glob("*.pt")) or any(c.glob("*.bin"))):
            return str(c)
    return name if name in ("paraformer-zh", "fsmn-vad", "ct-punc", "cam++") else mid   # tên FunASR tự hiểu / mã đầy đủ


SINGLE_SPEAKER = False      # --single-speaker: cả video coi là 1 người nói (bỏ kết quả phân tích nhân vật)


def _one_speaker(wd: Path):
    """Dự án đã nhận dạng xong trước đó rồi mới bật "1 người nói": đổi mọi câu về người 0 ở cả bản Trung lẫn
    bản dịch (không gộp câu — giữ nguyên số thứ tự câu để bản dịch, lời đã sửa không bị lệch)."""
    changed = False
    for name in ("segments.zh.json", "segments.vi.json"):
        p = wd / name
        if p.exists():
            segs = read_json(p)
            if any(s.get("spk", 0) != 0 for s in segs):
                for s in segs:
                    s.setdefault("vspk", s.get("spk", 0))      # vẫn nhớ giọng thật để biết ai nói câu nào
                    s["spk"] = 0
                write_json(p, segs)
                changed = True
    if changed:
        print("  Chỉ 1 người nói: gộp mọi câu về cùng 1 người (bỏ kết quả phân tích nhân vật)", flush=True)


def step_asr(wd: Path, force=False):
    print("[3] Nhận dạng tiếng Trung (FunASR)")
    if done(wd, "segments.zh.json", force=force):
        if SINGLE_SPEAKER:
            _one_speaker(wd)
        return
    from funasr import AutoModel
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "audio/vocals.wav",
        "-ac", "1", "-ar", "16000", wd / "audio/vocals_16k.wav"])
    model_paths = {n: local_model(n) for n in ("paraformer-zh", "fsmn-vad", "ct-punc", "cam++")}
    missing = [n for n, p in model_paths.items() if p == n]
    if missing:
        print(f"  Chưa có model {', '.join(missing)} trên máy → tải từ ModelScope (lần đầu ~2GB, mạng chậm có thể mất 10–30 phút).", flush=True)
    else:
        print("  Đang nạp model nhận dạng từ máy (không cần mạng)…", flush=True)
    for n, p in model_paths.items():
        print(f"    {n}: {p}", flush=True)
    t0 = time.time()
    model = AutoModel(model=model_paths["paraformer-zh"], vad_model=model_paths["fsmn-vad"], device=DEVICE, disable_update=True,
                      punc_model=model_paths["ct-punc"], spk_model=model_paths["cam++"], check_latest=False)
    print(f"  Nạp model xong sau {time.time() - t0:.0f}s. Đang nhận dạng trên {DEVICE.upper()}"
          + (" (CPU sẽ chậm hơn GPU nhiều lần)" if DEVICE == "cpu" else "") + "…", flush=True)
    audio_path = str(wd / "audio/vocals_16k.wav")
    try:
        res = model.generate(input=audio_path, batch_size_s=300)
    except RuntimeError as e:
        if not re.search(r"out of memory|cuda.*memory|memory.*alloc", str(e), re.I):
            raise
        # Video dài có thể làm lô 300 giây vượt VRAM. Thử lô nhỏ hơn trước;
        # nếu card vẫn không đủ, giải phóng model GPU và nhận dạng bằng CPU.
        import gc
        try:
            import torch
        except ImportError:
            torch = None
        recovered = False
        for batch_s in (60, 20, 5):
            print(f"  GPU thiếu bộ nhớ; thử lại với lô {batch_s} giây…", flush=True)
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
            try:
                res = model.generate(input=audio_path, batch_size_s=batch_s)
                recovered = True
                break
            except RuntimeError as retry_error:
                if not re.search(r"out of memory|cuda.*memory|memory.*alloc", str(retry_error), re.I):
                    raise
        if not recovered:
            print("  GPU vẫn thiếu bộ nhớ; chuyển nhận dạng sang CPU (có thể chậm hơn)…", flush=True)
            del model
            gc.collect()
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
            model = AutoModel(model=model_paths["paraformer-zh"], vad_model=model_paths["fsmn-vad"], device="cpu",
                              disable_update=True, punc_model=model_paths["ct-punc"], spk_model=model_paths["cam++"],
                              check_latest=False)
            res = model.generate(input=audio_path, batch_size_s=20)
    info = res[0].get("sentence_info") if res else None
    if not info:
        if TEXT_FROM in ("auto", "screen"):      # video không có lời nói → lấy lời từ chữ trên video
            print("  → không nghe thấy lời nói nào" + (" (sẽ thử lấy lời từ chữ trên video)" if TEXT_FROM == "auto" else ""))
            write_json(wd / "segments.zh.json", [])
            write_json(wd / "asr_voices.json", [])
            return
        raise RuntimeError("Không nhận dạng được lời nói nào. Video chỉ có chữ, không có tiếng nói? "
                           "Chọn \"Lấy lời từ: Chữ trên video\" rồi chạy lại.")
    segs = []
    for s in info:
        text = s["text"].strip()
        if not text:
            continue
        st, en = s["start"] / 1000, s["end"] / 1000
        cts = chars_ts_from_funasr(text, s.get("timestamp") or [])
        segs.append({"id": len(segs), "start": round(st, 3), "end": round(en, 3),
                     "spk": 0 if SINGLE_SPEAKER else int(s.get("spk", 0)), "vspk": int(s.get("spk", 0)), "zh": text,
                     "clauses": split_clauses(cts, st, en) if cts else [whole_clause(text, st, en)]})
    merged = merge_segments(segs)
    # giọng nào nói lúc nào (giữ riêng): lời lấy từ chữ trên video vẫn biết câu chữ nào là giọng ai
    write_json(wd / "asr_voices.json", [[s["start"], s["end"], s["vspk"]] for s in segs])
    write_json(wd / "segments.zh.json", merged)
    n_cl = sum(len(s["clauses"]) for s in merged)
    print(f"  → {len(segs)} đoạn, gộp còn {len(merged)} câu, {n_cl} vế")


PUNCT = set("，。！？、；：,.!?;:…")


def whole_clause(text, start, end):
    return {"start": round(start, 3), "end": round(end, 3), "speech_end": round(end, 3), "zh": text}


def chars_ts_from_funasr(text: str, ts_ms: list) -> list[tuple[str, float]]:
    """Ghép từng chữ (không tính dấu câu) với mốc thời gian FunASR trả về. Lệch số lượng → []."""
    chars = [c for c in text if c not in PUNCT and not c.isspace()]
    if not ts_ms or len(chars) != len(ts_ms):
        return []
    out, k = [], 0
    for c in text:
        if c.isspace():
            continue
        if c in PUNCT:
            out.append((c, out[-1][1] if out else ts_ms[0][0] / 1000))
        else:
            out.append((c, ts_ms[k][0] / 1000))
            k += 1
    return out


def split_clauses(chars_ts: list[tuple[str, float]], seg_start: float, seg_end: float,
                  min_dur: float = 1.0) -> list[dict]:
    """Tách câu thành các vế theo dấu câu, mỗi vế có mốc bắt đầu thật (từ timestamp từng chữ).
    Vế ngắn hơn min_dur được gộp vào vế bên cạnh để TTS không bị vụn."""
    cl, cur, cur_st, last_t = [], "", None, seg_start
    for ch, t in chars_ts:
        if ch in PUNCT:
            if cur:
                cl.append({"start": cur_st, "speech_end": last_t + 0.25, "zh": cur + ch})
                cur, cur_st = "", None
            elif cl:
                cl[-1]["zh"] += ch
            continue
        cur_st = t if cur_st is None else cur_st
        cur, last_t = cur + ch, t
    if cur:
        cl.append({"start": cur_st, "speech_end": last_t + 0.25, "zh": cur})
    if not cl:
        return []
    for i, c in enumerate(cl):
        c["start"] = max(c["start"], seg_start)
        c["end"] = cl[i + 1]["start"] if i + 1 < len(cl) else seg_end
        c["speech_end"] = min(c["speech_end"], c["end"])
    merged = []
    for c in cl:
        if merged and not TURN_END.search(merged[-1]["zh"]) and (
                c["end"] - c["start"] < min_dur or merged[-1]["end"] - merged[-1]["start"] < min_dur):
            merged[-1]["zh"] += c["zh"]
            merged[-1]["end"], merged[-1]["speech_end"] = c["end"], c["speech_end"]
        else:
            merged.append(dict(c))
    return [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in c.items()} for c in merged]


TURN_END = re.compile(r"[？！?!]\s*$")          # hỏi / cảm thán xong → câu sau rất hay là người khác đáp


def merge_segments(segs, max_gap=0.8, short=2.0, max_dur=8.0):
    """Gộp các mảnh ngắn bị ASR/VAD cắt giữa câu (vd '今年呢是。' + '武汉大学建校130周年。').
    Không gộp sau câu hỏi / cảm thán, và câu đã có dấu chấm thì chỉ gộp khi gần như liền (≤0.3s):
    hỏi – đáp nhanh của 2 người hay bị nhận nhầm là 1 người, gộp vào sẽ thành 1 dòng phụ đề."""
    out = []
    for s in segs:
        s = dict(s, clauses=list(s.get("clauses") or [whole_clause(s["zh"], s["start"], s["end"])]))
        prev = out[-1] if out else None
        gap = s["start"] - prev["end"] if prev else 0
        if (prev and s["spk"] == prev["spk"] and s.get("vspk") == prev.get("vspk")   # khác giọng: không gộp
                and not TURN_END.search(prev["zh"])
                and gap <= (0.3 if re.search(r"[。.…]\s*$", prev["zh"]) else max_gap)
                and (prev["end"] - prev["start"] < short or s["end"] - s["start"] < short)
                and s["end"] - prev["start"] <= max_dur):
            prev["zh"] = prev["zh"].rstrip("。.") + "，" + s["zh"]
            prev["end"] = s["end"]
            prev["clauses"][-1]["end"] = s["clauses"][0]["start"]
            prev["clauses"] += s["clauses"]
        else:
            out.append(s)
    for i, s in enumerate(out):
        s["id"] = i
    return out


# ---------------------------------------------------------------- [4] translate
def claude_cli() -> str | None:
    """Đường dẫn lệnh `claude` (Claude Code) nếu đã cài."""
    found = shutil.which("claude")
    if found:
        return found
    for cand in [Path.home() / ".local/bin/claude.exe", Path.home() / ".local/bin/claude"]:
        if cand.exists():
            return str(cand)
    return None


_CC_LEAN = {"ok": True}       # bản Claude Code cũ không hiểu các tuỳ chọn gọn nhẹ → tự tắt, gọi kiểu cũ
_CC_DIR = None


def _llm_claude_code(prompt: str, model: str | None = None) -> str:
    """Dịch bằng gói Claude Pro/Max qua Claude Code (`claude -p`), không cần API key.
    Tính vào hạn mức của gói (giới hạn theo 5 giờ và theo tuần).
    Gọi kiểu gọn nhẹ: không cấp công cụ (chỉ cần trả lời chữ), bỏ qua MCP, không lưu phiên, chạy trong
    thư mục trống (khỏi đọc CLAUDE.md / code của app) → khởi động nhanh hơn mỗi lần gọi."""
    global _CC_DIR
    if _CC_DIR is None:
        _CC_DIR = paths.ROOT / "cache" / "claude_empty"
        _CC_DIR.mkdir(parents=True, exist_ok=True)
    exe = claude_cli()
    if not exe:
        raise RuntimeError("Chưa cài Claude Code. Cài ở mục Thành phần rồi đăng nhập bằng tài khoản Claude.")
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)                      # có các biến này thì Claude Code dùng API (tính tiền) thay vì gói Pro
    cmd = [exe, "-p", "--output-format", "text"]
    model = model or os.getenv("LLM_MODEL")
    if model:
        cmd += ["--model", model]
    lean = ["--tools", "", "--strict-mcp-config", "--no-session-persistence"]

    def go(extra):
        return subprocess.run(cmd + extra, input=prompt, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, timeout=900, cwd=_CC_DIR)
    r = go(lean if _CC_LEAN["ok"] else [])
    if _CC_LEAN["ok"] and r.returncode != 0 and re.search(r"unknown option|unknown argument|unrecognized",
                                                          (r.stderr or "") + (r.stdout or ""), re.I):
        _CC_LEAN["ok"] = False
        print("  · Claude Code bản cũ: không dùng được chế độ gọn nhẹ → gọi kiểu thường", flush=True)
        r = go([])
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        msg = "\n".join(x for x in (r.stderr or "", out) if x).strip()[-800:]
        if re.search(r"/login|not logged in|invalid api key|please run", msg, re.I):
            raise RuntimeError(f"Claude Code chưa đăng nhập. Mở PowerShell, gõ: claude  rồi /login. Chi tiết: {msg}")
        if _claude_limit_error(msg):
            raise RuntimeError("Đã hết hạn mức Claude Code (có thể là giới hạn tuần).")
        raise RuntimeError(f"Claude Code lỗi: {msg}")
    return out


def codex_cli() -> str | None:
    """Lệnh `codex` (Codex CLI của OpenAI, đăng nhập bằng tài khoản ChatGPT — gói Go cũng dùng được)."""
    found = shutil.which("codex") or shutil.which("codex.cmd")
    if found:
        return found
    for cand in [Path(os.environ.get("APPDATA", "")) / "npm/codex.cmd", Path.home() / ".local/bin/codex"]:
        if cand.exists():
            return str(cand)
    return None


def _llm_codex(prompt: str) -> str:
    """Gọi ChatGPT qua Codex CLI (`codex exec`), không cần API key. Chỉ đọc, không cho sửa file."""
    exe = codex_cli()
    if not exe:
        raise RuntimeError("Chưa cài Codex CLI (mục Thành phần) — cần để dùng ChatGPT Go.")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out_f = Path(tmp) / "out.txt"
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never",
               "-o", str(out_f), "-"]
        if os.getenv("CODEX_MODEL"):
            cmd[2:2] = ["-m", os.environ["CODEX_MODEL"]]
        limit = int(os.getenv("CODEX_TIMEOUT") or "900")
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=limit, cwd=tmp)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"ChatGPT (Codex) không trả lời sau {max(limit // 60, 1)} phút") from None
        out = out_f.read_text(encoding="utf-8").strip() if out_f.exists() else ""
    if r.returncode != 0 or not out:
        msg = (r.stderr or r.stdout or "").strip()[-400:]
        if re.search(r"login|not logged|unauthori[sz]ed|401", msg, re.I):
            raise RuntimeError(f"Codex chưa đăng nhập ChatGPT. Mở PowerShell gõ: codex login. Chi tiết: {msg}")
        if re.search(r"usage limit|rate limit|limit reached|\b429\b|you['’]?ve hit", msg, re.I):
            raise RuntimeError("Hết hạn mức ChatGPT/Codex lúc này.")
        raise RuntimeError(f"Codex lỗi: {msg}")
    return out


def _call(provider: str, prompt: str) -> str:
    if provider == "codex":
        return _llm_codex(prompt)
    if provider == "claude_code":
        return _llm_claude_code(prompt)
    if provider == "ollama":
        import requests
        r = requests.post(os.getenv("OLLAMA_URL", "http://localhost:11434") + "/api/chat", timeout=600, json={
            "model": os.getenv("OLLAMA_MODEL", "qwen2.5:14b"), "stream": False,
            "options": {"temperature": 0.3, "num_ctx": 16384},
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["message"]["content"]
    if provider == "openai":
        from openai import OpenAI
        r = OpenAI().chat.completions.create(
            model=os.getenv("LLM_MODEL", "gpt-5.5"),
            messages=[{"role": "user", "content": prompt}])
        return r.choices[0].message.content
    import anthropic
    r = anthropic.Anthropic().messages.create(
        model=os.getenv("LLM_MODEL", "claude-sonnet-5-5"), max_tokens=8000,
        messages=[{"role": "user", "content": prompt}])
    return r.content[0].text


def _claude_limit_error(message: str) -> bool:
    """Nhận diện cả thông báo giới hạn tuần của Claude Code và các biến thể rate limit."""
    return bool(re.search(
        r"usage limit|rate limit|limit reached|weekly.{0,40}limit|limit.{0,40}weekly|"
        r"you['’]?ve hit.{0,40}limit|limit.{0,80}resets?\s+(?:at|in|on)\b|hết hạn mức|giới hạn tuần|"
        r"đã hết.{0,20}hạn mức",
        message, re.I))


LLM_FAST_MODEL = os.getenv("LLM_FAST_MODEL", "")   # vd haiku: viết lại câu cho vừa thời gian nhanh hơn (mặc định tắt: câu này là lời lồng tiếng cuối)


def _codex_limit_error(message: str) -> bool:
    return bool(re.search(r"hết hạn mức chatgpt|usage limit|rate limit|limit reached|\b429\b|you['’]?ve hit", message, re.I))


def _codex_after_claude_limit(prompt: str) -> str:
    print("  ! Claude Code hết hạn mức — chuyển yêu cầu này sang Codex/ChatGPT.", flush=True)
    try:
        return _logged_call("codex", prompt)
    except Exception as fallback_error:  # noqa: BLE001
        raise RuntimeError(
            f"Claude Code đã hết hạn mức; chuyển sang ChatGPT/Codex nhưng cũng thất bại: {fallback_error}"
        ) from fallback_error


def llm(prompt: str, kind: str = "main") -> str:
    """kind="main": việc quan trọng (thuật ngữ, dịch, soát, đồng bộ) → LLM_PROVIDER (mặc định codex = ChatGPT).
    kind="light": việc phụ (tiêu đề, mô tả, hashtag, chấm điểm) → LLM_LIGHT_PROVIDER (trống = dùng AI chính),
    kind="fast": việc đơn giản → AI chính nhưng model nhanh (LLM_FAST_MODEL, chỉ áp dụng cho Claude Code).
    lỗi hoặc hết hạn mức thì tự chuyển nhà cung cấp dự phòng nếu có."""
    main = os.getenv("LLM_PROVIDER", "anthropic")
    if kind == "fast" and main == "claude_code" and LLM_FAST_MODEL:
        try:
            return _logged_call(main, prompt, model=LLM_FAST_MODEL)
        except Exception as e:  # noqa: BLE001
            if _claude_limit_error(str(e)):
                return _codex_after_claude_limit(prompt)
            print(f"  ! Model nhanh ({LLM_FAST_MODEL}) lỗi: {str(e)[:160]} — dùng model thường", flush=True)
    light = os.getenv("LLM_LIGHT_PROVIDER", "")
    if kind == "light" and light and light != main:
        try:
            return _logged_call(light, prompt)
        except Exception as e:  # noqa: BLE001
            print(f"  ! AI phụ ({light}) lỗi: {e} — chuyển sang AI chính ({main})", flush=True)
    try:
        return _logged_call(main, prompt)
    except Exception as e:  # noqa: BLE001
        if main == "claude_code" and _claude_limit_error(str(e)):
            return _codex_after_claude_limit(prompt)
        if main == "codex" and _codex_limit_error(str(e)) and claude_cli() and os.getenv("LLM_FALLBACK", "1") != "0":
            print("  ! ChatGPT hết hạn mức — chuyển yêu cầu này sang Claude Code.", flush=True)
            return _logged_call("claude_code", prompt)
        raise


def _logged_call(provider: str, prompt: str, model: str | None = None) -> str:
    """Ghi nhật ký mỗi lần gọi AI: nhà cung cấp, độ dài, thời gian — để biết bước nào chậm / lỗi vì AI."""
    t0 = time.time()
    try:
        out = _llm_claude_code(prompt, model) if model and provider == "claude_code" else _call(provider, prompt)
    except Exception as e:
        print(f"  · AI {provider}: LỖI sau {time.time() - t0:.0f}s — {type(e).__name__}: {str(e)[:300]}", flush=True)
        raise
    print(f"  · AI {provider}{'/' + model if model else ''}: gửi {len(prompt)} ký tự, nhận {len(out)} ký tự, {time.time() - t0:.0f}s", flush=True)
    return out


def _json_values(text: str) -> list:
    """Mọi giá trị JSON (mảng / object) nằm trong câu trả lời của AI, theo thứ tự.
    AI hay viết thêm lời giải thích, khối ```json, hoặc trả 2 mảng liền nhau → không lấy "từ [ đầu tới ] cuối"
    (gộp cả phần thừa → JSONDecodeError "Extra data") mà đọc từng giá trị trọn vẹn một."""
    dec, out, i = json.JSONDecoder(), [], 0
    while True:
        m = re.compile(r"[\[{]").search(text, i)
        if not m:
            return out
        try:
            val, end = dec.raw_decode(text, m.start())
        except ValueError:
            i = m.start() + 1                     # dấu [ / { nằm trong lời giải thích → dò tiếp
            continue
        out.append(val)
        i = end


def parse_json_array(text: str) -> list:
    """Mảng JSON trong câu trả lời. Nhiều mảng (vd AI trả bản dịch rồi trả thêm bản sửa) → nối lại theo thứ tự,
    mục sau cùng id ghi đè mục trước khi gom. Object bọc mảng ({"items": [...]}) cũng nhận."""
    vals = _json_values(text)
    lists = [v for v in vals if isinstance(v, list)]
    lists += [x for v in vals if isinstance(v, dict) for x in v.values() if isinstance(x, list)] if not lists else []
    rows = [x for lst in lists for x in lst if isinstance(x, dict)]
    if rows or any(isinstance(v, list) for v in vals):
        return rows
    raise ValueError("AI không trả mảng JSON:\n" + text[:500])


def parse_json_object(text: str) -> dict:
    objs = [v for v in _json_values(text) if isinstance(v, dict)]
    if not objs:
        raise ValueError("AI không trả object JSON:\n" + text[:500])
    return max(objs, key=lambda o: len(json.dumps(o, ensure_ascii=False)))   # object chính = object lớn nhất


def ask_json_array(prompt: str, kind: str = "main") -> list:
    """Gọi AI, lấy mảng JSON; trả sai định dạng → hỏi lại 1 lần, nhắc chỉ trả đúng 1 mảng JSON."""
    text = llm(prompt, kind=kind)
    try:
        return parse_json_array(text)
    except ValueError:
        print("  ! AI trả sai định dạng JSON → hỏi lại 1 lần", flush=True)
    return parse_json_array(llm(prompt + "\n\nQUAN TRỌNG: chỉ trả về ĐÚNG 1 mảng JSON hợp lệ, "
                                         "không giải thích, không markdown.", kind=kind))


def max_chars(s: dict) -> int:
    """(Giữ cho tương thích) giới hạn ký tự cho cả câu theo tốc độ mặc định."""
    return max(6, int((s["end"] - s["start"]) * VI_CHARS_PER_SEC))


# ---------------------------------------------------------------- [3c] prosody (ngữ điệu)
def analyze_audio(x: np.ndarray, sr: int) -> dict:
    """Âm lượng (dB), cao độ trung vị (Hz) và độ biến thiên cao độ (semitone) của 1 đoạn giọng."""
    rms = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
    out = {"db": round(20 * np.log10(rms), 2), "f0": None, "f0_range": None}
    try:
        import parselmouth
        f0 = parselmouth.Sound(x.astype(np.float64), sr).to_pitch(time_step=0.01, pitch_floor=65,
                                                                  pitch_ceiling=500).selected_array["frequency"]
        f0 = f0[f0 > 0]
        if len(f0) > 10:
            st = 12 * np.log2(f0 / np.median(f0))
            out["f0"] = round(float(np.median(f0)), 1)
            out["f0_range"] = round(float(np.percentile(st, 90) - np.percentile(st, 10)), 2)
    except ImportError:
        pass
    return out


_EMO = {"HAPPY", "SAD", "ANGRY", "NEUTRAL", "FEARFUL", "DISGUSTED", "SURPRISED"}
_EVT = {"Laughter", "Applause", "Cry", "BGM", "Cough", "Sneeze"}


def _sensevoice():
    """Nạp SenseVoice 1 lần. Nạp hỏng (thiếu model, mạng chặn ModelScope…) thì NHỚ là hỏng → không thử lại
    cho từng câu (trước đây mỗi câu thử tải lại → bước ngữ điệu mất hơn 10 phút)."""
    global _SV
    if "_SV" not in globals():
        t0 = time.time()
        try:
            from funasr import AutoModel
            _SV = AutoModel(model=local_model("sensevoice"), device=DEVICE, disable_update=True, check_latest=False)
        except Exception as e:  # noqa: BLE001
            _SV = None
            print(f"  ! Không nạp được SenseVoice ({type(e).__name__}: {str(e)[:160]}) sau {time.time() - t0:.0f}s"
                  " → bỏ qua nhận cảm xúc, video vẫn chạy tiếp", flush=True)
    return _SV


def _tags(text: str) -> tuple[str, str]:
    tags = re.findall(r"<\|([A-Za-z_]+)\|>", text)
    return next((t for t in tags if t in _EMO), ""), next((t for t in tags if t in _EVT), "")


def detect_emotion(wav: Path) -> tuple[str, str]:
    """Nhãn cảm xúc + sự kiện âm thanh từ SenseVoice (FunASR). Trả ('', '') nếu không dùng được."""
    sv = _sensevoice()
    if sv is None:
        return "", ""
    try:
        return _tags(sv.generate(input=str(wav), language="zh", use_itn=False)[0]["text"])
    except Exception:  # noqa: BLE001
        return "", ""


def detect_emotions(wavs: list[Path]) -> list[tuple[str, str]]:
    """Nhận cảm xúc cho nhiều đoạn trong 1 lần gọi SenseVoice (nhanh hơn gọi từng đoạn)."""
    sv = _sensevoice()
    if sv is None:
        return [("", "")] * len(wavs)
    t0 = time.time()
    try:
        res = sv.generate(input=[str(w) for w in wavs], language="zh", use_itn=False, batch_size=16)
        if len(res) == len(wavs):
            print(f"  cảm xúc: {len(wavs)} câu trong {time.time() - t0:.0f}s", flush=True)
            return [_tags(r["text"]) for r in res]
    except Exception as e:  # noqa: BLE001
        print(f"  ! SenseVoice chạy cả lô lỗi ({str(e)[:120]}) → chạy từng câu", flush=True)
    return [detect_emotion(w) for w in wavs]          # model đã nạp → từng câu vẫn nhanh


PITCH_FOLLOW = float(os.getenv("PITCH_FOLLOW", "0.4"))   # chỉ theo 40% độ cao/thấp của câu gốc → giọng giữ đồng nhất
PITCH_MAX = 1.5                                           # tối đa ±1.5 nửa cung, quá mức này nghe như đổi người
RATE_FOLLOW = 0.6


def _pitch_shift(f: dict, m_f0: float) -> float:
    """Độ lệch cao độ của câu so với giọng thường của người đó, đã giảm nhẹ.
    Bỏ qua khi phép đo không đáng tin: lẫn nhạc/tiếng cười, hoặc lệch quá xa (đo nhầm quãng 8)."""
    if not f.get("f0") or not m_f0:
        return 0.0
    if f.get("event") and f["event"] not in ("Speech", ""):
        return 0.0
    ratio = f["f0"] / m_f0
    if not 0.7 < ratio < 1.45:
        return 0.0
    return round(float(np.clip(12 * np.log2(ratio) * PITCH_FOLLOW, -PITCH_MAX, PITCH_MAX)), 1)


def step_prosody(wd: Path, force=False, emotion=True):
    """Đo ngữ điệu từng câu gốc so với mức trung bình của chính người nói đó → prosody.json.
    Chỉ chuyển đặc trưng tổng thể (nhanh/chậm, to/nhỏ, cao/trầm, cảm xúc) — KHÔNG chép đường cao độ,
    vì tiếng Trung và tiếng Việt đều có thanh điệu, chép contour sẽ làm sai dấu tiếng Việt."""
    print("[3c] Phân tích ngữ điệu câu gốc")
    if done(wd, "prosody.json", force=force):
        return
    if screen_mode(wd):
        print("  bỏ qua — lời lấy từ chữ trên video, không có giọng gốc để đo")
        write_json(wd / "prosody.json", {})
        return
    segs = read_json(wd / "segments.zh.json")
    x, sr = sf.read(wd / "audio/vocals.wav", dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    (wd / "tts").mkdir(exist_ok=True)
    feats, t0 = {}, time.time()
    segs = [s for s in segs if not s.get("overlay_text") and not s.get("ocr_fill")]
    for n_, s in enumerate(segs):
        progress(0.7 * n_ / max(len(segs), 1))
        clip = x[int(s["start"] * sr):int(s["end"] * sr)]
        f = analyze_audio(clip, sr)
        f["rate"] = len(HAN.findall(s["zh"])) / max(s["end"] - s["start"], 0.3)   # âm tiết / giây
        if emotion:
            tmp = wd / f"tts/emo_{s['id']:04}.wav"
            sf.write(tmp, clip, sr)
            f["_emo_wav"] = tmp
        feats[s["id"]] = f
    print(f"  đo cao độ / âm lượng: {len(segs)} câu trong {time.time() - t0:.0f}s", flush=True)
    if emotion and feats:
        ids = list(feats)
        for i, (emo, ev) in zip(ids, detect_emotions([feats[i].pop("_emo_wav") for i in ids])):
            feats[i]["emotion"], feats[i]["event"] = emo, ev
    # so với mức trung vị của từng người nói
    out = {}
    for spk in {s["spk"] for s in segs}:
        ids = [s["id"] for s in segs if s["spk"] == spk]
        med = lambda k: float(np.median([feats[i][k] for i in ids if feats[i].get(k) is not None] or [0]))
        m_rate, m_db, m_f0 = med("rate"), med("db"), med("f0")
        for i in ids:
            f = feats[i]
            out[i] = {
                "rate_pct": int(np.clip((f["rate"] / m_rate - 1) * 100 * RATE_FOLLOW, -10, 12)) if m_rate else 0,
                "gain_db": round(float(np.clip(f["db"] - m_db, -4, 4)), 1),
                "pitch_st": _pitch_shift(f, m_f0),
                "emotion": f.get("emotion", ""), "event": f.get("event", ""),
                "raw": f,
            }
    write_json(wd / "prosody.json", {str(k): v for k, v in sorted(out.items())})
    emo = [v["emotion"] for v in out.values() if v["emotion"] and v["emotion"] != "NEUTRAL"]
    print(f"  → {len(out)} câu; cảm xúc khác trung tính: {len(emo)} ({', '.join(sorted(set(emo))) or '-'})")


def load_prosody(wd: Path) -> dict:
    p = wd / "prosody.json"
    return {int(k): v for k, v in read_json(p).items()} if p.exists() else {}


# ---------------------------------------------------------------- [3b] terms
def _ask_terms(wd: Path) -> tuple[dict, dict]:
    """AI đọc toàn bộ transcript 1 lần → (thuật ngữ, bộ quy ước: tóm tắt / giọng điệu / ai là ai / xưng hô)."""
    segs = read_json(wd / "segments.zh.json")
    attach_ocr(wd, segs)
    transcript = "\n".join(f"[spk{s['spk']}] {s['zh']}" + (f"   (phụ đề gốc: {s['ocr']})" if s.get("ocr") else "")
                           for s in segs)[:30000]
    text = llm(prompts.render("terms", WD, transcript=transcript))
    try:
        obj = parse_json_object(text)
        items = obj.get("terms") or []
    except (ValueError, json.JSONDecodeError):      # prompt cũ chỉ trả danh sách thuật ngữ
        obj, items = {}, parse_json_array(text)
    terms = {t["zh"]: t["vi"] for t in items if isinstance(t, dict) and t.get("zh") and t.get("vi")}
    sheet = {k: obj[k] for k in ("summary", "tone", "speakers", "address") if obj.get(k)}
    return terms, sheet


def _print_sheet(sheet: dict):
    for a in sheet.get("address", []):
        print(f"    {prompts.who_label(a.get('from'))} → {prompts.who_label(a.get('to'), True)}: "
              f"xưng \"{a.get('self', '')}\", gọi \"{a.get('other', '')}\"")


def voice_of(s: dict):
    """Giọng thật của câu (máy nghe): vspk nếu có, không thì spk (dự án cũ); None = không biết."""
    return s.get("vspk", s.get("spk"))


def need_roles(wd: Path, segs: list) -> bool:
    """Có cần AI chốt ai nói câu nào / nói với ai không: mọi video có lời thoại (từ 3 câu). Không tin "máy chỉ nghe
    ra 1 giọng" (nhạc nền, giọng giống nhau → máy gộp cả 5 người thành 1). Chỉ bỏ với video meme chữ chú thích."""
    segs = [s for s in segs if not s.get("overlay_text")]
    if len(segs) < 3 or (meme_mode(wd) and not dialogue_video(wd)):
        return False
    return True              # máy chỉ nghe ra 1 giọng KHÔNG có nghĩa là 1 người nói (hay gộp nhầm) → vẫn hỏi AI


def speakers_unknown(segs: list) -> bool:
    """Máy không biết ai nói câu nào (mọi câu 1 spk, không có giọng thật vspk)."""
    return len(segs) >= 4 and len({s.get("spk", 0) for s in segs}) <= 1 and not any("vspk" in s for s in segs)


_HV: dict = {}


def hv_readings(ch: str) -> list[str]:
    """Các âm Hán Việt của 1 chữ Hán (data/hanviet.json, có cả giản thể)."""
    if not _HV:
        p = paths.PKG / "data" / "hanviet.json"
        _HV.update(read_json(p) if p.exists() else {"_": []})
    return _HV.get(ch, [])


def _plain(w: str) -> str:
    import unicodedata
    w = w.lower().replace("đ", "d")
    return "".join(c for c in unicodedata.normalize("NFD", w) if not unicodedata.combining(c))


# cách viết tên quen dùng khác âm trong từ điển (周星驰 → Châu Tinh Trì) — coi là đúng, không sửa
HV_VARIANTS = {"周": {"châu"}, "邹": {"trâu"}, "刘": {"lưu"}, "吴": {"ngô"}, "姚": {"diêu", "dao"}}


def _hv_same(w: str, r: str) -> bool:
    """Cùng 1 âm, chỉ khác chỗ đặt dấu / i-y (Vỹ = Vĩ, Hoà = Hòa)."""
    import unicodedata
    def key(x):
        x = unicodedata.normalize("NFD", x.lower())
        marks = "".join(sorted(c for c in x if unicodedata.combining(c)))
        base = "".join(c for c in x if not unicodedata.combining(c)).replace("y", "i")
        return base, marks
    return key(w) == key(r)


def fix_hanviet(zh: str, vi: str) -> tuple[str, list]:
    """Tên riêng AI phiên âm sai Hán Việt (土总 → "sếp Tô") → sửa theo âm thật của chữ (→ "sếp Thổ").
    Chỉ đụng chữ viết HOA không phải âm của chữ Hán nào trong `zh`, mà rất gần (cùng chữ đầu, giống ≥ 70%) 1 âm
    của 1 chữ trong `zh` chưa được dùng. Trả (câu đã sửa, [(sai, đúng, chữ Hán)])."""
    import difflib
    chars = [c for c in zh if HAN.match(c)]
    reads = {c: hv_readings(c) for c in chars}
    allr = [r for c, rs in reads.items() for r in list(rs) + sorted(HV_VARIANTS.get(c, ()))]
    words = re.findall(r"\w+", vi)
    used = {w.lower() for w in words}
    name_like = bool(words) and all(w[:1].isupper() for w in words)   # cả cụm viết hoa = tên ("Vương Nhị Cẩu")
    fixes = []
    for i, w in enumerate(words):
        if not w[:1].isupper() or len(w) > 7 or (i == 0 and not name_like):
            continue                                 # chữ đầu câu viết hoa ("Thôi được") không phải tên
        if any(_hv_same(w, r) for r in allr):
            continue
        best = None
        for c, rs in reads.items():
            for r in rs:
                if r in used or _plain(r)[:1] != _plain(w)[:1]:
                    continue
                sc = difflib.SequenceMatcher(None, _plain(w), _plain(r)).ratio()
                if sc >= 0.7 and (best is None or sc > best[0]):
                    best = (sc, r, c)
        if best:
            right = best[1][:1].upper() + best[1][1:]
            vi = re.sub(rf"(?<!\w){re.escape(w)}(?!\w)", right, vi)
            used.add(best[1])
            fixes.append((w, right, best[2]))
    return vi, fixes


def fix_name_terms(terms: dict) -> list:
    """Soát tên riêng trong bảng thuật ngữ theo âm Hán Việt; trả các chỗ đã sửa [(sai, đúng, chữ Hán)]."""
    out = []
    for zh, vi in list(terms.items()):
        if isinstance(vi, str) and HAN.search(zh):
            new, fx = fix_hanviet(zh, vi)
            if fx:
                terms[zh] = new
                out += fx
    return out


def apply_name_fixes(text: str, fixes: list, zh: str | None = None) -> str:
    """Thay tên sai bằng tên đúng (cả từ); có `zh` thì chỉ thay khi câu gốc có đúng chữ Hán đó."""
    for wrong, right, ch in fixes or []:
        if zh is None or ch in zh:
            text = re.sub(rf"(?<!\w){re.escape(wrong)}(?!\w)", right, text)
    return text


def ask_roles(wd: Path, segs: list, sheet: dict, terms: dict | None = None) -> dict:
    """AI đọc cả bài → đặt tên nhân vật, đoán ai nói / nói với ai từng câu, xưng hô từng cặp nhân vật.
    Ghi vào sheet: characters, address (theo tên), lines {id: {who, to}}. Hỏng thì giữ sheet cũ."""
    one_voice = len({voice_of(s) for s in segs if voice_of(s) is not None}) <= 1   # 1 giọng = máy không tách được
    lab = lambda s: "?" if voice_of(s) is None or one_voice or ("vspk" not in s and speakers_unknown(segs)) \
        else chr(65 + int(voice_of(s)) % 26)   # noqa: E731
    transcript = "\n".join(f"[{s['id']}] (giọng {lab(s)}) {s.get('ocr') or s['zh']}"
                           for s in segs if not s.get("overlay_text"))[:30000]
    names = [f"{k} = {v}" for k, v in (terms or {}).items() if isinstance(v, str) and HAN.search(k)][:60]
    if names:                                       # tên nhân vật đặt theo đúng bảng tên riêng (Hán Việt) đã chốt
        transcript = ("Tên riêng / danh xưng đã chốt, đặt tên nhân vật đúng cách viết này: " + "; ".join(names)
                      + "\n\n" + transcript)
    try:
        obj = parse_json_object(llm(prompts.render("roles", WD, transcript=transcript,
                                                        summary=sheet.get("summary") or "(chưa có)")))
    except Exception as e:  # noqa: BLE001
        print(f"  ! không đoán được ai nói câu nào ({str(e)[:160]}) — dịch theo xưng hô chung")
        return sheet
    ids = {s["id"] for s in segs}
    lines = {}
    for ln in obj.get("lines") or []:
        try:
            i = int(ln["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if i in ids and ln.get("who"):
            lines[str(i)] = {"who": str(ln["who"]).strip(), "to": str(ln.get("to") or "khán giả").strip()}
    chars = [{"name": str(c["name"]).strip(), "who": str(c.get("who", "")).strip()}
             for c in obj.get("characters") or [] if isinstance(c, dict) and c.get("name")]
    addr = [{k: str(a.get(k, "")).strip() for k in ("from", "to", "self", "other")}
            for a in obj.get("address") or [] if isinstance(a, dict) and a.get("from")]
    if not lines or not chars:
        print("  ! AI không trả được ai nói câu nào — dịch theo xưng hô chung")
        return sheet
    fx = sheet.get("name_fixes") or []
    if fx:                                          # AI vẫn viết tên sai kiểu cũ → sửa theo bảng tên đã soát
        for c in chars:
            c["name"], c["who"] = apply_name_fixes(c["name"], fx), apply_name_fixes(c["who"], fx)
        for a in addr:
            a["from"], a["to"] = apply_name_fixes(a["from"], fx), apply_name_fixes(a["to"], fx)
        for v in lines.values():
            v["who"], v["to"] = apply_name_fixes(v["who"], fx), apply_name_fixes(v["to"], fx)
    out = {k: v for k, v in sheet.items() if k not in ("speakers", "address")}
    out.update(characters=chars, address=addr, lines=lines)
    print(f"  AI chốt ai nói câu nào, nói với ai: {len(chars)} nhân vật, {len(addr)} cặp xưng hô, "
          f"{len(lines)}/{len(segs)} câu")
    for c in chars:
        print(f"    {c['name']}: {c['who']}")
    _print_sheet(out)
    return out


def step_terms(wd: Path, user_glossary: dict, force=False):
    """AI đọc toàn bộ transcript → terms.json (tên riêng, thuật ngữ) + sheet.json (bộ quy ước xưng hô).
    Sửa tay được cả 2 file rồi chạy lại bước dịch."""
    print("[3b] Bộ quy ước xưng hô + thuật ngữ, tên riêng")
    if done(wd, "terms.json", force=force):
        return
    terms, sheet = _ask_terms(wd)
    fixes = fix_name_terms(terms)                     # tên riêng phiên âm sai Hán Việt → sửa theo âm thật của chữ
    if fixes:
        print("  sửa tên riêng theo âm Hán Việt: " + ", ".join(f"{a} → {b} ({c})" for a, b, c in fixes))
        sheet["name_fixes"] = [list(f) for f in fixes]
        for k in ("summary", "tone"):
            if isinstance(sheet.get(k), str):
                sheet[k] = apply_name_fixes(sheet[k], fixes)
        for sp in sheet.get("speakers") or []:
            if isinstance(sp, dict):
                for k, v in sp.items():
                    if isinstance(v, str):
                        sp[k] = apply_name_fixes(v, fixes)
    terms.update(user_glossary)                       # glossary bạn tự nhập luôn ưu tiên hơn
    segs = read_json(wd / "segments.zh.json")
    if need_roles(wd, segs):
        attach_ocr(wd, segs)
        sheet = ask_roles(wd, segs, sheet, terms)
        sheet.setdefault("roles_tried", True)
    write_json(wd / "sheet.json", sheet)
    write_json(wd / "terms.json", terms)
    print(f"  → {len(terms)} thuật ngữ; {len(sheet.get('characters') or sheet.get('speakers') or [])} người nói, "
          f"{len(sheet.get('address', []))} cặp xưng hô (sửa tay sheet.json / terms.json rồi dịch lại)")
    _print_sheet(sheet)


def ensure_sheet(wd: Path):
    """Dự án làm từ bản cũ (có terms.json nhưng chưa có sheet.json) → hỏi AI lấy bộ quy ước, GIỮ terms.json cũ."""
    if (wd / "sheet.json").exists():
        return
    print("  dự án cũ chưa có bộ quy ước xưng hô → tạo thêm (giữ nguyên bảng thuật ngữ đang có)")
    try:
        _, sheet = _ask_terms(wd)
    except Exception as e:  # noqa: BLE001
        print(f"  ! không tạo được bộ quy ước ({str(e)[:160]}) — dịch không có nó")
        return
    write_json(wd / "sheet.json", sheet)
    _print_sheet(sheet)


def load_sheet(wd: Path) -> str:
    """Bộ quy ước (sheet.json) dạng chữ để chèn vào prompt."""
    p = wd / "sheet.json"
    return prompts.sheet_text(read_json(p) if p.exists() else {})


# ---------------------------------------------------------------- [4] translate (2 lượt, theo từng vế)
def calibrate_cps(wd: Path) -> float:
    """Đo tốc độ đọc thật (ký tự/giây) của giọng TTS đang dùng → dùng để tính độ dài bản dịch cho vừa."""
    p = wd / "tts_cps.json"
    if p.exists():
        return read_json(p)["cps"]
    text = "Hôm nay chúng tôi rất vui được gặp lại tất cả các bạn ở đây, xin cảm ơn mọi người đã đến tham dự."
    try:
        (wd / "tts").mkdir(exist_ok=True)
        tmp = wd / "tts/_calib.mp3"
        spk0 = resolve_spk(wd, read_json(wd / "segments.zh.json")[0]["spk"])
        synth(wd, text, spk0, tmp)
        cps = round(len(text) / duration(tmp), 1)
    except Exception as e:
        print(f"  (không đo được tốc độ TTS: {e} — dùng mặc định {VI_CHARS_PER_SEC})")
        cps = VI_CHARS_PER_SEC
    write_json(p, {"cps": cps})
    print(f"  tốc độ giọng TTS: {cps} ký tự/giây")
    return cps


def clause_len(c: dict, cps: float) -> list[int]:
    """[min, max] số ký tự cho 1 vế: đọc lấp ~60-100% thời gian người gốc nói vế đó (phần thiếu do giãn tốc độ bù)."""
    t = max(c["speech_end"] - c["start"], 0.4)
    return [max(3, int(t * cps * 0.6)), max(6, int(t * cps * 1.0))]


def seg_clauses(s: dict) -> list[dict]:
    return s.get("clauses") or [whole_clause(s["zh"], s["start"], s["end"])]


def sent_len(cl: list[dict], cps: float) -> list[int]:
    """[min, max] số ký tự cho CẢ CÂU (tổng các vế) — các vế được co giãn qua lại với nhau."""
    lens = [clause_len(c, cps) for c in cl]
    return [sum(lo for lo, _ in lens), sum(hi for _, hi in lens)]


def _items(segs, cps, prosody=None, parts=None):
    out = []
    for s in segs:
        cl = seg_clauses(s)
        it = {"id": s["id"], "spk": s["spk"], "parts_zh": [c["zh"] for c in cl],
              "parts_sec": [round(max(c["speech_end"] - c["start"], 0.4), 1) for c in cl],
              "len": sent_len(cl, cps)}
        if s.get("ocr"):
            it["zh_ocr"] = s["ocr"]
        if s.get("who"):
            it["who"], it["to"] = s["who"], s.get("to") or "khán giả"
        emo = (prosody or {}).get(s["id"], {}).get("emotion")
        if emo:
            it["emotion"] = emo
        if parts is not None:
            it["parts_vi"] = parts.get(s["id"], [])
        out.append(it)
    return out


def _collect(rows, segs_by_id: dict, out: dict):
    """rows: mảng đã đọc (hoặc câu trả lời thô của AI). Bỏ qua mục hỏng thay vì làm dừng cả bước."""
    for t in (parse_json_array(rows) if isinstance(rows, str) else rows):
        try:
            sid = int(t["id"])
        except (KeyError, TypeError, ValueError):
            continue
        parts = t.get("parts", [])
        parts = [parts] if isinstance(parts, str) else parts if isinstance(parts, list) else []
        parts = [str(p).strip() for p in parts if p is not None and str(p).strip()]
        if sid in segs_by_id and parts:
            out[sid] = parts


LLM_PARALLEL = int(os.getenv("LLM_PARALLEL", "3"))   # số lượt gọi AI cùng lúc khi soát video dài nhiều đoạn (Pro chịu được 2-3)


TRANSLATE_WHOLE = int(os.getenv("TRANSLATE_WHOLE", "80"))   # ≤ số câu này: dịch/soát cả bài trong 1 lượt gọi AI
TRANSLATE_CHUNK = int(os.getenv("TRANSLATE_CHUNK", "50"))   # video dài hơn: chia đoạn cỡ này, dịch nối tiếp
CONTEXT_LINES = 10                                          # số câu đã dịch ngay trước, gửi kèm làm ngữ cảnh


def _chunks(n: int) -> list[tuple[int, int]]:
    """Cả bài 1 đoạn nếu ngắn; dài thì chia đều thành các đoạn ≤ TRANSLATE_CHUNK câu."""
    if n <= TRANSLATE_WHOLE:
        return [(0, n)] if n else []
    k = -(-n // TRANSLATE_CHUNK)
    size = -(-n // k)
    return [(i, min(i + size, n)) for i in range(0, n, size)]


def _context(segs, i0: int, vi: dict) -> str:
    """CONTEXT_LINES câu ngay trước đoạn: tiếng Trung + bản dịch tiếng Việt (để nối mạch, giữ xưng hô)."""
    rows = []
    for s in segs[max(0, i0 - CONTEXT_LINES):i0]:
        v = " ".join(vi.get(s["id"], [])) or "(chưa dịch)"
        rows.append(f"[{s['who'] if s.get('who') else 'spk%s' % s['spk']}] {s['zh']} → {v}")
    return ("\n" + "\n".join(rows)) if rows else "(không có — đây là đầu video)"


def _review_one(prompt: str) -> list:
    """Soát 1 đoạn: AI trả sai định dạng cả 2 lần → giữ nguyên bản dịch đoạn đó (không làm hỏng cả bước dịch)."""
    try:
        return ask_json_array(prompt)
    except ValueError as e:
        print(f"  ! Lượt soát 1 đoạn không đọc được kết quả ({str(e)[:120]}) → giữ bản dịch lượt 1", flush=True)
        return []


def _run_batches(label, jobs, frac0, frac1, segs_total, fn=None):
    """jobs: [(i0, i1, prompt)] → gọi AI song song (≤ LLM_PARALLEL), trả [(i0, i1, kết quả)] theo thứ tự."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    res, done_n = {}, 0
    with ThreadPoolExecutor(max(1, min(LLM_PARALLEL, len(jobs)))) as ex:
        futs = {ex.submit(fn or llm, prompt): (i0, i1) for i0, i1, prompt in jobs}
        for f in as_completed(futs):
            i0, i1 = futs[f]
            res[i0] = (i0, i1, f.result())
            done_n += i1 - i0
            print(f"  {label}: {done_n}/{segs_total}", flush=True)
            progress(frac0 + (frac1 - frac0) * done_n / max(segs_total, 1))
    return [res[k] for k in sorted(res)]


def _translate_pass(segs, terms, cps, sheet, prosody=None) -> dict[int, list[str]]:
    """Lượt 1: dịch cả bài trong 1 lượt (video ngắn) để xưng hô, mạch văn đồng bộ.
    Video dài: chia đoạn, dịch LẦN LƯỢT — đoạn sau nhận bản dịch tiếng Việt cuối đoạn trước làm ngữ cảnh."""
    out, by_id = {}, {s["id"]: s for s in segs}
    chunks = _chunks(len(segs))
    for n_, (i0, i1) in enumerate(chunks, 1):
        prompt = prompts.render("translate", WD, terms=terms, sheet=sheet, context=_context(segs, i0, out),
                                     items=_items(segs[i0:i1], cps, prosody))
        _collect(ask_json_array(prompt), by_id, out)
        print(f"  lượt 1 (dịch): {i1}/{len(segs)} câu" + (f" — đoạn {n_}/{len(chunks)}" if len(chunks) > 1 else ""),
              flush=True)
        progress(0.5 * i1 / max(len(segs), 1))
    return out


def _review_pass(segs, draft, terms, cps, sheet) -> dict[int, list[str]]:
    """Lượt 2: đọc lại toàn bộ kịch bản như hội thoại liền, AI chỉ trả câu cần sửa.
    Video dài: các đoạn soát song song (đã có bản nháp đầy đủ để làm ngữ cảnh nối đoạn)."""
    out, by_id = dict(draft), {s["id"]: s for s in segs}
    jobs = [(i0, i1, prompts.render("review", WD, terms=terms, sheet=sheet, context=_context(segs, i0, draft),
                                         items=_items(segs[i0:i1], cps, parts=draft)))
            for i0, i1 in _chunks(len(segs))]
    fixed = {}
    for _, _, rows in _run_batches("lượt 2 (soát)", jobs, 0.5, 0.9, len(segs), fn=_review_one):
        _collect(rows, by_id, fixed)
    out.update(fixed)
    return out


def _fix_lengths(segs, final, cps, sheet) -> int:
    """Câu nào tổng độ dài vượt quá 120% mức tối đa thì gọi riêng 1 lần để rút gọn cả câu (giữ số vế)."""
    bad = []
    for s in segs:
        cl, parts = seg_clauses(s), final.get(s["id"], [])
        if len(parts) != len(cl):
            continue
        hi = sent_len(cl, cps)[1]
        if sum(len(p) for p in parts) > hi * (1.6 if SUBS_ONLY else 1.2):   # phụ đề: chỉ rút câu quá dài, giữ đủ ý
            bad.append({"id": s["id"], "spk": s["spk"], **({"who": s["who"], "to": s.get("to")} if s.get("who") else {}),
                        "parts_zh": [c["zh"] for c in cl], "parts": parts, "max": hi})
    if not bad:
        return 0
    prompt = prompts.render("shorten", WD, sheet=sheet, items=bad)
    fixed = {}
    try:
        _collect(ask_json_array(prompt), {b["id"]: b for b in bad}, fixed)
    except ValueError as e:
        print(f"  ! Không đọc được kết quả rút gọn ({str(e)[:120]}) → giữ câu cũ", flush=True)
    n = 0
    for b in bad:
        if len(fixed.get(b["id"], [])) == len(b["parts"]):   # sai số vế thì giữ bản cũ
            final[b["id"]] = fixed[b["id"]]
            n += 1
    return n


def _repair_counts(segs, final, terms, cps, sheet) -> int:
    """Câu nào LLM trả số vế khác số vế gốc → hỏi lại riêng 1 lần (rồi mới đành gộp cả câu)."""
    bad = [s for s in segs if len(final.get(s["id"], [])) != len(seg_clauses(s))]
    if not bad:
        return 0
    prompt = prompts.render("repair_counts", WD, terms=terms, sheet=sheet, items=_items(bad, cps, parts=final))
    try:
        _collect(ask_json_array(prompt), {s["id"]: s for s in bad}, final)
    except ValueError as e:
        print(f"  ! Không đọc được kết quả hỏi lại ({str(e)[:120]}) → gộp cả câu", flush=True)
    return len(bad)


# từ xưng hô giữa 2 người đang nói chuyện (bỏ "con", "mình", "ta": nghĩa khác quá nhiều, dễ báo nhầm)
PRONOUNS = {"tôi", "tao", "tớ", "mày", "cậu", "anh", "em", "chị", "ông", "bà", "sếp", "bạn", "ngươi", "chú", "bác",
            "cháu", "cô", "dì", "thầy", "huynh", "muội", "đệ", "tỷ", "tỉ", "thiếp", "nàng", "chàng"}
THIRD = {"ấy", "ta", "kia", "đó", "nọ", "nó", "này", "già", "chủ", "xã", "con", "nhà", "ngoại", "nội", "cả", "hai",
         "ba", "tư", "út", "lớn", "gái", "trai", "họ", "chồng", "vợ", "giáo", "đồng", "đồ", "bè", "hàng", "hai", "nhỏ"}


def address_suspects(text: str, self_: str, other: str) -> list[str]:
    """Từ xưng hô trong câu dịch không khớp quy ước (tự xưng self_, gọi người nghe other) → danh sách từ nghi sai.
    Bỏ qua cách nói về người thứ ba ("anh ấy", "bà con", "ông chủ") và trước tên riêng ("anh Vương")."""
    allowed = set(re.findall(r"\w+", f"{self_} {other}".lower()))
    words = re.findall(r"\w+", text)
    bad = []
    for i, w in enumerate(words):
        lw = w.lower()
        if lw not in PRONOUNS or lw in allowed:
            continue
        nxt = words[i + 1] if i + 1 < len(words) else ""
        prev = words[i - 1].lower() if i else ""
        if nxt.lower() in THIRD or nxt[:1].isupper() or prev in ("các", "những", "mấy", "bà", "ông"):
            continue
        if lw not in bad:
            bad.append(lw)
    return bad


def _check_address(segs, final, sheet_obj: dict, sheet: str) -> int:
    """Lớp soát cuối: câu có người nói / người nghe mà xưng hô lệch bộ quy ước → hỏi AI sửa đúng những câu đó."""
    pairs = {(str(a.get("from")), str(a.get("to"))): (a.get("self", ""), a.get("other", ""))
             for a in sheet_obj.get("address") or [] if a.get("self") or a.get("other")}
    items = []
    for s in segs:                                 # 您 (kính trọng) mà dịch thành "bạn" → sửa, có quy ước hay không
        parts = final.get(s["id"], [])
        if "您" in s.get("zh", "") and parts and re.search(r"(?<!\w)[Bb]ạn(?!\w)", " ".join(parts)) \
                and not re.search(r"(?<!\w)(các|những|mấy|người|cô|cậu) bạn(?!\w)", " ".join(parts), re.I):
            items.append({"id": s["id"], "who": s.get("who", ""), "to": s.get("to", ""), "xung": "",
                          "goi": "ngài / anh / chị / ông / bà / quý khách (您 là lời kính trọng, không phải \"bạn\")",
                          "parts_zh": [c["zh"] for c in seg_clauses(s)], "parts": parts, "nghi": ["bạn"]})
    seen = {it["id"] for it in items}
    for s in segs:
        if not s.get("who") or s["id"] in seen or not pairs:
            continue
        sf, ot = pairs.get((s["who"], s.get("to") or "khán giả"), ("", ""))
        parts = final.get(s["id"], [])
        if not (sf and ot) or not parts:
            continue
        bad = address_suspects(" ".join(parts), sf, ot)
        if bad:
            items.append({"id": s["id"], "who": s["who"], "to": s.get("to"), "xung": sf, "goi": ot,
                          "parts_zh": [c["zh"] for c in seg_clauses(s)], "parts": parts, "nghi": bad})
    if not items:
        return 0
    print(f"  soát xưng hô: {len(items)} câu nghi lệch quy ước → hỏi AI sửa")
    n = 0
    for k in range(0, len(items), 60):
        batch = items[k:k + 60]
        try:
            rows = parse_json_array(llm(prompts.render("fix_address", WD, sheet=sheet, items=batch)))
        except Exception as e:  # noqa: BLE001
            print(f"  ! soát xưng hô lỗi ({str(e)[:160]}) — giữ bản dịch")
            continue
        want = {it["id"]: len(it["parts"]) for it in batch}
        for r in rows:
            try:
                i = int(r["id"])
            except (KeyError, TypeError, ValueError):
                continue
            parts = [str(x).strip() for x in (r.get("parts") or [])]
            if i in want and len(parts) == want[i] and all(parts) and parts != final.get(i):
                final[i] = parts
                n += 1
    return n


def _assemble(s: dict, parts: list[str]) -> dict:
    """Gắn bản dịch vào câu. Nếu LLM trả sai số vế → gộp thành 1 vế cho cả câu (vẫn chạy được)."""
    cl = seg_clauses(s)
    if len(parts) != len(cl):
        cl = [{"start": cl[0]["start"], "end": cl[-1]["end"], "speech_end": cl[-1]["speech_end"], "zh": s["zh"]}]
        parts = [" ".join(parts)]
    s["clauses"] = cl
    return {"parts": parts, "text": " ".join(parts)}


def step_translate(wd: Path, review: bool = True, force=False):
    print("[4] Dịch sang tiếng Việt (theo từng vế)")
    if done(wd, "segments.vi.json", force=force):
        return
    segs = read_json(wd / "segments.zh.json")
    if attach_ocr(wd, segs):
        print(f"  dùng phụ đề gốc trên video để đối chiếu ({sum('ocr' in s for s in segs)}/{len(segs)} câu)")
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    cps = SUB_READ_CPS if SUBS_ONLY else calibrate_cps(wd)   # chỉ phụ đề: độ dài theo tốc độ đọc chữ, không đo giọng
    ensure_sheet(wd)
    sh = read_json(wd / "sheet.json") if (wd / "sheet.json").exists() else {}
    if need_roles(wd, segs) and not sh.get("characters") and not sh.get("roles_tried"):
        sh = ask_roles(wd, segs, sh, terms)        # dự án cũ / bộ quy ước chưa có ai nói câu nào → hỏi thêm 1 lần
        sh["roles_tried"] = True
        write_json(wd / "sheet.json", sh)
    for s in segs:                                 # ai nói / nói với ai từng câu → gửi kèm câu cho AI dịch
        r = (sh.get("lines") or {}).get(str(s["id"]))
        if r:
            s["who"], s["to"] = r["who"], r.get("to") or "khán giả"
    sheet = load_sheet(wd)
    chunks = _chunks(len(segs))
    print(f"  dịch {'cả bài trong 1 lượt' if len(chunks) == 1 else f'{len(chunks)} đoạn nối tiếp'} ({len(segs)} câu)")
    draft = _translate_pass(segs, terms, cps, sheet, prosody=load_prosody(wd))
    final = _review_pass(segs, draft, terms, cps, sheet) if review else {k: list(v) for k, v in draft.items()}
    n = _repair_counts(segs, final, terms, cps, sheet)
    if n:
        print(f"  hỏi lại {n} câu bị trả sai số vế")
    n = _check_address(segs, final, sh, sheet)
    if n:
        print(f"  sửa xưng hô {n} câu")
    n = _fix_lengths(segs, final, cps, sheet)
    if n:
        print(f"  rút gọn thêm {n} câu quá dài")
    fx = sh.get("name_fixes") or []
    if fx:                                         # bản dịch vẫn viết tên sai kiểu cũ (vd "Tô") → tên Hán Việt đúng
        for s in segs:
            if s["id"] in final:
                final[s["id"]] = [apply_name_fixes(p, fx, s["zh"]) for p in final[s["id"]]]
    for s in segs:
        d_ = _assemble(dict(s), draft.get(s["id"], []))
        f_ = _assemble(s, final.get(s["id"], []))
        s["vi_draft"], s["vi_parts"], s["vi"] = d_["text"], f_["parts"], f_["text"]
    write_json(wd / "segments.vi.json", segs)
    changed = sum(1 for s in segs if s["vi"] != s["vi_draft"])
    print(f"  → {len(segs)} câu / {sum(len(s['vi_parts']) for s in segs)} vế, lượt soát đã sửa {changed} câu")


def iter_parts(segs, include_overlays: bool = True):
    """Duyệt (câu, vế gốc, câu dịch của vế) theo thứ tự thời gian."""
    for s in segs:
        if (s.get("overlay_text") or s.get("silent")) and not include_overlays:
            continue
        if not s.get("vi"):
            continue
        parts = s.get("vi_parts") or [s["vi"]]
        if " ".join(parts) != s["vi"]:          # bạn đã sửa tay "vi" (không sửa vi_parts) → đọc cả câu 1 lần
            parts = [s["vi"]]
        cl = seg_clauses(s)
        if len(cl) != len(parts):
            cl = [whole_clause(s["zh"], s["start"], s["end"])]
            parts = [s["vi"]]
        for j, (c, p) in enumerate(zip(cl, parts)):
            yield s, j, c, p


# ---------------------------------------------------------------- [5] subtitle
def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


SUB_DASH = os.getenv("SUB_DASH", "1") != "0"    # gạch "– " đầu dòng khi đổi người nói liền nhau
SUB_READABLE = os.getenv("SUB_READABLE", "1") != "0"     # dòng hiện quá ngắn → kéo dài / hiện chung với dòng sau
SUB_SHOW_CPS = float(os.getenv("SUB_SHOW_CPS") or "15")  # tốc độ đọc phụ đề thoải mái (ký tự/giây)


def _need_sec(text: str) -> float:
    return 0.5 + len(re.sub(r"\{[^}]*\}|– ", "", text)) / SUB_SHOW_CPS


def readable_subs(subs: list) -> tuple[int, int]:
    """Chữ Việt dài hơn chữ Trung ~2 lần: hiện đúng bằng thời gian dòng gốc (1-1,5 giây) thì không kịp đọc.
    1) dòng thiếu thời gian → kéo dài vào khoảng trống trước dòng sau (không chồng lên dòng sau);
    2) vẫn thiếu nhiều → hiện chung với dòng ngay sau thành phụ đề 2 dòng (khác người nói thì có gạch đầu dòng),
       từ lúc dòng đầu hiện tới lúc dòng sau tắt → mỗi câu có gấp đôi thời gian. Chỉ áp cho lời thoại (không in đúng chỗ)."""
    main = [e for e in subs if e["tr"] == "main" and not e["seg"].get("box")]
    extended = merged = 0
    i = 0
    while i < len(main):
        a = main[i]
        b = main[i + 1] if i + 1 < len(main) else None
        limit = b["start"] if b else a["end"] + 3.0
        need = _need_sec(a["text"])
        if a["end"] - a["start"] < need and limit > a["end"]:
            a["end"] = min(a["start"] + need, limit)
            extended += 1
        short = a["end"] - a["start"] < need * 0.85
        ta, tb = a["text"].removeprefix("– "), (b["text"].removeprefix("– ") if b else "")
        if (short and b and "\n" not in a["text"] and "\n" not in b["text"] and b["start"] - a["end"] < 1.0
                and len(ta) + len(tb) <= 80):
            two = SUB_DASH and a["who"] != b["who"]
            a["text"] = (f"– {ta}\n– {tb}" if two else f"{ta}\n{tb}")
            nxt = main[i + 2]["start"] if i + 2 < len(main) else b["end"] + 3.0
            a["end"] = min(max(b["end"], a["start"] + _need_sec(a["text"])), nxt)
            subs.remove(b)
            del main[i + 1]
            merged += 1
        i += 1
    return extended, merged


def step_subtitle(wd: Path, force=False):
    """Create subtitles from ASR speech timing plus independently timed screen text."""
    print("[5] Xuất phụ đề tiếng Việt")
    if done(wd, "vi.srt", force=force):
        return
    rows = list(iter_parts(read_json(wd / "segments.vi.json")))
    lines, corrected = [], 0
    def track(s):
        if s.get("box"):                          # meme: chữ in đúng chỗ của nó → mỗi chỗ 1 hàng riêng
            return "box%.2f,%.2f" % (s["box"][0], s["box"][1])
        return "top" if s.get("overlay_text") else "silent" if s.get("silent") else "main"
    vw, vh = video_size(wd) if any(s.get("box") for s in read_json(wd / "segments.vi.json")) else (0, 0)
    hs = read_json(wd / "hardsub.json") if (wd / "hardsub.json").exists() else {}
    # chữ Trung nằm ở nửa trên (meme / chữ trên video) → dòng chữ Việt neo mép trên ({\\an8}), câu dài xuống dòng
    # tràn xuống chứ không bị đẩy lên mất ở mép trên. (Alignment trong force_style bị libass hiểu theo kiểu SSA cũ.)
    band_top = bool(hs) and (hs["y"] + hs["h"] / 2) < hs["H"] * 0.45
    events = []                                       # (bắt đầu, kết thúc, chữ có thẻ vị trí) → vi.ass cho meme
    subs = []                                         # từng dòng phụ đề trước khi chỉnh cho đủ thời gian đọc
    last_end: dict = {}
    last_spk = None                                   # (người nói, lúc tắt) của dòng lời thoại gần nhất
    for n, (s, j, c, p) in enumerate(rows, 1):
        if s.get("silent"):                       # dự án làm bằng bản trước: câu nói chồng chỉ có phụ đề → bỏ
            continue
        start, end = c["start"], max(c["end"], c["speech_end"])
        if not s.get("from_screen") and not s.get("overlay_text") and not screen_mode(wd):
            bounds = audio_speech_bounds(wd, c["start"], end)
            if bounds:
                vstart, vend = bounds
                if vstart > start + 0.25 or end > vend + 0.65:
                    corrected += 1
                start, end = vstart, max(vend, vstart + 0.8)
        # Mỗi loại dòng có hàng riêng, chỉ bị cắt bởi dòng kế tiếp cùng loại: chữ trên hình (góc trên),
        # câu chỉ phụ đề (người nói chồng lên người khác — libass tự xếp lên trên dòng đang hiện), lời thoại.
        tr = track(s)
        start = max(start, last_end.get(tr, 0.0))          # không bắt đầu trước khi dòng trước cùng loại tắt → không chồng
        nxt = next((r for r in rows[n:] if track(r[0]) == tr and not r[0].get("silent")), None)
        if nxt:
            end = min(end, max(nxt[2]["start"], start + 0.5))
        end = max(end, start + 0.5)               # dòng quá ngắn vẫn đủ để đọc; dòng sau sẽ lùi lại cho khớp
        last_end[tr] = end
        text = p
        tag = ""
        if s.get("box") and vw:
            tag = box_tags(s["box"], vw, vh, p, s)
        elif tr != "top":
            spk = resolve_spk(wd, s.get("spk", 0))
            # đổi người nói ngay sau người trước (hoặc nói chồng) → gạch đầu dòng, đọc không tưởng là 1 người
            if SUB_DASH and last_spk and last_spk[0] != spk and start - last_spk[1] < 0.6:
                text = "– " + text
            last_spk = (spk, end)
        if not tag and (tr == "top" or (tr == "main" and band_top)):
            tag = "{\\an8}"
        subs.append({"start": start, "end": end, "tag": tag, "text": text, "tr": tr, "seg": s,
                     "who": s.get("who") or f"spk{resolve_spk(wd, s.get('spk', 0))}"})
    if SUB_READABLE:
        nx, nm = readable_subs(subs)
        if nx or nm:
            print(f"  Phụ đề đủ thời gian đọc: kéo dài {nx} dòng, hiện chung {nm} cặp dòng ngắn liền nhau")
    for n, e in enumerate(subs, 1):
        start, end, tag, text, s = e["start"], e["end"], e["tag"], e["text"], e["seg"]
        lines += [str(n), f"{srt_time(start)} --> {srt_time(end)}", ("" if "pos(" in tag else tag) + text, ""]
        if s.get("box") and s.get("track") and vw:
            events += moving_events(s, start, end, text, vw, vh)
        else:
            events.append((start, end, tag + text))
    (wd / "vi.srt").write_text("\n".join(lines), encoding="utf-8")
    if vw and any("pos(" in e[2] or "move(" in e[2] for e in events):
        write_ass(wd / "vi.ass", events, vw, vh)
    else:
        (wd / "vi.ass").unlink(missing_ok=True)
    if corrected:
        print(f"  Dùng hoạt động giọng nói để sửa mốc thời gian {corrected} phụ đề")


# ---------------------------------------------------------------- [6] tts
MIN_SLOWDOWN = 0.85            # giãn chậm tối đa (đọc chậm hơn 15% vẫn tự nhiên)


TTS_BASE = (os.getenv("TTS_BASE") or "auto").lower()   # giọng đọc thường / bản đọc trước cho Seed-VC: auto | vieneu | edge
# giọng VieNeu luân phiên theo người nói (nam, nữ, nam, nữ…) — đủ nhiều nên không cần đổi cao độ như Edge
VIENEU_VOICES = [v.strip() for v in (os.getenv("VIENEU_VOICES") or
                 "Hải Đăng,Ngọc Huyền,Thiện Minh,Mai Anh,Quang Sơn,Trúc Ly,Minh Đức,Thùy Dung").split(",") if v.strip()]
_BASE_FAIL = {"warned": False}


def base_engine() -> str:
    """auto: có VieNeu (menu 5) và nạp được → VieNeu (chạy trên máy, không bị Microsoft chặn); không → Edge."""
    if TTS_BASE == "edge" or _BASE_FAIL["warned"]:
        return "edge"
    if TTS_BASE == "vieneu" or voices_lib.vieneu_available():
        return "vieneu"
    return "edge"


def base_tts(text: str, spk: int, out: Path, rate_pct: int = 0, pitch_st: float = 0.0, edge_extra: bool = True):
    """Giọng đọc thường của người nói spk (VieNeu hoặc Edge). VieNeu hỏng → chuyển hẳn sang Edge cho cả video."""
    if base_engine() == "vieneu":
        try:
            voices_lib.synth(f"vieneu:{VIENEU_VOICES[spk % len(VIENEU_VOICES)]}", text, out, rate_pct, pitch_st)
            return
        except Exception as e:  # noqa: BLE001
            _BASE_FAIL["warned"] = True
            print(f"  ! VieNeu lỗi ({type(e).__name__}: {str(e)[:200]}) → đọc bằng Edge cho phần còn lại", flush=True)
    extra = [0, 0, 2, 2, -2, -2, 4, 4][spk % 8] if edge_extra else 0   # Edge chỉ có 2 giọng Việt → thêm cao độ
    asyncio.run(_tts_one(text, VOICES[spk % len(VOICES)], out, rate_pct, pitch_st + extra))


async def _tts_one(text: str, voice: str, out: Path, rate_pct: int = 0, pitch_st: float = 0.0):
    # ~8Hz mỗi nửa cung ở giọng nói thường; gọi qua cổng chung của voices_lib (giới hạn tần suất, thử lại đồng bộ)
    await voices_lib.edge_one(text, voice, out, rate_pct, int(round(pitch_st * 8)))


# ---------------------------------------------------------------- giọng theo từng người nói
WD: Path | None = None              # thư mục dự án đang chạy (đặt trong main)
TTS_ENGINE = "edge"                 # edge | piper | clone  (đặt bằng --tts)
PIPER_MODEL = os.getenv("PIPER_MODEL", str(paths.ROOT / "models" / "vi_VN-vais1000-medium.onnx"))
_ENGINES = {}
_ENGINE_LOCK = threading.Lock()        # nhiều luồng đọc song song → chỉ 1 luồng nạp model giọng


def load_speakers(wd: Path) -> dict:
    """speakers.json (sửa tay được):
       merge: gộp người bị tách nhầm, vd {"3": 1} → người 3 thực ra là người 1
       voice: chỉ định file giọng mẫu riêng cho 1 người, vd {"0": "giong_thuyet_minh.wav"}
       names: tên hiển thị cho dễ nhớ
       tts:   giọng đọc riêng từng người (mã voices_lib), vd {"0": "preset:be-gai", "1": "vc"}"""
    p = wd / "speakers.json"
    return read_json(p) if p.exists() else {"merge": {}, "voice": {}, "names": {}}


def resolve_spk(wd: Path, spk: int) -> int:
    merge = {int(k): int(v) for k, v in load_speakers(wd).get("merge", {}).items()}
    seen = set()
    while spk in merge and spk not in seen:
        seen.add(spk)
        spk = merge[spk]
    return spk


DEFAULT_VOICE: str | None = None    # --voice: giọng chung cho cả video (mã trong voices_lib), None = theo --tts


def spk_voice(wd: Path, spk: int) -> str | None:
    """Giọng đã chọn cho người nói (tab Người nói → speakers.json "tts"), không có thì giọng chung của video."""
    return load_speakers(wd).get("tts", {}).get(str(spk)) or DEFAULT_VOICE


def voice_for(wd: Path, spk: int) -> tuple[str, str | None]:
    """(cách đọc, mã giọng): cách đọc là edge/piper/clone/eleven/vc như cũ, hoặc "lib" = giọng trong voices_lib."""
    v = spk_voice(wd, resolve_spk(wd, spk))
    if screen_mode(wd) and (v or TTS_ENGINE) in ("vc", "clone", "eleven"):
        return "edge", None                         # lời từ chữ: không có giọng người gốc để bắt chước
    if not v:
        return TTS_ENGINE, None
    if v in ("vc", "clone", "eleven"):
        if v == "vc" and _seedvc_python() == sys.executable:
            return "edge", None                     # chọn giống người gốc mà chưa cài Seed-VC → giọng thường
        return v, None
    return "lib", v


def voice_ref(wd: Path, spk: int) -> Path:
    custom = load_speakers(wd).get("voice", {}).get(str(spk))
    return Path(custom) if custom else wd / f"voices/spk{spk}.wav"


def synth(wd: Path, text: str, spk: int, out: Path, rate_pct: int = 0, pitch_st: float = 0.0, draft: bool = False):
    """Đọc 1 câu bằng giọng của người nói spk, theo engine đang chọn.
    draft=True (chỉ ý nghĩa với vc): đọc giọng Edge, CHƯA đổi giọng — để đo/khớp thời gian cho nhanh."""
    eng, lib_voice = voice_for(wd, spk)
    spk = resolve_spk(wd, spk)
    if eng == "lib":                                 # giọng chọn trong thư viện giọng (nghe thử trên web)
        voices_lib.synth(lib_voice, text, out, rate_pct, pitch_st)
    elif eng == "edge":                              # giọng thường: VieNeu nếu có, không thì Edge
        base_tts(text, spk, out, rate_pct, pitch_st)
    elif eng == "piper":
        import wave
        from piper import PiperVoice, SynthesisConfig
        with _ENGINE_LOCK:
            if "piper" not in _ENGINES:
                _ENGINES["piper"] = PiperVoice.load(PIPER_MODEL)
        tmp = Path(str(out) + ".tmp.wav")
        with wave.open(str(tmp), "wb") as w:
            _ENGINES["piper"].synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=1 / (1 + rate_pct / 100)))
        shift = [0, -4, 3, -2, 5, -6, 2, -3][spk % 8] + pitch_st      # mỗi người 1 độ cao giọng khác
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-af", f"rubberband=pitch={2 ** (shift / 12):.4f}",
            "-f", "wav", out])
        tmp.unlink()
    elif eng == "clone":
        # Clone giọng thật của từng người từ voices/spk{N}.wav (bước voices tạo ra)
        from vieneu import Vieneu
        with _ENGINE_LOCK:
            if "clone" not in _ENGINES:
                _ENGINES["clone"] = Vieneu()
        ref = voice_ref(wd, spk)
        if not ref.exists():
            raise FileNotFoundError(f"Chưa có giọng mẫu cho người {spk}: {ref} — chạy bước voices trước")
        v = _ENGINES["clone"]
        tmp = Path(str(out) + ".tmp.wav")
        v.save(v.infer(text, ref_audio=str(ref)), str(tmp))
        # giọng clone đã mang âm sắc người gốc → chỉ chỉnh thêm tốc độ theo prosody
        f = f"atempo={1 + rate_pct / 100:.3f}" if rate_pct else "anull"
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-af", f, "-f", "wav", out])
        tmp.unlink()
    elif eng == "eleven":
        _eleven_tts(wd, text, spk, out, rate_pct)
    elif eng == "vc":
        # đọc bằng giọng TTS thường (giữ đúng thanh điệu tiếng Việt) → Seed-VC đổi âm sắc sang giọng người gốc
        if draft:
            base_tts(text, spk, out, rate_pct, 0.0, edge_extra=False)
            return
        base = Path(str(out) + ".base.mp3")
        base_tts(text, spk, base, rate_pct, 0.0, edge_extra=False)
        _seed_vc(base, voice_ref(wd, spk), out)
        base.unlink()
    else:
        raise ValueError(f"TTS engine không hỗ trợ: {eng}")


# ---------------------------------------------------------------- ElevenLabs: clone giọng từng người
ELEVEN_MODEL = os.getenv("ELEVEN_MODEL", "eleven_v3")      # eleven_multilingual_v2 KHÔNG hỗ trợ tiếng Việt


def _eleven_voice_id(wd: Path, spk: int) -> str:
    """Tạo (1 lần) bản clone giọng trên ElevenLabs từ voices/spk{N}.wav, lưu voice_id để dùng lại."""
    import requests
    p = wd / "voices/eleven_ids.json"
    ids = read_json(p) if p.exists() else {}
    if str(spk) in ids:
        return ids[str(spk)]
    ref = voice_ref(wd, spk)
    if not ref.exists():
        raise FileNotFoundError(f"Chưa có giọng mẫu cho người {spk}: {ref} — chạy bước voices trước")
    name = load_speakers(wd).get("names", {}).get(str(spk), f"spk{spk}")
    with open(ref, "rb") as f:
        r = requests.post("https://api.elevenlabs.io/v1/voices/add",
                          headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                          data={"name": f"{wd.resolve().name}-{name}", "remove_background_noise": "true"},
                          files=[("files", (ref.name, f, "audio/wav"))], timeout=120)
    r.raise_for_status()
    ids[str(spk)] = r.json()["voice_id"]
    write_json(p, ids)
    print(f"  ElevenLabs: đã clone giọng người {spk} → {ids[str(spk)]}")
    return ids[str(spk)]


def _eleven_tts(wd: Path, text: str, spk: int, out: Path, rate_pct: int = 0):
    import requests
    vid = _eleven_voice_id(wd, spk)
    body = {"text": text, "model_id": ELEVEN_MODEL, "language_code": "vi"}
    if rate_pct:
        body["voice_settings"] = {"speed": round(min(max(1 + rate_pct / 100, 0.7), 1.2), 2)}
    for attempt in range(3):
        r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}",
                          headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "accept": "audio/mpeg"},
                          json=body, timeout=120)
        if r.status_code == 429:                      # quá giới hạn → chờ rồi thử lại
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    Path(out).write_bytes(r.content)


# ---------------------------------------------------------------- Seed-VC: đổi âm sắc sang giọng người gốc
SEEDVC_DIR = os.getenv("SEEDVC_DIR", str(paths.ROOT / "seed-vc"))


def _seedvc_python() -> str:
    """Python của venv riêng cho Seed-VC (setup tạo sẵn ở seed-vc/.venv)."""
    if os.getenv("SEEDVC_PYTHON"):
        return os.environ["SEEDVC_PYTHON"]
    for cand in [Path(SEEDVC_DIR) / ".venv/Scripts/python.exe", Path(SEEDVC_DIR) / ".venv/bin/python"]:
        if cand.exists():
            return str(cand)
    return sys.executable


SEEDVC_STEPS = int(os.getenv("SEEDVC_STEPS", "20"))     # bước khuếch tán mỗi câu: 30 = gốc Seed-VC, 20 ≈ nhanh 1.5x, nghe gần như y hệt
SEEDVC_REF_SEC = float(os.getenv("SEEDVC_REF_SEC", "5"))   # giọng mẫu đưa vào Seed-VC: ngắn → mỗi câu nhẹ hơn nhiều
_REF_LOCK = threading.Lock()
_GPU_LOCK = threading.Lock()                            # mọi lần đổi giọng (thường trực hay từng câu) đều xếp hàng: 1 câu / GPU
_LOW_PRIO = {"creationflags": 0x00004000} if os.name == "nt" else {}   # BELOW_NORMAL: máy đỡ đơ khi đang đổi giọng


_FP16 = None


def seedvc_fp16() -> bool:
    """fp16 nhanh hơn trên card có Tensor Core, nhưng card GTX 16xx/10xx/9xx, MX… tính fp16 ra NaN với Seed-VC
    (tiếng rè kịch trần). SEEDVC_FP16=1/0 để ép; mặc định tự chọn theo card."""
    global _FP16
    if _FP16 is None:
        env = os.getenv("SEEDVC_FP16", "auto").strip().lower()
        if env in ("0", "1", "true", "false"):
            _FP16 = env in ("1", "true")
        else:
            _FP16 = False
            try:
                import torch
                if torch.cuda.is_available():
                    name = torch.cuda.get_device_name(0)
                    major, _ = torch.cuda.get_device_capability(0)
                    _FP16 = major >= 7 and not re.search(r"GTX\s?1[06]|GTX\s?9|\bMX\d|Quadro P|Tesla P", name, re.I)
                    print(f"  Seed-VC: card {name} → {'fp16' if _FP16 else 'fp32 (card này tính fp16 hay ra NaN)'}",
                          flush=True)
            except Exception:  # noqa: BLE001
                pass
    return _FP16


def audio_broken(p: Path) -> str:
    """'' nếu âm thanh bình thường; lý do nếu hỏng (NaN, hoặc gần như toàn bộ kịch trần = tiếng rè)."""
    try:
        a, _ = sf.read(p, dtype="float32")
    except Exception as e:  # noqa: BLE001
        return f"không đọc được ({e})"
    if a.size == 0:
        return "file rỗng"
    if not np.isfinite(a).all():
        return f"{int((~np.isfinite(a)).sum())}/{a.size} mẫu NaN"
    if (np.abs(a) > 0.98).mean() > 0.2:
        return "kịch trần (tiếng rè)"
    return ""


def short_ref(ref: Path) -> Path:
    """Bản cắt SEEDVC_REF_SEC giây đầu của giọng mẫu (giọng mẫu ghép từ những câu tốt nhất nên đoạn đầu đã sạch).
    Seed-VC xử lý giọng mẫu cùng câu nguồn ở MỌI bước khuếch tán → mẫu 12s thay bằng 5s nhẹ đi rất nhiều."""
    if SEEDVC_REF_SEC <= 0 or duration(ref) <= SEEDVC_REF_SEC + 0.5:
        return ref
    import hashlib
    tag = hashlib.md5(str(ref.resolve()).encode()).hexdigest()[:10]
    out = paths.ROOT / "cache" / "seedvc_refs" / f"{ref.stem}_{tag}_{SEEDVC_REF_SEC:g}s.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    with _REF_LOCK:                                     # nhiều câu song song cùng cần 1 giọng mẫu → cắt đúng 1 lần
        if not out.exists() or out.stat().st_mtime < ref.stat().st_mtime:
            tmp = out.with_suffix(".tmp.wav")
            sh(["ffmpeg", "-y", "-loglevel", "error", "-i", ref, "-t", f"{SEEDVC_REF_SEC:g}", tmp])
            os.replace(tmp, out)
    return out


class SeedVCRequestError(RuntimeError):
    """Seed-VC còn sống nhưng câu này lỗi (vd câu toàn tiếng gió) — không phải lý do khởi động lại."""


class _SeedVCWorker:
    """Giữ 1 tiến trình Seed-VC sống suốt lần chạy → model nạp 1 lần thay vì mỗi câu (nhanh hơn nhiều lần).
    Tiến trình chết → tự khởi động lại (tối đa MAX_RESTARTS lần) thay vì bỏ hẳn sang chế độ chạy từng câu."""
    MAX_RESTARTS = 2

    def __init__(self):
        self.proc, self.broken, self.restarts, self.last_err = None, False, 0, ""

    def _start(self):
        script = paths.PKG / "voice" / "seedvc_worker.py"
        self.proc = subprocess.Popen([_seedvc_python(), str(script)], cwd=SEEDVC_DIR, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", bufsize=1, **_LOW_PRIO)
        self._wait("@@READY")
        atexit.register(self.close)
        print("  Seed-VC: đã nạp model (dùng lại cho mọi câu)", flush=True)

    def _wait(self, prefix: str) -> str:
        tail = []
        for line in self.proc.stdout:
            line = line.rstrip()
            if line.startswith(prefix):
                return line[len(prefix):].strip()
            if line.startswith("@@ERR"):
                raise SeedVCRequestError(line[5:].strip())
            tail = (tail + [line])[-15:]
        raise RuntimeError("Seed-VC dừng đột ngột:\n" + "\n".join(tail))

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def convert(self, src: Path, ref: Path, odir: Path, steps: int, fp16: bool = True) -> Path:
        """Gọi khi đã giữ _GPU_LOCK."""
        while True:
            try:
                if not self._alive():
                    self._start()
                self.proc.stdin.write(json.dumps({"source": str(src.resolve()), "target": str(ref.resolve()),
                                                  "output": str(odir.resolve()), "steps": steps,
                                                  "fp16": fp16}) + "\n")
                self.proc.stdin.flush()
                wav = json.loads(self._wait("@@DONE"))["wav"]
                if not wav:
                    raise SeedVCRequestError("Seed-VC không tạo ra file")
                return Path(wav)
            except SeedVCRequestError:
                raise                                   # tiến trình vẫn sống, lỗi riêng câu này
            except Exception as e:  # noqa: BLE001     # tiến trình chết / không nạp được model
                self.last_err = str(e)
                self.close()
                if self.restarts >= self.MAX_RESTARTS:
                    self.broken = True
                    raise
                self.restarts += 1
                print(f"  ! Seed-VC dừng đột ngột ({str(e)[-200:]}) → khởi động lại (lần {self.restarts})", flush=True)

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                self.proc.kill()
        self.proc = None


_VC = _SeedVCWorker()


def _seed_vc_once(wav_src: Path, ref: Path, odir: Path, steps: int, fp16: bool) -> Path:
    """Dự phòng khi chế độ thường trực hỏng: 1 tiến trình Seed-VC riêng cho đúng 1 câu (nạp lại model — chậm)."""
    w = _SeedVCWorker()
    w.MAX_RESTARTS = 0
    try:
        return w.convert(wav_src, ref, odir, steps, fp16)
    finally:
        w.close()


def _seed_vc(src: Path, ref: Path, out: Path, steps: int | None = None):
    """Giữ nguyên nội dung + đường cao độ của câu tiếng Việt (f0-condition) → không làm sai thanh điệu,
    chỉ thay âm sắc thành giọng trong ref. auto-f0-adjust đưa cao độ về đúng tầm giọng người gốc."""
    global _FP16
    steps = steps or SEEDVC_STEPS
    if not ref.exists():
        raise FileNotFoundError(f"Chưa có giọng mẫu: {ref} — chạy bước voices trước")
    ref = short_ref(ref)
    odir = Path(str(out) + "_vc")
    shutil.rmtree(odir, ignore_errors=True)            # thư mục tạm sót từ lần chạy bị ngắt → trùng tên file
    odir.mkdir()
    wav_src = odir / "src.wav"
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-ac", "1", "-ar", "22050", wav_src])
    with _GPU_LOCK:                                     # cả 2 cách đều chỉ 1 câu chiếm GPU tại 1 thời điểm
        for attempt in (1, 2):
            fp16 = seedvc_fp16()
            result = None
            if not _VC.broken:
                try:
                    result = _VC.convert(wav_src, ref, odir, steps, fp16)
                except SeedVCRequestError as e:
                    print(f"  ! Seed-VC lỗi ở câu {out.name} ({e}) → thử lại riêng câu này", flush=True)
                except Exception as e:  # noqa: BLE001
                    print(f"  ! Seed-VC thường trực hỏng sau {_VC.MAX_RESTARTS} lần khởi động lại ({str(e)[-200:]})"
                          " → chuyển sang chạy từng câu (chậm hơn)", flush=True)
            if result is None:
                result = _seed_vc_once(wav_src, ref, odir, steps, fp16)
            bad = audio_broken(result)
            if not bad:
                break
            if fp16 and attempt == 1:
                _FP16 = False                           # card này không chịu fp16 → mọi câu sau chạy fp32
                print(f"  ! Seed-VC ra âm thanh hỏng ({bad}) với fp16 → chuyển sang fp32 và làm lại", flush=True)
                for f in odir.glob("*.wav"):
                    if f.name != "src.wav":
                        f.unlink()
                continue
            raise RuntimeError(f"Seed-VC ra âm thanh hỏng ở câu {out.name} ({bad}) dù đã chạy fp32. "
                               "Thử cập nhật driver NVIDIA, hoặc đổi giọng sang Edge.")
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", result, "-f", "wav", out])
    shutil.rmtree(odir)


def step_voices(wd: Path, force=False, min_total=6.0, max_total=12.0):
    """Mỗi người nói → 1 file giọng mẫu sạch (voices/spk{N}.wav, 6-12s), ghép từ những câu tốt nhất của chính họ:
    đủ dài, to rõ, KHÔNG sát câu của người khác (tránh lẫn giọng). Kèm voices/spk{N}.txt (lời gốc của mẫu)."""
    print("[3d] Tạo giọng mẫu cho từng người nói")
    if done(wd, "voices/index.json", force=force):
        return
    if screen_mode(wd):
        print("  bỏ qua — lời lấy từ chữ trên video, không có giọng người để lấy mẫu (đọc bằng giọng thư viện)")
        return
    segs = [s for s in read_json(wd / "segments.zh.json") if not s.get("overlay_text") and not s.get("ocr_fill")]
    x, sr = sf.read(wd / "audio/vocals.wav", dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    (wd / "voices").mkdir(exist_ok=True)
    if not (wd / "speakers.json").exists():
        write_json(wd / "speakers.json", {"merge": {}, "voice": {}, "names": {}})
    index = {}
    spks = sorted({resolve_spk(wd, s["spk"]) for s in segs})
    for spk in spks:
        mine = [s for s in segs if resolve_spk(wd, s["spk"]) == spk]
        others = [s for s in segs if resolve_spk(wd, s["spk"]) != spk]
        cands = []
        for s in mine:
            dur = s["end"] - s["start"]
            gap = min([min(abs(s["start"] - o["end"]), abs(o["start"] - s["end"])) for o in others] or [9])
            overlap = any(o["start"] < s["end"] and s["start"] < o["end"] for o in others)
            if overlap or dur < 1.0:
                continue
            clip = x[int(s["start"] * sr):int(s["end"] * sr)]
            loud = 20 * np.log10(np.sqrt(np.mean(clip ** 2)) + 1e-9)
            # điểm: ưu tiên câu dài 2-8s, cách xa người khác, đủ to
            score = min(dur, 8) - max(dur - 10, 0) + min(gap, 1.0) * 2 + (loud + 40) / 10
            cands.append((score, s, clip))
        cands.sort(key=lambda c: -c[0])
        picked, total = [], 0.0
        for score, s, clip in cands:
            if total >= min_total:
                break
            clip = clip[: int((max_total - total) * sr)]
            picked.append((s, clip))
            total += len(clip) / sr
        if not picked:
            print(f"  người {spk}: ⚠ không có đoạn đủ sạch — sẽ dùng giọng mặc định")
            index[spk] = {"ok": False, "seconds": 0}
            continue
        picked.sort(key=lambda p: p[0]["start"])
        gap = np.zeros(int(0.25 * sr), np.float32)
        ref = np.concatenate([np.concatenate([c, gap]) for _, c in picked])
        sf.write(wd / f"voices/spk{spk}.wav", ref, sr)
        (wd / f"voices/spk{spk}.txt").write_text("，".join(p[0]["zh"].rstrip("。") for p in picked) + "。", encoding="utf-8")
        index[spk] = {"ok": total >= 3.0, "seconds": round(total, 1), "lines": len(mine),
                      "clips": [[round(p[0]["start"], 2), round(p[0]["end"], 2)] for p in picked]}
        flag = "" if total >= min_total else f"  ⚠ chỉ có {total:.1f}s (nên ≥{min_total:.0f}s)"
        print(f"  người {spk}: {len(mine)} câu → giọng mẫu {total:.1f}s từ {len(picked)} đoạn{flag}")
    write_json(wd / "voices/index.json", {str(k): v for k, v in index.items()})
    print(f"  → {len(spks)} người nói. Nghe thử voices/spk*.wav; nhận nhầm thì sửa speakers.json (merge) rồi chạy lại.")


TRIM_SILENCE = os.getenv("TRIM_SILENCE", "1") != "0"        # cắt lặng đầu/cuối câu đọc trước khi khớp thời gian
VOICE_RMS_DB = float(os.getenv("VOICE_RMS_DB") or "-20")      # mọi câu đọc đưa về cùng 1 mức to (dBFS, phần có tiếng)
_LEAD, _TAIL = 0.03, 0.08                                   # chừa lại trước / sau phần có tiếng (giây)


def _frames_db(x: np.ndarray, sr: int, win: float = 0.01) -> np.ndarray:
    n = max(1, int(win * sr))
    m = len(x) // n
    if m == 0:
        return np.zeros(0, dtype=np.float32)
    return 20 * np.log10(np.sqrt(np.mean(x[:m * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)


def _soft_limit(x: np.ndarray, knee: float = 0.75, ceil: float = 0.95) -> np.ndarray:
    """Giới hạn đỉnh mềm: dưới `knee` giữ nguyên, trên đó nén dần về `ceil` (không vỡ tiếng như cắt cứng)."""
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    y = x.copy()
    y[over] = np.sign(x[over]) * (knee + (ceil - knee) * np.tanh((a[over] - knee) / (ceil - knee)))
    return y


def prepare_voice(raw: Path, gain_db: float = 0.0) -> np.ndarray:
    """Câu đọc → mono SR: cắt lặng đầu/cuối, đưa về VOICE_RMS_DB (+ độ to tương đối theo câu gốc), giới hạn đỉnh.
    Giọng Edge, Seed-VC, thư viện… to nhỏ khác nhau → sau bước này mọi câu nghe đều nhau."""
    tmp = raw.with_name(raw.stem + ".dec.wav")
    try:
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", raw, "-ac", "1", "-ar", SR, "-c:a", "pcm_f32le", tmp])
        x, _ = sf.read(tmp, dtype="float32")
    finally:
        tmp.unlink(missing_ok=True)
    if x.ndim > 1:
        x = x.mean(axis=1)
    db = _frames_db(x, SR)
    if not len(db) or db.max() < -60:
        return x
    active = np.where(db > max(db.max() - 35, -60))[0]
    if TRIM_SILENCE:
        a = max(0, int((active[0] * 0.01 - _LEAD) * SR))
        b = min(len(x), int(((active[-1] + 1) * 0.01 + _TAIL) * SR))
        x = x[a:b]
    loud = db[np.where(db > db.max() - 20)[0]]                 # mức to của phần có tiếng (bỏ hơi thở, lặng)
    rms_db = 10 * np.log10(np.mean(10 ** (loud / 10)))
    gain = float(np.clip(VOICE_RMS_DB - rms_db, -12, 12)) + gain_db
    return _soft_limit(x * (10 ** (gain / 20))).astype(np.float32)


def fit_to_slot(raw: Path, out: Path, avail: float, gain_db: float = 0.0, target: float | None = None) -> float:
    """Khớp thời lượng 2 chiều: dài hơn chỗ trống → tăng tốc (≤MAX_SPEEDUP);
    ngắn hơn nhiều so với lúc người gốc nói → giãn chậm (≥0.85x). Đã cắt lặng, đều âm lượng, có fade 2 đầu."""
    x = prepare_voice(raw, gain_db)
    d = len(x) / SR
    if avail > 0 and d > avail:
        speed = min(d / avail, MAX_SPEEDUP)
    elif target and d < 0.8 * target:
        speed = max(d / (0.9 * target), MIN_SLOWDOWN)
    else:
        speed = 1.0
    tmp = out.with_name(out.stem + ".fit.wav")
    sf.write(tmp, x, SR, subtype="FLOAT")
    fade_out = max(d / speed - 0.015, 0)
    try:
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-ac", "1", "-ar", SR, "-filter:a",
            f"atempo={speed:.3f},afade=t=in:d=0.01,afade=t=out:st={fade_out:.3f}:d=0.015", out])
    finally:
        tmp.unlink(missing_ok=True)
    return speed


def speech_span(wav: Path) -> tuple[float, float]:
    """Khoảng thực sự có tiếng nói trong file (bỏ lặng đầu/cuối)."""
    x, sr = sf.read(wav, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    n = int(0.01 * sr)
    if len(x) < n:
        return 0.0, 0.0
    db = 20 * np.log10(np.sqrt(np.mean(x[: len(x) // n * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)
    idx = np.where(db > db.max() - 30)[0]
    return (idx[0] * 0.01, (idx[-1] + 1) * 0.01) if len(idx) else (0.0, 0.0)


_VOCALS = {}


def audio_speech_bounds(wd: Path, start: float, end: float) -> tuple[float, float] | None:
    """Estimate voiced bounds inside an ASR clause to prevent captions spanning silence."""
    p = wd / "audio/vocals.wav"
    if not p.exists() or end - start < 0.15 or end - start > 30:
        return None
    key = str(wd)
    if key not in _VOCALS:
        x, sr = sf.read(p, dtype="float32")
        _VOCALS[key] = (x.mean(axis=1) if x.ndim > 1 else x, sr)
    x, sr = _VOCALS[key]
    a, b = max(0, int(start * sr)), min(len(x), int(end * sr))
    seg = x[a:b]
    n = max(1, int(0.02 * sr))
    count = len(seg) // n
    if count < 4:
        return None
    rms = np.sqrt(np.mean(seg[:count * n].reshape(-1, n) ** 2, axis=1))
    db = 20 * np.log10(rms + 1e-9)
    peak = float(db.max())
    if peak < -48:
        return None
    active = np.where(db > max(peak - 18, -46))[0]
    if len(active) < 3:
        return None
    cuts = np.where(np.diff(active) > 10)[0] + 1
    groups = [g for g in np.split(active, cuts) if len(g) >= 3]
    if not groups:
        return None
    first, last = int(groups[0][0]), int(groups[-1][-1]) + 1
    return max(0.0, start + first * 0.02 - 0.08), min(end, start + last * 0.02 + 0.16)


def real_speech_end(wd: Path, c: dict) -> float:
    """Điểm người gốc thực sự ngừng nói trong vế (đo từ audio), vì hay kéo dài chữ cuối hơn mốc ASR."""
    if screen_mode(wd):                     # lời lấy từ chữ: không có người nói, đọc trong lúc chữ còn hiện
        return c["end"]
    key = str(wd)
    if key not in _VOCALS:
        x, sr = sf.read(wd / "audio/vocals.wav", dtype="float32")
        _VOCALS[key] = (x.mean(axis=1) if x.ndim > 1 else x, sr)
    x, sr = _VOCALS[key]
    a, b = int(c["start"] * sr), int(c["end"] * sr)
    seg = x[a:b]
    n = int(0.02 * sr)
    if len(seg) < n * 3:
        return c["speech_end"]
    db = 20 * np.log10(np.sqrt(np.mean(seg[: len(seg) // n * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)
    idx = np.where(db > db.max() - 20)[0]
    end = c["start"] + (idx[-1] + 1) * 0.02 if len(idx) else c["speech_end"]
    # chỉ cho kéo dài tối đa 0.8s sau mốc chữ cuối (kéo âm cuối), tránh tính nhầm tiếng vỗ tay / ồn nền
    return float(np.clip(end, c["speech_end"], min(c["end"], c["speech_end"] + 0.8)))


def tts_part(wd: Path, rows: list, k: int, pros: dict, total: float, draft: bool = False) -> dict:
    """Đọc 1 vế, khớp thời lượng, trả thông tin đo được (dùng cho cả step_tts và step_sync)."""
    s, j, c, text = rows[k]
    draft = draft and voice_for(wd, s["spk"])[0] == "vc"     # chỉ người nói dùng Seed-VC mới có bản nháp
    c = dict(c, speech_end=real_speech_end(wd, c))
    name = f"{s['id']:04}_{j}"
    raw, wav = wd / f"tts/{name}.mp3", wd / f"tts/{name}.wav"
    p = pros.get(s["id"], {})
    tmp = raw.with_name(raw.stem + ".new.mp3")
    try:
        synth(wd, text, s["spk"], tmp, p.get("rate_pct", 0), p.get("pitch_st", 0.0), draft=draft)
        os.replace(tmp, raw)                       # chỉ thay khi đọc xong trọn vẹn → lỗi thì âm thanh cũ còn nguyên
    finally:
        tmp.unlink(missing_ok=True)
    return measure_part(wd, rows, k, pros, total, draft)


def measure_part(wd: Path, rows: list, k: int, pros: dict, total: float, draft: bool = False) -> dict:
    """File tts/<vế>.mp3 đã có → khớp vào chỗ trống (tốc độ, âm lượng) thành .wav và đo độ khớp."""
    s, j, c, text = rows[k]
    c = dict(c, speech_end=real_speech_end(wd, c))
    name = f"{s['id']:04}_{j}"
    raw, wav = wd / f"tts/{name}.mp3", wd / f"tts/{name}.wav"
    p = pros.get(s["id"], {})
    nxt = rows[k + 1][2]["start"] if k + 1 < len(rows) else total
    avail = max(nxt - c["start"] - 0.05, 0.3)
    target = max(c["speech_end"] - c["start"], 0.3)
    speed = fit_to_slot(raw, wav, avail, p.get("gain_db", 0.0), target)
    raw_dur = duration(wav) * speed                            # độ dài câu đọc (đã cắt lặng) ở tốc độ gốc của TTS
    a, b = speech_span(wav)
    return {"id": s["id"], "part": j, "start": c["start"], "wav": wav.name, "text": text,
            "speed": round(speed, 2), "raw_dur": round(raw_dur, 2),
            "raw_speech": round((b - a) * speed, 2),           # thời lượng có tiếng ở tốc độ gốc của TTS
            "target": round(target, 2),
            "avail": round(avail, 2), "speech": round(b - a, 2),
            "fill": round((b - a) / target, 2), "overflow": round(max(b - avail, 0), 2), "draft": draft}


def free_gpu():
    """Trả VRAM sau các bước nghe (FunASR, SenseVoice) để Seed-VC / bước sau có đủ bộ nhớ GPU."""
    globals().pop("_SV", None)
    import gc
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def any_vc(wd: Path, rows: list) -> bool:
    return any(voice_for(wd, r[0]["spk"])[0] == "vc" for r in rows)


def tts_workers() -> int:
    """Số vế đọc song song: giọng gọi qua mạng (edge, ElevenLabs) chạy nhiều luồng; vc đọc bản gốc edge song song,
    phần đổi giọng trên GPU tự xếp hàng; Piper/VieNeu chạy trên máy nên giữ 1 luồng."""
    env = os.getenv("TTS_WORKERS")
    if env:
        return max(1, int(env))
    return {"edge": 3, "eleven": 3, "vc": 3, "piper": 3}.get(TTS_ENGINE, 1)   # Edge gọi dồn > 3 luồng hay bị chặn (1006)


def tts_parts(wd: Path, rows: list, ks: list[int], pros: dict, total: float, report: bool = True,
              draft: bool = False, span: tuple[float, float] = (0.0, 1.0), keep: list | None = None) -> dict[int, dict]:
    """Đọc nhiều vế cùng lúc (mỗi vế độc lập: chỉ cần mốc bắt đầu của vế sau).
    span: khoảng % của bước dành cho việc này (vd bước sync: 0.3→1.0 là phần đổi giọng).
    keep: manifest cũ — vế nào đọc lại lỗi thì GIỮ bản cũ (đánh dấu tts_error) thay vì làm dừng cả bước."""

    def got(k, f):
        try:
            return f()
        except Exception as e:  # noqa: BLE001
            if keep is None or k >= len(keep):
                raise
            print(f"  ! Không đọc lại được vế {k + 1} ({type(e).__name__}: {str(e)[:120]}) → giữ bản cũ", flush=True)
            return dict(keep[k], tts_error=f"{type(e).__name__}: {str(e)[:200]}")
    n = tts_workers()                              # nháp vc = 3 luồng: 6 luồng gọi dồn bị Microsoft chặn (lỗi 1006)
    lo, hi = span
    out = {}
    if n == 1 or len(ks) < 2:
        for k in ks:
            out[k] = got(k, lambda: tts_part(wd, rows, k, pros, total, draft))
            if report:
                progress(lo + (hi - lo) * len(out) / len(ks))
        return out
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(n) as ex:
        futs = {ex.submit(tts_part, wd, rows, k, pros, total, draft): k for k in ks}
        for f in as_completed(futs):
            out[futs[f]] = got(futs[f], f.result)
            if report:
                progress(lo + (hi - lo) * len(out) / len(ks))
    return out


SEEDVC_BATCH = int(os.getenv("SEEDVC_BATCH", "5"))          # số vế gộp vào 1 lần chạy Seed-VC (1 = tắt gộp)
SEEDVC_BATCH_SEC = float(os.getenv("SEEDVC_BATCH_SEC", "20"))  # tổng độ dài tối đa 1 lô (+ giọng mẫu ≤ 30s cửa sổ Seed-VC)
_BATCH_GAP = 0.35                                            # khoảng lặng chèn giữa các vế trong lô


def _load_mono(path: Path, sr: int = 22050) -> np.ndarray:
    tmp = Path(str(path) + ".22k.wav")
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", str(sr), tmp])
    x, _ = sf.read(tmp, dtype="float32")
    tmp.unlink()
    return x


def _vc_groups(wd: Path, rows: list, ks: list[int]) -> list[list[int]]:
    """Gom các vế liền nhau cùng giọng mẫu thành lô ≤ SEEDVC_BATCH vế và ≤ SEEDVC_BATCH_SEC giây."""
    groups, cur, cur_ref, cur_sec = [], [], None, 0.0
    for k in ks:
        s, j, *_ = rows[k]
        ref = voice_ref(wd, resolve_spk(wd, s["spk"]))
        sec = duration(wd / f"tts/{s['id']:04}_{j}.mp3") + _BATCH_GAP
        if cur and (ref != cur_ref or len(cur) >= SEEDVC_BATCH or cur_sec + sec > SEEDVC_BATCH_SEC):
            groups.append(cur)
            cur, cur_sec = [], 0.0
        cur.append(k)
        cur_ref, cur_sec = ref, cur_sec + sec
    if cur:
        groups.append(cur)
    return groups


def _vc_batch(wd: Path, rows: list, group: list[int]):
    """Đổi giọng cả lô trong 1 lần chạy Seed-VC: nối các vế (cách nhau khoảng lặng) → Seed-VC → cắt trả từng vế.
    Seed-VC giữ nguyên độ dài nên cắt theo mốc thời gian (có hiệu chỉnh tỉ lệ cho sai số vài ms)."""
    sr = 22050
    s0, j0, *_ = rows[group[0]]
    tmp = wd / f"tts/_lo_{s0['id']:04}_{j0}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    gap = np.zeros(int(_BATCH_GAP * sr), np.float32)
    pieces, spans, t = [], [], 0.0
    for k in group:
        s, j, *_ = rows[k]
        x = _load_mono(wd / f"tts/{s['id']:04}_{j}.mp3", sr)
        spans.append((t, t + len(x) / sr))
        pieces += [x, gap]
        t += (len(x) + len(gap)) / sr
    cat = np.concatenate(pieces)
    sf.write(tmp / "lo.wav", cat, sr)
    _seed_vc(tmp / "lo.wav", voice_ref(wd, resolve_spk(wd, s0["spk"])), tmp / "vc.wav")
    y, ysr = sf.read(tmp / "vc.wav", dtype="float32")
    if y.ndim > 1:
        y = y.mean(axis=1)
    scale = (len(y) / ysr) / (len(cat) / sr)
    fade = int(0.005 * ysr)
    for k, (a, b) in zip(group, spans):
        s, j, *_ = rows[k]
        piece = y[int(a * scale * ysr):int(b * scale * ysr)].copy()
        if len(piece) > 2 * fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)
            piece[:fade] *= ramp
            piece[-fade:] *= ramp[::-1]
        sf.write(str(wd / f"tts/{s['id']:04}_{j}.mp3"), piece, ysr, format="WAV")   # cùng tên file như vế lẻ
    shutil.rmtree(tmp, ignore_errors=True)


def finalize_voices(wd: Path, span: tuple[float, float] = (0.0, 1.0)) -> int:
    """Chế độ vc: các vế đang là giọng nháp Edge (đã khớp thời gian xong) → đổi giọng Seed-VC, MỖI VẾ ĐÚNG 1 LẦN.
    Gộp SEEDVC_BATCH vế liền nhau vào 1 lần chạy (giọng mẫu chỉ phải xử lý 1 lần cho cả lô → nhanh hơn ~2 lần).
    Seed-VC giữ nguyên độ dài câu nên thời gian đã khớp vẫn giữ. Trả số vế đã đổi."""
    mp = wd / "tts/manifest.json"
    if not mp.exists():
        return 0
    manifest = read_json(mp)
    ks = [k for k, m in enumerate(manifest) if m.get("draft")]
    if not ks:
        return 0
    rows = list(iter_parts(read_json(wd / "segments.vi.json"), include_overlays=False))
    if len(rows) != len(manifest):
        raise RuntimeError("segments.vi.json và tts/manifest.json lệch số vế — chạy lại bước tts")
    total, pros = duration(wd / "input.mp4"), load_prosody(wd)
    t0 = time.time()
    for k in ks:                                 # bản nháp Edge phải còn (vd bị xoá tay) — thiếu thì đọc lại
        s, j, c, text = rows[k]
        if not (wd / f"tts/{s['id']:04}_{j}.mp3").exists():
            p = pros.get(s["id"], {})
            synth(wd, text, s["spk"], wd / f"tts/{s['id']:04}_{j}.mp3", p.get("rate_pct", 0), 0.0, draft=True)
    groups = _vc_groups(wd, rows, ks) if SEEDVC_BATCH > 1 else [[k] for k in ks]
    print(f"  đổi giọng Seed-VC cho {len(ks)} vế trong {len(groups)} lần chạy "
          f"(gộp ≤{SEEDVC_BATCH} vế/lần, sau khi đã khớp thời gian)…", flush=True)
    lo, hi = span
    runs, n, queue = 0, 0, list(groups)

    def one(k):
        s, j, *_ = rows[k]
        raw = wd / f"tts/{s['id']:04}_{j}.mp3"
        src = raw.with_suffix(".edge.mp3")
        shutil.copy(raw, src)
        _seed_vc(src, voice_ref(wd, resolve_spk(wd, s["spk"])), raw)
        src.unlink()

    while queue:
        g = queue.pop(0)
        if len(g) > 1:
            try:
                _vc_batch(wd, rows, g)
                runs += 1
            except Exception as e:  # noqa: BLE001
                print(f"  ! Gộp vế lỗi ({type(e).__name__}: {str(e)[:160]}) → đổi giọng từng vế cho phần còn lại",
                      flush=True)
                queue = [[k] for k in g] + [[k] for grp in queue for k in grp]
                continue
        else:
            one(g[0])
            runs += 1
        for k in g:
            old = manifest[k]
            manifest[k] = measure_part(wd, rows, k, pros, total, draft=False)
            if old.get("tts_error"):              # giữ dấu "không đọc lại được" để hiện trong danh sách cần xem
                manifest[k]["tts_error"] = old["tts_error"]
        write_json(mp, manifest)                  # dừng giữa chừng → lần sau chỉ đổi các vế còn nháp
        n += len(g)
        progress(lo + (hi - lo) * n / len(ks))
    print(f"  ({len(ks)} vế đổi giọng trong {time.time() - t0:.0f}s, {runs} lần chạy Seed-VC)", flush=True)
    return len(ks)


def step_tts(wd: Path, force=False):
    print("[6] TTS tiếng Việt (từng vế, đặt đúng lúc người gốc nói)")
    if done(wd, "tts/manifest.json", force=force):
        return
    (wd / "tts").mkdir(exist_ok=True)
    rows = list(iter_parts(read_json(wd / "segments.vi.json"), include_overlays=False))
    total, pros = duration(wd / "input.mp4"), load_prosody(wd)
    t0 = time.time()
    draft = any_vc(wd, rows)
    if TTS_ENGINE in ("edge", "vc") or draft:
        print("  giọng đọc thường" + (" (bản đọc trước cho Seed-VC)" if draft else "") + ": "
              + ("VieNeu, chạy trên máy" if base_engine() == "vieneu"
                 else "Microsoft Edge" + (" — bật VieNeu (menu 5) để khỏi bị chặn" if TTS_BASE == "auto" else "")),
              flush=True)
    if draft:
        print("  đọc nháp bằng giọng thường để khớp thời gian; đổi giọng Seed-VC làm 1 lần ở cuối bước 6b")
    voices = {resolve_spk(wd, r[0]["spk"]): spk_voice(wd, resolve_spk(wd, r[0]["spk"])) for r in rows}
    if any(voices.values()):
        print("  giọng: " + ", ".join(f"người {k + 1} → {v or TTS_ENGINE}" for k, v in sorted(voices.items())))
    done_ = tts_parts(wd, rows, list(range(len(rows))), pros, total, draft=draft)
    manifest = [done_[k] for k in range(len(rows))]
    write_json(wd / "tts/manifest.json", manifest)
    print(f"  ({len(rows)} vế trong {time.time() - t0:.0f}s, {tts_workers()} luồng)")
    print(f"  → {len(manifest)} vế, giọng Việt lấp trung bình "
          f"{np.mean([m['fill'] for m in manifest]) * 100:.0f}% thời gian người gốc nói")


# ---------------------------------------------------------------- [6b] sync (AI reviewer khớp thời gian)
SYNC_MIN_FILL = 0.70           # giọng Việt phải lấp ≥70% thời gian người gốc nói vế đó
SYNC_MAX_OVERFLOW = 0.20       # không được đè sang vế sau quá 0.2s
SYNC_ROUNDS = 3


def _sync_status(m: dict) -> str:
    if m["overflow"] > SYNC_MAX_OVERFLOW:
        return "dài"
    if m["fill"] < SYNC_MIN_FILL:
        return "ngắn"
    return "ok"


def _sync_rewrite(bad: list[dict], rows: list, terms: dict, sheet: str = "") -> dict[int, str]:
    """AI reviewer: viết lại các vế lệch thời gian cho đúng số ký tự cần, giữ nghĩa, nối mạch với vế trước/sau."""
    items = []
    for k, m in bad:
        s, j, c, text = rows[k]
        # số ký tự cần: theo tốc độ đọc thật của chính vế này (raw), nhắm lấp ~90% thời gian gốc
        cps = len(text) / max(m.get("raw_speech") or m["raw_dur"], 0.2)   # chỉ tính phần có tiếng
        want = 0.9 * m["target"] if m["status"] == "ngắn" else min(0.9 * m["target"], m["avail"] * MAX_SPEEDUP * 0.95)
        items.append({"key": k, "spk": s["spk"], **({"who": s["who"], "to": s.get("to")} if s.get("who") else {}),
                      "zh": c["zh"], "vi": text, "len_now": len(text),
                      "len_target": max(3, int(want * cps)),
                      "can": "DÀI HƠN" if m["status"] == "ngắn" else "NGẮN HƠN",
                      "truoc": rows[k - 1][3] if k > 0 else "", "sau": rows[k + 1][3] if k + 1 < len(rows) else ""})
    prompt = prompts.render("sync_rewrite", WD, terms=terms, sheet=sheet or "(chưa có)", items=items)
    want = {k for k, _ in bad}
    out = {}
    try:
        rows = ask_json_array(prompt, kind="fast")
    except ValueError as e:
        print(f"  ! Không đọc được câu viết lại ({str(e)[:120]}) → giữ nguyên vòng này", flush=True)
        rows = []
    for t in rows:
        try:
            k = int(t.get("key"))
        except (TypeError, ValueError):
            continue
        if k in want and isinstance(t.get("vi"), str) and t["vi"].strip():
            out[k] = t["vi"].strip()
    return out


def _apply_text(segs: list, s_id: int, j: int, text: str):
    s = next(x for x in segs if x["id"] == s_id)
    parts = list(s.get("vi_parts") or [s["vi"]])
    if " ".join(parts) != s["vi"] or len(parts) != len(seg_clauses(s)):
        parts = [s["vi"]]
    parts[j] = text
    s["vi_parts"], s["vi"] = parts, " ".join(parts)


def step_sync(wd: Path, force=False):
    """Đo độ khớp từng vế → vế lệch thì AI reviewer viết lại → đọc lại → đo lại (tối đa SYNC_ROUNDS vòng).
    Kết quả: sync_report.json; vế vẫn lệch được đánh dấu needs_review cho người xem."""
    print("[6b] Kiểm tra & sửa đồng bộ (AI reviewer)")
    if done(wd, "sync_report.json", force=force):
        return
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    total, pros = duration(wd / "input.mp4"), load_prosody(wd)
    manifest = read_json(wd / "tts/manifest.json")
    history = []
    draft = any_vc(wd, list(iter_parts(read_json(wd / "segments.vi.json"), include_overlays=False)))
    hi = 0.3 if draft else 1.0                               # vc: 30% đầu là khớp thời gian (nhanh), 70% là đổi giọng
    for rnd in range(1, SYNC_ROUNDS + 1):
        segs = read_json(wd / "segments.vi.json")
        rows = list(iter_parts(segs, include_overlays=False))
        if len(rows) != len(manifest):                       # dữ liệu đổi từ ngoài → đọc lại toàn bộ
            done_ = tts_parts(wd, rows, list(range(len(rows))), pros, total, report=False, draft=draft)
            manifest = [done_[k] for k in range(len(rows))]
        for m in manifest:
            m["status"] = _sync_status(m)
        bad = [(k, m) for k, m in enumerate(manifest) if m["status"] != "ok"]
        history.append({"round": rnd, "bad": len(bad), "total": len(manifest)})
        progress(hi * rnd / (SYNC_ROUNDS + 0.5))
        print(f"  vòng {rnd}: {len(manifest) - len(bad)}/{len(manifest)} vế khớp"
              + (f" — sửa {len(bad)} vế ({sum(m['status'] == 'ngắn' for _, m in bad)} ngắn, "
                 f"{sum(m['status'] == 'dài' for _, m in bad)} dài)" if bad else ""))
        if not bad:
            break
        if rnd == SYNC_ROUNDS:
            break
        new = _sync_rewrite(bad, rows, terms, load_sheet(wd))
        trial = json.loads(json.dumps(segs))                 # đọc thử câu mới trước, chưa ghi vào bản dịch
        for k, text in new.items():
            s, j, c, _ = rows[k]
            _apply_text(trial, s["id"], j, text)
        res = tts_parts(wd, list(iter_parts(trial, include_overlays=False)), list(new), pros, total, report=False, draft=draft,
                        keep=manifest)
        for k, m in res.items():
            if m.get("tts_error"):                           # đọc lỗi → giữ cả chữ lẫn âm thanh cũ (luôn khớp nhau)
                manifest[k] = m
                continue
            s, j, c, _ = rows[k]
            _apply_text(segs, s["id"], j, new[k])
            manifest[k] = m
        write_json(wd / "segments.vi.json", segs)
        write_json(wd / "tts/manifest.json", manifest)
    write_json(wd / "tts/manifest.json", manifest)
    if finalize_voices(wd, span=(hi, 1.0)):
        manifest = read_json(wd / "tts/manifest.json")       # độ dài sau đổi giọng (gần như y nguyên bản nháp)
    for m in manifest:
        m["status"] = _sync_status(m)
    write_json(wd / "tts/manifest.json", manifest)
    review = [{"id": m["id"], "part": m["part"], "start": m["start"], "text": m["text"],
               "status": m["status"] if m["status"] != "ok" else "không đọc lại được",
               "fill": m["fill"], "overflow": m["overflow"], **({"tts_error": m["tts_error"]} if m.get("tts_error") else {})}
              for m in manifest if m["status"] != "ok" or m.get("tts_error")]
    fills = np.array([m["fill"] for m in manifest])
    report = {"rounds": history, "parts": len(manifest), "ok": len(manifest) - len(review),
              "fill_mean": round(float(fills.mean()), 2), "needs_review": review}
    write_json(wd / "sync_report.json", report)
    print(f"  → khớp {report['ok']}/{report['parts']} vế, lấp trung bình {report['fill_mean'] * 100:.0f}%"
          + (f"; {len(review)} vế cần người xem (sync_report.json → needs_review)" if review else ""))


# ---------------------------------------------------------------- [7] mix
def build_voice_track(wd: Path, total: float) -> Path:
    track = np.zeros(int(total * SR) + SR, dtype=np.float32)
    for m in read_json(wd / "tts/manifest.json"):
        audio, _ = sf.read(wd / "tts" / m["wav"], dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        a = int(m["start"] * SR)
        b = min(a + len(audio), len(track))
        track[a:b] += audio[: b - a]
    track = _soft_limit(track)                   # 2 vế chồng nhau → nén đỉnh mềm, không cắt cứng gây rè
    out = wd / "audio/voice_vi.wav"
    sf.write(out, track, SR, subtype="FLOAT")
    return out


MIX_LUFS = float(os.getenv("MIX_LUFS") or "-14")           # độ to cuối (TikTok/Douyin/YouTube ≈ -14 LUFS)
VOICE_GAIN = float(os.getenv("VOICE_GAIN") or "1.6")       # giọng Việt so với nhạc nền
DUCK_RATIO = float(os.getenv("DUCK_RATIO") or "3")         # nhạc nền tự nhỏ khi có lời (≈ -9 dB); 1 = tắt


def _loudnorm_measure(inputs: list, graph: str) -> dict | None:
    """Lượt 1 của loudnorm: đo độ to thật của bản trộn để lượt 2 chỉnh tuyến tính (không bơm/nén âm lượng)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", *inputs, "-filter_complex",
           graph + f",loudnorm=I={MIX_LUFS}:TP=-1.5:LRA=11:print_format=json[out]", "-map", "[out]", "-f", "null", "-"]
    r = subprocess.run(list(map(str, cmd)), capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr or "")
    if r.returncode != 0 or not m:
        return None
    try:
        d = json.loads(m.group(0))
        return d if all(k in d for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")) \
            and "inf" not in d["input_i"] else None
    except ValueError:
        return None


def step_mix(wd: Path, orig_voice_vol: float, force=False):
    print("[7] Trộn audio")
    if finalize_voices(wd):                      # còn vế giọng nháp (vd tắt bước sync) → đổi giọng trước khi trộn
        force = True
    if done(wd, "audio/final.wav", force=force):
        return
    voice = build_voice_track(wd, duration(wd / "input.mp4"))
    inputs = ["-i", wd / "audio/no_vocals.wav", "-i", voice]
    if DUCK_RATIO > 1:   # giọng Việt điều khiển bộ nén nhạc nền: có lời → nhạc nhỏ xuống, hết lời → to lại
        mix = (f"[1:a]volume={VOICE_GAIN},asplit=2[vi][sc];"
               f"[0:a][sc]sidechaincompress=threshold=0.04:ratio={DUCK_RATIO}:attack=20:release=350[bg];")
    else:
        mix = f"[0:a]volume=1.0[bg];[1:a]volume={VOICE_GAIN}[vi];"
    labels = "[bg][vi]"
    if orig_voice_vol > 0 and (wd / "audio/vocals.wav").exists():   # kiểu thuyết minh: vẫn nghe tiếng gốc rất nhỏ
        inputs += ["-i", wd / "audio/vocals.wav"]
        mix += f"[2:a]volume={orig_voice_vol}[og];"
        labels += "[og]"
    n = labels.count("[")
    mix += f"{labels}amix=inputs={n}:duration=first:normalize=0"
    m = _loudnorm_measure(inputs, mix)
    if m:
        ln = (f"loudnorm=I={MIX_LUFS}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
              f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    else:
        print("  ! không đo được độ to bản trộn → chuẩn hoá 1 lượt", flush=True)
        ln = f"loudnorm=I={MIX_LUFS}:TP=-1.5:LRA=11"
    sh(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", f"{mix},{ln}[out]",
        "-map", "[out]", "-ar", SR, wd / "audio/final.wav"])


# ---------------------------------------------------------------- [8] render
def video_encoder() -> list[str]:
    """Mã hoá video bằng GPU NVIDIA (h264_nvenc) nếu có — nhanh hơn CPU nhiều lần; không thì libx264.
    Thử NVENC kể cả khi torch không thấy GPU (mã hoá video không cần torch); không dùng được thì ghi rõ lý do."""
    global _ENC
    if _ENC is None:
        hq = os.getenv("VIDEO_QUALITY", "high") != "fast"     # high: chậm hơn ~2x nhưng nét hơn, ít vỡ khối
        _ENC = ["-c:v", "libx264", "-preset", "medium" if hq else "veryfast", "-crf", "18" if hq else "20"]
        why = ""
        if os.getenv("VIDEO_ENCODER", "auto") == "cpu" or DEVICE == "cpu" and os.getenv("DEVICE"):
            why = "đã chọn mã hoá bằng CPU (VIDEO_ENCODER=cpu / DEVICE=cpu)"
        else:
            nv = ["-c:v", "h264_nvenc", "-preset", "p6" if hq else "p4", "-tune", "hq",
                  "-rc", "vbr", "-cq", "19" if hq else "21", "-b:v", "0"]
            # thử mã hoá 1 khung thật với đúng tuỳ chọn sẽ dùng: có encoder chưa chắc driver hỗ trợ;
            # ffmpeg/driver cũ không hiểu -tune hq → thử lại không có nó
            for cand in (nv, nv[:4] + nv[6:]):
                try:
                    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                        "color=c=black:s=640x360:d=0.1", *cand, "-f", "null", "-"],
                                       capture_output=True, text=True, timeout=30)
                except Exception as e:  # noqa: BLE001
                    why = f"không chạy được ffmpeg để thử NVENC ({type(e).__name__})"
                    break
                if r.returncode == 0:
                    _ENC, why = cand, ""
                    break
                why = nvenc_reason(r.stderr)
        _ENC += ["-pix_fmt", "yuv420p"]                         # 10-bit / 4:4:4 → điện thoại, TikTok mở được
        print(f"  mã hoá video: {' '.join(_ENC[1:6])}" + (f" — không dùng GPU NVIDIA: {why}" if why else ""))
    return _ENC


def nvenc_reason(err: str) -> str:
    """Lỗi ffmpeg khi thử h264_nvenc → lý do dễ hiểu."""
    e = err or ""
    m = re.search(r"Required:\s*([\d.]+)\s*Found:\s*([\d.]+)", e)
    if m or re.search(r"nvenc API version|minimum required Nvidia driver", e, re.I):
        need = f" (ffmpeg cần NVENC API {m.group(1)}, driver đang có {m.group(2)})" if m else ""
        return "driver NVIDIA quá cũ so với ffmpeg" + need + " → cập nhật driver NVIDIA bản mới nhất"
    if re.search(r"Cannot load (nvcuda|libcuda|nvEncodeAPI|libnvidia-encode)", e, re.I):
        return "không tải được thư viện NVENC của driver → máy không có card NVIDIA, hoặc driver chưa cài đúng"
    if re.search(r"No capable devices found|OpenEncodeSessionEx failed|unsupported device|no NVENC capable", e, re.I):
        return ("card NVIDIA này không có bộ mã hoá video NVENC (vd dòng MX, GT 1030) hoặc đang bị app khác chiếm hết "
                "phiên mã hoá")
    if re.search(r"Unknown encoder|Encoder not found", e, re.I):
        return "bản ffmpeg đang dùng không có h264_nvenc → cập nhật ffmpeg (menu cài đặt)"
    lines = [x for x in e.strip().splitlines() if x.strip()]
    first = next((x for x in lines if "nvenc" in x.lower()), lines[0] if lines else "không rõ")
    return "thử NVENC lỗi: " + re.sub(r"^\[[^]]*\]\s*", "", first)[:160]


_ENC = None


SUB_FONT = os.getenv("SUB_FONT", "")      # trống = Be Vietnam Pro (đi kèm app); hoặc tên font đã cài, vd Arial
_FONT_FILE = paths.ROOT / "web" / "fonts" / "BeVietnamPro-SemiBold.ttf"


def subtitle_font(wd: Path) -> tuple[str, str]:
    """(tên font, thư mục font tương đối với wd hoặc ""). Chép font vào thư mục dự án để đường dẫn đưa cho
    ffmpeg không có ổ đĩa / dấu cách / dấu tiếng Việt (filter subtitles khó escape trên Windows)."""
    if SUB_FONT or not _FONT_FILE.exists():
        return SUB_FONT or "Arial", ""
    (wd / "fonts").mkdir(exist_ok=True)
    dst = wd / "fonts" / _FONT_FILE.name
    if not dst.exists():
        shutil.copy2(_FONT_FILE, dst)
    return "Be Vietnam Pro SemiBold", "fonts"


def render_vf(wd: Path, w: int, h: int) -> str:
    """Filter xuất video: làm mờ chữ Trung + in phụ đề Việt."""
    # cỡ chữ theo khung hình: ~5.5% chiều cao, khung dọc hẹp thì theo bề ngang (≈ 22 ký tự/dòng)
    em = min(h * 0.055, w * 0.05) * SUB_SCALE
    size = em / 0.65 / (h / 288)       # libass: cỡ em ≈ 0.65 × FontSize, toạ độ cao 288
    font, fdir = subtitle_font(wd)
    style = (f"FontName={font},FontSize={size:.1f},BorderStyle=1,Outline={max(size * 0.09, 1):.1f},"
             f"Shadow={max(size * 0.06, 0.6):.1f},OutlineColour=&H00101010,BackColour=&H96000000,"
             f"MarginL=12,MarginR=12,MarginV=24")
    vf = cover_filter(wd, style, w, h)
    if fdir:                           # font đi kèm app: máy không cài font nào có đủ dấu tiếng Việt vẫn đẹp
        vf = vf.replace("subtitles=vi.srt:", f"subtitles=vi.srt:fontsdir={fdir}:")
    if (wd / "vi.ass").exists() and meme_mode(wd):     # meme: có dòng in đúng chỗ riêng → bản ASS
        vf = vf.replace("subtitles=vi.srt:", "subtitles=vi.ass:")
    return vf


def step_render(wd: Path, burn_subs: bool, force=False, subs_only: bool = False):
    print("[8] Xuất video" + (" (chỉ phụ đề, giữ nguyên tiếng gốc)" if subs_only else ""))
    if done(wd, "output.mp4", force=force):
        return
    if subs_only:                               # không lồng tiếng: tiếng gốc giữ nguyên, phụ đề Việt in vào hình
        burn_subs = True
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4",
               "-map", "0:v", "-map", "0:a?", "-c:a", "copy"]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "input.mp4", "-i", wd / "audio/final.wav",
               "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    if burn_subs:
        w, h = map(int, subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0", "input.mp4"], capture_output=True, text=True, cwd=wd).stdout.strip().split(","))
        cmd += ["-vf", render_vf(wd, w, h), *video_encoder()]
    else:
        cmd += ["-c:v", "copy"]
    cmd += ["-movflags", "+faststart", "output.mp4"]          # xem online / đăng lên mạng phát được ngay
    # chạy trong thư mục job để filter subtitles đọc đường dẫn tương đối, tránh lỗi escape
    cmd = [c if not isinstance(c, Path) else c.relative_to(wd) for c in cmd]
    print("  $", " ".join(map(str, cmd))[:160])
    total = duration(wd / "input.mp4") or 1
    cmd = cmd[:-1] + ["-progress", "pipe:1", "-nostats", cmd[-1]]
    ok, err = run_ffmpeg_progress(cmd, wd, total)
    if not ok and "h264_nvenc" in cmd:
        # GPU treo / lỗi giữa chừng (driver, app khác chiếm NVENC, hết VRAM...) → làm lại bằng CPU, không bỏ job
        global _ENC
        print(f"  ! Mã hoá bằng GPU NVIDIA hỏng ({err}) → thử lại bằng CPU (libx264). "
              "Muốn luôn dùng CPU: đặt VIDEO_ENCODER=cpu trong .env")
        i = cmd.index("-c:v")
        j = cmd.index("-pix_fmt")
        _ENC = None
        os.environ["VIDEO_ENCODER"] = "cpu"
        cmd = cmd[:i] + video_encoder()[:-2] + cmd[j:]
        ok, err = run_ffmpeg_progress(cmd, wd, total)
    if not ok and "-vf" in cmd and "alphamerge" in cmd[cmd.index("-vf") + 1]:
        # cách làm mờ nhanh không chạy trên máy này → kiểu cũ (geq): chậm hơn, chắc ăn
        global BLUR_MODE
        print(f"  ! Xuất video vẫn hỏng ({err}) → thử lại với cách làm mờ cũ (chậm hơn). "
              "Muốn luôn dùng cách này: đặt BLUR_MODE=geq trong .env")
        BLUR_MODE = "geq"
        k = cmd.index("-vf") + 1
        w, h = video_size(wd)
        cmd[k] = render_vf(wd, w, h)
        ok, err = run_ffmpeg_progress(cmd, wd, total)
        if ok:
            print("  ✓ Xuất được với cách làm mờ cũ — máy này nên đặt BLUR_MODE=geq trong .env")
    if not ok:
        raise RuntimeError(f"ffmpeg (xuất video) lỗi: {err}")


RENDER_STALL_SEC = float(os.getenv("RENDER_STALL_SEC", "180"))
RENDER_START_SEC = float(os.getenv("RENDER_START_SEC", "90"))   # chưa ra nổi khung hình đầu tiên quá lâu → treo


def run_ffmpeg_progress(cmd: list, wd: Path, total: float) -> tuple[bool, str]:
    """Chạy ffmpeg có -progress pipe:1, cập nhật %. Quá RENDER_STALL_SEC giây không nhích → coi là treo, dừng.
    Trả (thành công, lý do lỗi)."""
    import queue
    log = wd / "render_ffmpeg.log"
    with open(log, "w", encoding="utf-8", errors="replace") as ef:
        p = subprocess.Popen(list(map(str, cmd)), cwd=wd, stdout=subprocess.PIPE, stderr=ef, text=True)
        q: "queue.Queue[str | None]" = queue.Queue()

        def pump():
            for ln in p.stdout:
                q.put(ln)
            q.put(None)
        threading.Thread(target=pump, daemon=True).start()
        last, t_last, stalled = -1, time.time(), False
        while True:
            try:
                line = q.get(timeout=5)
            except queue.Empty:
                line = ""
            if line is None:
                break
            if line.startswith("out_time_us=") and line.strip().split("=")[1].isdigit():
                us = int(line.strip().split("=")[1])
                if us > last:                      # ffmpeg báo "out_time_us=..." → % đã xuất
                    last, t_last = us, time.time()
                    progress(us / 1e6 / total)
            if time.time() - t_last > (RENDER_STALL_SEC if last > 0 else RENDER_START_SEC):
                stalled = True
                p.kill()
                break
        rc = p.wait()
    tail = [x for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    if stalled:
        return False, f"treo {int(RENDER_STALL_SEC if last > 0 else RENDER_START_SEC)} giây không nhích ở {last / 1e6 if last > 0 else 0:.0f}s" + \
            (f"; {tail[-1][:200]}" if tail else "")
    if rc != 0:
        return False, f"mã {rc}" + (f": {tail[-1][:200]}" if tail else "")
    return True, ""


# ---------------------------------------------------------------- main
# ---------------------------------------------------------------- [9] đóng gói (tiêu đề, mô tả, hashtag)
def step_package(wd: Path, force=False):
    """AI phụ (vd ChatGPT Go) viết tiêu đề / mô tả / hashtag tiếng Việt từ bản dịch → package.json."""
    print("[9] Viết tiêu đề, mô tả, hashtag")
    if done(wd, "package.json", force=force):
        return
    segs = read_json(wd / "segments.vi.json")
    script = "\n".join(s.get("vi", "") for s in segs)[:6000]
    st = read_json(wd / "state.json") if (wd / "state.json").exists() else {}
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    prompt = prompts.render("package", WD, name=st.get("name", ""), terms=terms, script=script)
    try:
        text = llm(prompt, kind="light")
        pkg = parse_json_object(text)
    except Exception as e:  # noqa: BLE001  — bước phụ: hỏng thì vẫn giữ video, tiêu đề sửa tay lúc duyệt
        print(f"  ! Không viết được tiêu đề/mô tả ({type(e).__name__}: {str(e)[:200]}). Sửa tay lúc duyệt.")
        return
    pkg["title"] = (pkg.get("titles") or [st.get("name", "")])[0]
    pkg["hashtags"] = [h if h.startswith("#") else "#" + h for h in pkg.get("hashtags", [])]
    write_json(wd / "package.json", pkg)
    print(f"  → {pkg['title']}")


def log_environment(a):
    """Đầu mỗi lần chạy: ghi máy / phiên bản / cấu hình vào nhật ký (không ghi API key) để tra lỗi."""
    import platform
    info = [f"Python {platform.python_version()} · {platform.system()} {platform.release()}", f"Thiết bị: {DEVICE}"]
    try:
        import torch
        info.append(f"torch {torch.__version__}" + (f" · GPU {torch.cuda.get_device_name(0)} "
                    f"{torch.cuda.get_device_properties(0).total_memory / 2**30:.0f}GB" if torch.cuda.is_available() else ""))
    except Exception:  # noqa: BLE001
        info.append("torch: chưa cài")
    try:
        v = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split("\n")[0]
        info.append(v.replace("ffmpeg version", "ffmpeg").split(" Copyright")[0])
    except Exception:  # noqa: BLE001
        info.append("ffmpeg: KHÔNG TÌM THẤY")
    info.append(f"Giọng: {TTS_ENGINE}{' / ' + a.voice if getattr(a, 'voice', None) else ''} · AI chính: {os.getenv('LLM_PROVIDER', 'anthropic')}"
                + (f" · AI phụ: {os.getenv('LLM_LIGHT_PROVIDER')}" if os.getenv("LLM_LIGHT_PROVIDER") else ""))
    info.append(f"Tuỳ chọn: {' '.join(sys.argv[2:])}")
    print("ℹ " + "\nℹ ".join(info), flush=True)


# ---------------------------------------------------------------- chạy song song các bước không phụ thuộc nhau
_TL = threading.local()


class _SplitOut:
    """stdout dùng chung: luồng chạy nền ghi vào bộ đệm riêng (in ra lúc tới lượt bước đó), luồng chính in thẳng.
    → nhật ký và thanh % vẫn theo đúng thứ tự từng bước."""

    def __init__(self, real):
        self.real = real

    def write(self, text):
        buf = getattr(_TL, "buf", None)
        if buf is not None:
            buf.append(text)
            return len(text)
        return self.real.write(text)

    def flush(self):
        if getattr(_TL, "buf", None) is None:
            self.real.flush()

    def __getattr__(self, name):
        return getattr(self.real, name)


def parallel_plan(names: list[str]) -> tuple[list[str], dict]:
    """Thứ tự chạy + bước nào chạy nền, bắt đầu sau bước nào (None = ngay từ đầu).
    - hardsub (OCR, CPU) chạy cùng lúc separate + asr (GPU); dời điểm chờ xuống sau asr.
    - terms (gọi Claude qua mạng) chạy cùng lúc prosody + voices (GPU/CPU); chờ trước translate.
      (translate không song song được với prosody: bản dịch dùng nhãn cảm xúc của prosody.)
    - package (AI phụ viết tiêu đề) chạy ngay sau translate, cùng lúc tts → render."""
    order, bg = list(names), {}
    if os.getenv("PARALLEL_STEPS", "1") == "0":
        return order, bg
    if "hardsub" in order and "asr" in order and order.index("hardsub") < order.index("asr"):
        order.remove("hardsub")
        order.insert(order.index("asr") + 1, "hardsub")
        bg["hardsub"] = "ingest" if "ingest" in order else None
    if "terms" in order and "prosody" in order and order.index("prosody") < order.index("terms"):
        order.remove("terms")
        order.insert(order.index("translate") if "translate" in order else len(order), "terms")
        deps = [x for x in ("asr", "hardsub", "screen") if x in order and order.index(x) < order.index("prosody")]
        bg["terms"] = max(deps, key=order.index) if deps else None
    if "package" in order and "translate" in order and order.index("translate") < order.index("package"):
        bg["package"] = "translate"              # tiêu đề/mô tả chỉ cần bản dịch → viết trong lúc lồng tiếng, xuất video
    return order, bg


STEPS = ["ingest", "separate", "hardsub", "asr", "screen", "prosody", "voices", "terms", "translate", "tts", "sync", "subtitle", "mix", "render", "package"]
REBUILD = ["tts", "sync", "subtitle", "mix", "render"]     # chạy lại sau khi sửa tay segments.vi.json
SUBS_SKIP = {"voices", "tts", "sync", "mix"}             # --subs-only: chỉ phụ đề, không lồng tiếng
SCREEN_SKIP = {"separate", "asr", "prosody", "voices"}   # --text-from screen: lời lấy từ chữ, không cần nghe
SCREEN_VOICES = os.getenv("SCREEN_VOICES", "1") != "0"    # lời từ chữ: vẫn tách + nghe giọng để biết ai nói câu nào


def main():
    p = argparse.ArgumentParser(description="Video tiếng Trung → thuyết minh tiếng Việt")
    p.add_argument("src", help="file mp4 hoặc URL (Douyin/Bilibili/YouTube…)")
    p.add_argument("--out", default="jobs/job01", help="thư mục job")
    p.add_argument("--glossary", help="file JSON {\"师父\": \"sư phụ\", ...}")
    p.add_argument("--orig-voice-vol", type=float, default=0.12,
                   help="âm lượng giọng gốc (0 = bỏ hẳn, ~0.1-0.15 = kiểu thuyết minh)")
    p.add_argument("--burn-subs", action="store_true", help="in cứng phụ đề Việt vào video")
    p.add_argument("--cookies-from-browser", help="vd: firefox — lấy cookie từ trình duyệt cho yt-dlp")
    p.add_argument("--cookies", help="file cookies.txt (Netscape) hoặc chuỗi cookie — dùng khi tải Douyin")
    p.add_argument("--ai", choices=["chatgpt"], help="dùng ChatGPT/Codex làm AI chính cho lần chạy này; mặc định dùng cấu hình trong Cài đặt")
    p.add_argument("--only", choices=STEPS, help="chỉ chạy 1 bước (để test từng phần)")
    p.add_argument("--steps", help="chạy các bước chỉ định, cách nhau dấu phẩy, vd: tts,sync,render")
    p.add_argument("--until", choices=STEPS, help="chạy từ đầu tới bước này rồi dừng (vd: translate để xem bản dịch trước)")
    p.add_argument("--force", action="store_true", help="chạy lại kể cả khi đã có output")
    p.add_argument("--rebuild", action="store_true",
                   help="sau khi sửa tay segments.vi.json: làm lại phụ đề + TTS + mix + render")
    p.add_argument("--no-review", action="store_true", help="bỏ lượt soát bản dịch (rẻ hơn, kém hơn)")
    p.add_argument("--no-sync", action="store_true", help="bỏ bước AI kiểm tra & sửa đồng bộ thời gian")
    p.add_argument("--single-speaker", action="store_true",
                   help="cả video chỉ 1 người nói: bỏ qua phân tích nhân vật, dùng 1 giọng cho mọi câu")
    p.add_argument("--text-from", choices=["auto", "speech", "screen"], default="auto",
                   help="lấy lời để dịch từ: auto (giọng nói; video không có lời nói mà có chữ Trung thì tự đọc chữ) | "
                        "speech (giọng nói) | screen (chữ Trung in trên video)")
    p.add_argument("--meme", action="store_true",
                   help="video meme / toàn chữ: lời lấy từ chữ trên hình, chữ Việt in đè đúng chỗ chữ Trung, kiểu chữ meme")
    p.add_argument("--subs-only", action="store_true",
                   help="chỉ dịch + in phụ đề tiếng Việt, giữ nguyên tiếng gốc (bỏ giọng mẫu, lồng tiếng, khớp thời gian, trộn âm)")
    p.add_argument("--tts", choices=["edge", "piper", "clone", "eleven", "vc"], default="edge",
                   help="edge: giọng Microsoft | piper: offline | clone: VieNeu clone giọng từng người | "
                        "eleven: ElevenLabs clone giọng từng người (cần ELEVENLABS_API_KEY) | "
                        "vc: TTS + Seed-VC đổi sang giọng người gốc (cần GPU)")
    p.add_argument("--voice", help="giọng chung cho cả video, mã trong voices_lib (vd preset:be-gai, google, "
                                   "edge:vi-VN-HoaiMyNeural). Giọng riêng từng người: speakers.json → \"tts\"")
    a = p.parse_args()
    if a.ai == "chatgpt":
        os.environ["LLM_PROVIDER"] = "codex"
    global TTS_ENGINE, DEFAULT_VOICE, SINGLE_SPEAKER, TEXT_FROM, MEME, SUBS_ONLY
    TTS_ENGINE = a.tts
    SUBS_ONLY = a.subs_only
    MEME = a.meme
    TEXT_FROM = "screen" if MEME else a.text_from
    SINGLE_SPEAKER = a.single_speaker
    DEFAULT_VOICE = a.voice or None
    if TTS_ENGINE == "vc" and _seedvc_python() == sys.executable:      # không thấy venv của Seed-VC
        print("! Chưa cài Seed-VC (mục Thành phần) → tạm dùng giọng edge. Cài xong bấm Làm lại giọng + video.")
        TTS_ENGINE = "edge"

    wd = Path(a.out)
    wd.mkdir(parents=True, exist_ok=True)
    global WD
    WD = wd                                    # ai.prompts lấy prompt riêng của dự án (nếu có) từ thư mục này
    glossary = read_json(Path(a.glossary)) if a.glossary else {}

    run = {
        "ingest":    lambda f: step_ingest(a.src, wd, a.cookies_from_browser, f, a.cookies),
        "separate":  lambda f: step_separate(wd, f, dub=a.orig_voice_vol == 0),
        "hardsub":   lambda f: step_hardsub(wd, f),
        "asr":       lambda f: (step_asr(wd, f), free_gpu()),
        "screen":    lambda f: step_screen(wd, f),
        "prosody":   lambda f: (step_prosody(wd, f), free_gpu()),
        "voices":    lambda f: step_voices(wd, f),
        "terms":     lambda f: step_terms(wd, glossary, f),
        "translate": lambda f: step_translate(wd, not a.no_review, f),
        "subtitle":  lambda f: step_subtitle(wd, f),
        "tts":       lambda f: step_tts(wd, f),
        "sync":      lambda f: None if a.no_sync else step_sync(wd, f),
        "mix":       lambda f: step_mix(wd, a.orig_voice_vol, f),
        "render":    lambda f: step_render(wd, a.burn_subs, f, a.subs_only),
        "package":   lambda f: step_package(wd, f),
    }
    log_environment(a)
    free = paths.disk_free_gb(wd)
    print(f"ℹ Ổ chứa dự án còn trống {free:.1f} GB · file tạm: {paths.TMP}", flush=True)
    if free < 3:
        raise SystemExit(f"✖ Ổ đĩa chứa app chỉ còn {free:.1f} GB trống (cần ít nhất 3 GB để tải model và xử lý video). "
                         "Dọn bớt rồi chạy lại.")

    def run_steps(names: list[str], force: bool) -> list:
        """Chạy từng bước; mỗi bước ghi ✓ + thời gian, lỗi thì ghi ✖ + traceback đầy đủ rồi dừng.
        Bước nào chạy được song song (parallel_plan) thì chạy nền, tới lượt mới in nhật ký của nó."""
        import traceback
        if a.only:
            order, bg = list(names), {}
        else:
            order, bg = parallel_plan(names)
        if bg and not isinstance(sys.stdout, _SplitOut):
            sys.stdout = _SplitOut(sys.stdout)
        print("@@PLAN " + ",".join(order), flush=True)
        jobs = {}

        def background(name, box):
            _TL.buf = box["buf"]
            try:
                run[name](force)
            except BaseException as e:  # noqa: BLE001
                box["err"] = (e, traceback.format_exc().rstrip())
            box["t1"] = time.time()

        def launch(after):
            for name, trig in bg.items():
                if trig == after and name not in jobs:
                    box = {"buf": [], "err": None, "t0": time.time(), "t1": None}
                    box["th"] = threading.Thread(target=background, args=(name, box), daemon=True, name=name)
                    box["th"].start()
                    jobs[name] = box

        launch(None)
        timings = []
        for name in order:
            t0 = time.time()
            _P["v"] = -1.0
            box = jobs.get(name)
            try:
                if box:
                    box["th"].join()
                    sys.stdout.real.write("".join(box["buf"]))
                    sys.stdout.flush()
                    if box["err"]:
                        e, tb = box["err"]
                        print(f"✖ LỖI ở bước {name} sau {box['t1'] - box['t0']:.0f}s: {type(e).__name__}: {e}", flush=True)
                        print(tb, flush=True)
                        raise SystemExit(1)
                else:
                    run[name](force)
            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:  # noqa: BLE001
                print(f"✖ LỖI ở bước {name} sau {time.time() - t0:.0f}s: {type(e).__name__}: {e}", flush=True)
                print(traceback.format_exc().rstrip(), flush=True)
                raise SystemExit(1)
            if box:
                took, waited = box["t1"] - box["t0"], time.time() - t0
                timings.append((name, took))
                print(f"✓ {name} xong ({took:.1f}s, chạy song song — phải chờ thêm {waited:.1f}s)", flush=True)
            else:
                timings.append((name, time.time() - t0))
                print(f"✓ {name} xong ({time.time() - t0:.1f}s)", flush=True)
            launch(name)
        return timings

    def plan(names: list[str]) -> list[str]:
        skip = (SUBS_SKIP if a.subs_only else set()) | (SCREEN_SKIP if TEXT_FROM == "screen" else set())
        if TEXT_FROM == "screen" and not MEME and SCREEN_VOICES:     # vẫn nghe giọng để biết câu chữ nào ai nói
            skip -= {"separate", "asr"}
        return [n for n in names if n not in skip]

    if MEME:
        print("ℹ Video meme: lấy lời từ chữ trên hình, in chữ Việt đè đúng chỗ chữ Trung", flush=True)
    if TEXT_FROM == "screen":
        print("ℹ Lấy lời từ chữ Trung trên video: " + ("vẫn nghe giọng để biết ai nói câu nào; bỏ đo ngữ điệu, giọng mẫu"
              if SCREEN_VOICES and not MEME else "bỏ tách giọng, nhận dạng lời nói, đo ngữ điệu, giọng mẫu"), flush=True)
    if a.subs_only:
        print("ℹ Chế độ chỉ phụ đề: bỏ giọng mẫu, lồng tiếng, khớp thời gian, trộn âm — giữ nguyên tiếng gốc"
              + ("; có phụ đề Trung in sẵn thì chữ Việt theo đúng từng dòng chữ gốc" if SUBS_FOLLOW_SCREEN and not MEME else ""),
              flush=True)
    if a.rebuild:
        names = plan(REBUILD)
        timings = run_steps(names, True)
    else:
        if a.only:
            names = [a.only]
        elif a.steps:
            bad = [x for x in a.steps.split(",") if x not in STEPS]
            if bad:
                raise SystemExit(f"Bước không hợp lệ: {bad}. Các bước: {', '.join(STEPS)}")
            names = [x for x in STEPS if x in a.steps.split(",")]          # luôn chạy theo đúng thứ tự
        else:
            names = STEPS[:STEPS.index(a.until) + 1] if a.until else STEPS
        names = plan(names)
        if not names:
            raise SystemExit("Chế độ chỉ phụ đề không có bước nào trong số đã chọn để chạy.")
        timings = run_steps(names, a.force)
    slow = [f"{n} {t:.0f}s" for n, t in timings if t >= 1]
    if slow:
        print(f"⏱ Thời gian: {', '.join(slow)} — tổng {sum(t for _, t in timings):.0f}s")
    if names[-1] not in ("render", "package"):
        print(f"\n✅ Xong các bước: {', '.join(names)}")
        return
    print(f"\n✅ Xong: {wd / 'output.mp4'}")


if __name__ == "__main__":
    main()
