"""Đọc từng dòng phụ đề Trung trong dải phụ đề, mốc hiện / tắt của mỗi dòng."""
import shutil
from pathlib import Path

import numpy as np

from douyin_dub.pipeline.config import OCR_SKIP_SAME, SCREEN_FPS, SCREEN_GROUP
from douyin_dub.pipeline.screen.detect import ODD_WHY, drop_odd_lines, fast_ocr, text_colors
from douyin_dub.pipeline.util import HAN, han_count, note_dropped, progress, same_line, sh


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
        if (han_count(text) >= 2 and x2 - x1 < (y2 - y1) * 0.9) or \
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
                if sc > 0.8 and han_count(whole) >= han_count(parts) and HAN.search(whole):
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
        if text and cur and same_line(text, cur["votes"][-1]):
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
        if (len(c["votes"]) < 2 or c["fresh"] < 2) and han_count(zh) < 2:   # lóe 1 lần đọc, 1 chữ → nhiễu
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
    odd: list = []
    out = drop_odd_lines(out, odd)
    note_dropped(wd, [{**x, "band": True} for x in odd], ODD_WHY)
    return out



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
            if s.get("zh_screen") or prev.get("zh_screen"):     # giữ chữ đọc gốc của các dòng đã sửa
                prev["zh_screen"] = prev.get("zh_screen", prev["zh"]) + "，" + s.get("zh_screen", s["zh"])
                prev["zh_fix"] = "; ".join(x for x in (prev.get("zh_fix"), s.get("zh_fix")) if x)
            if s.get("check") and not prev.get("check"):
                prev["check"] = s["check"]
            prev["clauses"] = prev["clauses"] + s["clauses"]
            prev["end"] = s["end"]
            prev["zh"] = prev["zh"] + "，" + s["zh"]
        else:
            out.append(dict(s))
    for i, s in enumerate(out):
        s["id"] = i
    return out


def merge_screen_lines(primary: list[dict], extras: list[dict]) -> list[dict]:
    out = list(primary)
    for line in extras:
        duplicate = any(same_line(line["zh"], old["zh"])
                        and line["start"] <= old["end"] + 0.8
                        and old["start"] <= line["end"] + 0.8 for old in out)
        if not duplicate:
            out.append(dict(line))
    return sorted(out, key=lambda x: (x["start"], x["end"]))
