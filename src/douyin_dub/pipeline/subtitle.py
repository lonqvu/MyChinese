"""[5] Xuất phụ đề tiếng Việt (vi.srt, vi.ass), chia dòng cho dễ đọc."""
import re
from pathlib import Path

from douyin_dub.pipeline.config import SUB_DASH, SUB_READABLE, SUB_SHOW_CPS
from douyin_dub.pipeline.mode import screen_mode
from douyin_dub.pipeline.overlay import box_tags, moving_events, write_ass
from douyin_dub.pipeline.segments import iter_parts
from douyin_dub.pipeline.speakers import resolve_spk
from douyin_dub.pipeline.tts import audio_speech_bounds
from douyin_dub.pipeline.util import done, read_json, video_size


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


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
