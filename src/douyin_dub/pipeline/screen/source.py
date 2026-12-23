"""[3e] Chọn nguồn lời: giọng nói, hoặc chữ Trung trên hình (lọc chữ của cảnh, đánh dấu câu không ai nói)."""
from pathlib import Path

from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.asr import whole_clause
from douyin_dub.pipeline.config import MISSED_FROM_OCR, SCREEN_EXTRA_TEXT, SR, SUBS_FOLLOW_SCREEN
from douyin_dub.pipeline.mode import forget_screen_mode, screen_mode, set_screen_mode
from douyin_dub.pipeline.screen.clean import drop_outro, drop_repeated, fix_with_speech, merge_fragments
from douyin_dub.pipeline.screen.lines import group_screen_lines, merge_screen_lines, screen_lines
from douyin_dub.pipeline.util import done, duration, HAN, han_count, note_dropped, read_json, same_line, sh, write_json


def _covers(line: str, other: str) -> bool:
    """Dòng chữ trên hình trùng (hoặc nằm trong) 1 câu khác: câu ASR dài thường gồm nhiều dòng phụ đề."""
    a, b = "".join(HAN.findall(line)), "".join(HAN.findall(other))
    return bool(a) and (same_line(a, b) or (len(a) >= 2 and a in b))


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
        han, dur = han_count(t["zh"]), t["end"] - t["start"]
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
    cut_lines: list[dict] = []
    for o in overlays:
        said = bool(asr) and han_count(o["zh"]) >= 2 and _fuzzy_in(o["zh"], _speech_near(asr, o["start"], o["end"]), 0.6)
        if said:
            spoken += 1
            kept.append(o)
            continue
        if skit and not SCREEN_EXTRA_TEXT:
            cut.append(o["zh"])
            cut_lines.append(o)
            continue
        if "straight" in o:                       # dự án cũ không có dấu hiệu → giữ như trước
            signs = sum(bool(o.get(k)) for k in ("still", "outline_seen", "straight"))
            if signs < 2:
                cut.append(o["zh"])
                cut_lines.append(o)
                continue
        kept.append(o)
    if cut:
        why = ("video có phụ đề lời thoại → chỉ lấy chữ trong dải phụ đề" if skit and not SCREEN_EXTRA_TEXT
               else "không giống chữ chèn: rung theo cảnh / không viền / nghiêng")
        print(f"  Bỏ {len(cut)} chữ ngoài phụ đề ({why}): " + ", ".join(list(dict.fromkeys(cut))[:5]))
        note_dropped(wd, cut_lines, "Chữ ngoài dải phụ đề: " + why)
    if spoken:
        print(f"  Giữ {spoken} chữ ngoài dải vì khớp tiếng nói (lời thoại in chỗ khác)")
    return kept


