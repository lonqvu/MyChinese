"""[2b] Dò chữ Trung in trên hình (OCR): dải phụ đề in cứng, chữ khác trên hình (meme, nhãn), màu chữ."""
import shutil
from pathlib import Path

import numpy as np

from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.config import MEME_FPS, OVERLAY_MIN_H, SUB_MATCH_STYLE
from douyin_dub.pipeline.mode import screen_mode
from douyin_dub.pipeline.util import done, HAN, han_count, note_dropped, progress, read_json, same_line, sh, write_json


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
    (wd / "dropped.json").unlink(missing_ok=True)      # đọc chữ lại từ đầu → danh sách chữ đã bỏ cũng làm lại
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
        if (cy >= H * 0.70 and not cfg.MEME) or han_count(text) < (1 if cfg.MEME else 2):   # meme: cả chữ 1 ký tự ("我")
            continue
        # meme: chữ có thể chạy → nhận là cùng dòng nếu cùng chữ và chỉ dịch đi một quãng hợp lý mỗi khung
        near = (lambda g: abs(cy - g["cy"]) < H * 0.18 and abs(cx - g["cx"]) < W * 0.25) if cfg.MEME else \
            (lambda g: abs(cy - g["cy"]) < H * 0.05)
        group = next((g for g in reversed(groups)
                      if 0 < t - g["last"] <= max(1.6, 2.5 * step) and near(g)
                      and same_line(text, g["votes"][-1])), None)
        if group:
            group["votes"].append(text)
            group["last"] = t
            group["box"].append((x1, y1, x2, y2))
            group["pts"].append((t, x1, y1, x2, y2))
            group["cols"].append(row[6] if len(row) > 6 else None)
            group["ang"].append(row[7] if len(row) > 7 else 0.0)
            if cfg.MEME:
                group["cx"], group["cy"] = cx, cy
        else:
            groups.append({"first": t, "last": t, "cx": cx, "cy": cy, "votes": [text], "box": [(x1, y1, x2, y2)],
                           "pts": [(t, x1, y1, x2, y2)], "cols": [row[6] if len(row) > 6 else None],
                           "ang": [row[7] if len(row) > 7 else 0.0]})
    from collections import Counter
    lines = []
    half = max(0.5 * step, 0.15)
    for g in groups:
        if len(g["votes"]) < 2 and han_count(Counter(g["votes"]).most_common(1)[0][0]) < 3:
            continue
        if han_count(Counter(g["votes"]).most_common(1)[0][0]) == 1 and len(g["votes"]) < 3:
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
            if cfg.MEME:
                tr = _track(g["pts"], W, H)
                if tr:
                    line["track"] = tr
                line.update(_vote_colors(g["cols"]))
        lines.append(line)
    return lines


