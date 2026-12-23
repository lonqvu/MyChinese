"""Chữ Việt in đè lên hình: che chữ Trung (làm mờ / hộp trắng), file phụ đề .ass kiểu meme, chữ chạy theo hình."""
import re
from pathlib import Path

import numpy as np

from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.config import FONT_FILE, MEME_COLOR, MEME_COVER, SUB_MATCH_STYLE, SUB_SCALE
from douyin_dub.pipeline.mode import meme_mode
from douyin_dub.pipeline.util import read_json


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
            _PX_FONT[k] = ImageFont.truetype(str(FONT_FILE), k)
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
    return "{\\an5%s\\fs%.1f\\bord%.1f\\shad%.1f%s}" % (where, fs, max(fs * (0.14 if cfg.MEME else 0.09), 1),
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
    if cfg.BLUR_MODE == "geq":     # kiểu cũ: tính độ trong từng điểm ảnh mỗi khung — chậm, dự phòng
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