def _mark_unspoken(segs: list[dict], asr: list[dict], voices: list) -> int:
    """Dòng phụ đề trong dải mà KHÔNG khớp tiếng nói và lúc đó không ai nói → đánh dấu "Cần xem" (không tự xoá:
    có thể máy nghe sót). Chỉ làm khi nhận dạng giọng nói ra đủ lời để so."""
    if sum(han_count(s.get("zh", "")) for s in asr) < 20:
        return 0
    n = 0
    for sg in segs:
        if not sg.get("band") or han_count(sg["zh"]) < 2:
            continue
        if _fuzzy_in(sg["zh"], _speech_near(asr, sg["start"], sg["end"], 1.5), 0.5):
            continue
        dur = max(sg["end"] - sg["start"], 0.3)
        said = sum(max(0.0, min(s["end"], sg["end"]) - max(s["start"], sg["start"])) for s in asr)
        heard = sum(max(0.0, min(b, sg["end"]) - max(a, sg["start"])) for a, b, _ in voices)
        talking = max(said, heard) >= 0.4 * dur      # có người nói trong phần lớn lúc dòng chữ hiện
        if not talking:
            sg["check"] = "Không nghe thấy ai nói câu này — có thể là chữ trên hình, không phải lời thoại"
            sg["check_kind"] = "unspoken"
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
    forget_screen_mode(wd)
    region = read_json(wd / "hardsub.json") if (wd / "hardsub.json").exists() else {}
    overlays = read_json(wd / "screen_overlay_text.json") if (wd / "screen_overlay_text.json").exists() else []
    segs = read_json(wd / "segments.zh.json") if (wd / "segments.zh.json").exists() else []
    asr = [s for s in segs if not s.get("from_screen")]          # lời máy nghe được (so với chữ trên hình)
    if asr:
        write_json(wd / "asr_text.json", asr)        # giữ lại: chạy lại bước này sau khi đã đổi sang chữ trên hình
    elif (wd / "asr_text.json").exists():
        asr = read_json(wd / "asr_text.json")
    video_sec = duration(wd / "input.mp4") if (wd / "input.mp4").exists() else 0.0
    overlays = _filter_overlays(wd, overlays, region, asr)
    if cfg.TEXT_FROM == "speech":
        write_json(wd / "text_source.json", {"source": "speech", "hybrid_ocr": True})
        print("  Nguồn lời: giọng nói (đã chọn)")
        return
    follow = (cfg.TEXT_FROM == "auto" and cfg.SUBS_ONLY and SUBS_FOLLOW_SCREEN and not cfg.MEME and region
              and (wd / "hardsub_text.json").exists() and read_json(wd / "hardsub_text.json"))
    if follow:
        print("  Chỉ phụ đề + video có phụ đề Trung in sẵn → dịch theo từng dòng chữ Trung, "
              "chữ Việt hiện / tắt đúng lúc chữ gốc")
    elif cfg.TEXT_FROM == "auto":
        asr_chars = sum(han_count(s["zh"]) for s in segs)
        ocr = read_json(wd / "hardsub_text.json") if (wd / "hardsub_text.json").exists() else []
        ocr_chars = sum(han_count(t["zh"]) for t in {t["zh"]: t for t in ocr}.values())
        ocr_chars += sum(han_count(t["zh"]) for t in overlays)
        if segs and (not region and not overlays or asr_chars >= max(8, 0.35 * ocr_chars)):
            ocr = drop_repeated(wd, ocr, segs)
            overlays = drop_outro(wd, drop_repeated(wd, overlays, segs), ocr, video_sec)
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
    lines = merge_screen_lines(primary, overlays)
    lines = drop_repeated(wd, drop_outro(wd, lines, primary, video_sec), asr)
    if not lines:
        raise RuntimeError("Không có lời Trung hoặc chữ trên video đọc được.")
    write_json(wd / "hardsub_text.json", primary)
    segs = [{"id": i, "start": line["start"], "end": line["end"], "spk": 0,
             "zh": line["zh"], "from_screen": True, **({"band": True} if line.get("band") else {}),
             "clauses": [whole_clause(line["zh"], line["start"], line["end"])]}
            for i, line in enumerate(lines)]
    if not cfg.MEME:
        n = merge_fragments(segs)
        if n:
            print(f"  Ghép {n} mẩu chữ bị tách khỏi dòng phụ đề ngay trước")
        for i, sg in enumerate(segs):
            sg["id"] = i
        n = fix_with_speech(wd, segs, asr)
        if n:
            print(f"  Sửa {n} dòng chữ trên hình đọc sai (khác hẳn nghĩa lời nghe được)")
    voices = read_json(wd / "asr_voices.json") if (wd / "asr_voices.json").exists() else []
    nck = _mark_unspoken(segs, asr, voices)
    if nck:
        print(f"  {nck} dòng phụ đề không khớp tiếng nói và lúc đó không ai nói → đánh dấu Cần xem")
    if voices and not cfg.MEME:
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
    if cfg.MEME:
        for s, line in zip(segs, lines):
            if line.get("box"):                   # chữ ngoài dải chính: in đúng chỗ của nó (chạy theo nếu chữ chạy)
                s.update({k: line[k] for k in ("box", "track", "fill", "outline") if k in line})
                if han_count(line["zh"]) <= 4:   # chữ nhỏ trên đồ vật ("保险" trên tờ giấy): chỉ in, không đọc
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
    dialogue = bool(cfg.MEME and len(primary) >= 6 and len(primary) >= 0.6 * n0)
    if dialogue:
        print(f"  {len(primary)}/{n0} dòng là phụ đề hội thoại → vẫn chốt nhân vật và xưng hô từng câu"
              " (video phim có phụ đề nên chọn Chỉ phụ đề, kiểu thường)")
    write_json(wd / "text_source.json", {"source": "screen", "lines": len(segs), "hybrid_ocr": True, "meme": cfg.MEME,
                                         "dialogue": dialogue})
    set_screen_mode(wd)
    print(f"  Nguồn lời: chữ trên video ({len(segs)} dòng)")