def _detect_hardsub(wd: Path, cv2, RapidOCR) -> dict:
    """OCR one frame per second; keep bottom subtitles for masking and save centered text separately."""
    wide = cfg.TEXT_FROM == "screen"
    fps = MEME_FPS if cfg.MEME else 1.0           # meme: đọc dày hơn để theo kịp chữ chạy trên hình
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
            if cfg.MEME or (abs(cx - W / 2) < W * 0.35 and cy < H * 0.70):   # meme: chữ ở đâu trên hình cũng lấy
                overlay_found.append(row)
            vertical = han_count(text) >= 2 and (x2 - x1) < (y2 - y1) * 0.9     # chữ dọc: biển hiệu, bao bì
            if abs(cx - W / 2) < W * (0.35 if wide else 0.2) and (wide or y1 >= H // 2) and not vertical:
                found.append(row)
    def save_overlays(band: tuple[float, float] | None = None, line_h: float = 0, skit: bool = False):
        # Chữ nằm trong dải phụ đề Trung là phụ đề của lời nói, không phải chữ riêng trên hình
        # → bỏ ra, nếu không cùng 1 câu sẽ bị dịch và hiện 2 lần.
        rows = [r for r in overlay_found
                if not band or not band[0] <= (r[3] + r[5]) / 2 <= band[1]]
        if skit and cfg.MEME:
            # Chọn meme nhưng video là phim / tiểu phẩm có phụ đề lời thoại: chữ khắp nơi trên hình là biển hiệu,
            # nhãn chai, tủ lạnh "可口可乐"… của cảnh quay → chỉ lấy chữ chèn kiểu tiêu đề (giữa, nửa trên) như video thường
            rows = [r for r in rows if abs((r[2] + r[4]) / 2 - W / 2) < W * 0.35 and (r[3] + r[5]) / 2 < H * 0.70]
        if line_h:
            # Chữ nhỏ hơn hẳn phụ đề = chữ có sẵn trong cảnh (bảng biểu treo tường, biển hiệu, màn hình máy tính),
            # không phải chữ người làm video chèn vào → không dịch (cảnh quay lại là thêm 1 dòng thừa).
            # Meme: giữ nhãn ngắn trên đồ vật ("保险" trên tờ giấy) vì meme cố ý cho xem.
            small = [r for r in rows if r[5] - r[3] < line_h * OVERLAY_MIN_H
                     and not (cfg.MEME and not skit and han_count(r[1]) <= 4)]
            if small:
                print(f"  Bỏ {len({r[1] for r in small})} chữ nhỏ có sẵn trong cảnh (bảng, biển hiệu…): "
                      + ", ".join(list(dict.fromkeys(r[1] for r in small))[:4]))
                rows = [r for r in rows if r not in small]
        events = _overlay_events(rows, H, W, fps) if H else []
        write_json(wd / "screen_overlay_text.json", _drop_scene_repeats(events, strict=skit or not cfg.MEME))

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
    odd: list = []
    texts = drop_odd_lines(texts, odd)
    note_dropped(wd, odd, ODD_WHY)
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


def _text_units(zh: str) -> float:
    """Bề ngang ước tính của câu, tính theo số chữ Hán (chữ số / chữ Latin hẹp ~ nửa chữ Hán)."""
    return sum(0.55 if c.isascii() else 1.0 for c in zh if not c.isspace())


ODD_WHY = "Chữ nhỏ hơn và lệch khỏi giữa so với phụ đề của video (chữ của cảnh, logo)"


def drop_odd_lines(lines: list[dict], dropped: list | None = None) -> list[dict]:
    """Bỏ dòng vừa NHỎ CHỮ hơn hẳn vừa LỆCH khỏi giữa so với phụ đề cả video: đó là chữ của cảnh (logo, chữ
    trên áo, chữ chạy) lọt vào dải phụ đề lúc không có phụ đề nào hiện để so cùng khung. Phụ đề thật cùng 1 cỡ
    chữ, căn giữa cùng 1 trục. Chỉ làm khi đủ dòng để biết cỡ / trục chuẩn."""
    sized = [ln for ln in lines if "x1" in ln and _text_units(ln["zh"]) >= 1]
    if len(sized) < 8:
        return lines
    char_w = float(np.median([(ln["x2"] - ln["x1"]) / _text_units(ln["zh"]) for ln in sized]))
    axis = float(np.median([(ln["x1"] + ln["x2"]) / 2 for ln in sized]))
    keep = []
    for ln in lines:
        if ln in sized:
            small = (ln["x2"] - ln["x1"]) / _text_units(ln["zh"]) < 0.85 * char_w
            off = abs((ln["x1"] + ln["x2"]) / 2 - axis) > 0.6 * char_w
            if small and off:
                print(f"  Bỏ chữ không phải phụ đề (nhỏ + lệch giữa): {ln['zh']} @ {ln['start']}s", flush=True)
                if dropped is not None:
                    dropped.append(ln)
                continue
        keep.append(ln)
    return keep
