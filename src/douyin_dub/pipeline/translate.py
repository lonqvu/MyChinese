"""[4] Dịch 2 lượt theo từng vế: dịch cả bài → soát → rút gọn câu quá dài, soát xưng hô."""
import re
from pathlib import Path

from douyin_dub.ai import prompts
from douyin_dub.pipeline import config as cfg
from douyin_dub.ai.llm import ask_json_array, llm, parse_json_array
from douyin_dub.pipeline.check import check_translation
from douyin_dub.pipeline.config import LLM_PARALLEL, SUB_READ_CPS, TRANSLATE_CHUNK, TRANSLATE_WHOLE, VI_CHARS_PER_SEC
from douyin_dub.pipeline.hanviet import apply_name_fixes
from douyin_dub.pipeline.prosody import load_prosody
from douyin_dub.pipeline.screen.detect import attach_ocr
from douyin_dub.pipeline.segments import seg_clauses
from douyin_dub.pipeline.speakers import resolve_spk
from douyin_dub.pipeline.terms import ask_roles, ensure_sheet, load_sheet, need_roles
from douyin_dub.pipeline.tts import synth
from douyin_dub.pipeline.util import done, duration, progress, read_json, write_json


def max_chars(s: dict) -> int:
    """(Giữ cho tương thích) giới hạn ký tự cho cả câu theo tốc độ mặc định."""
    return max(6, int((s["end"] - s["start"]) * VI_CHARS_PER_SEC))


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
        prompt = prompts.render("translate", cfg.WD, terms=terms, sheet=sheet, context=_context(segs, i0, out),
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
    jobs = [(i0, i1, prompts.render("review", cfg.WD, terms=terms, sheet=sheet, context=_context(segs, i0, draft),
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
        if sum(len(p) for p in parts) > hi * (1.6 if cfg.SUBS_ONLY else 1.2):   # phụ đề: chỉ rút câu quá dài, giữ đủ ý
            bad.append({"id": s["id"], "spk": s["spk"], **({"who": s["who"], "to": s.get("to")} if s.get("who") else {}),
                        "parts_zh": [c["zh"] for c in cl], "parts": parts, "max": hi})
    if not bad:
        return 0
    prompt = prompts.render("shorten", cfg.WD, sheet=sheet, items=bad)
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
    prompt = prompts.render("repair_counts", cfg.WD, terms=terms, sheet=sheet, items=_items(bad, cps, parts=final))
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
            rows = parse_json_array(llm(prompts.render("fix_address", cfg.WD, sheet=sheet, items=batch)))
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


def _heard(wd: Path, segs: list[dict]) -> dict:
    """Video lấy lời từ chữ trên hình: lời máy nghe được của từng câu (để AI soát lại câu nghi đọc sai chữ)."""
    p = wd / "asr_text.json"
    if not p.exists() or not any(s.get("from_screen") for s in segs):
        return {}
    asr = read_json(p)
    return {s["id"]: h for s in segs
            if (h := "".join(a.get("zh", "") for a in asr if a["start"] < s["end"] + 1 and s["start"] - 1 < a["end"])[:80])}


def fill_restored(wd: Path) -> int:
    """Câu bạn bấm Thêm lại (mục Chữ đã bỏ) mà chưa gõ bản dịch → AI dịch riêng những câu đó, có ngữ cảnh câu trước."""
    p = wd / "segments.vi.json"
    if not p.exists():
        return 0
    segs = read_json(p)
    miss = [s for s in segs if s.get("restored") and not (s.get("vi") or "").strip()]
    if not miss:
        return 0
    print(f"  dịch {len(miss)} câu bạn đã thêm lại")
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    cps = SUB_READ_CPS if cfg.SUBS_ONLY else calibrate_cps(wd)
    sheet = load_sheet(wd)
    done_vi = {s["id"]: (s.get("vi_parts") or [s.get("vi", "")]) for s in segs if (s.get("vi") or "").strip()}
    out: dict = {}
    for s in miss:
        prompt = prompts.render("translate", wd, terms=terms, sheet=sheet, context=_context(segs, segs.index(s), done_vi),
                                items=_items([s], cps))
        try:
            _collect(ask_json_array(prompt), {s["id"]: s}, out)
        except ValueError as e:
            print(f"  ! Không dịch được câu {s['zh']} ({str(e)[:120]})", flush=True)
    n = 0
    for s in miss:
        if out.get(s["id"]):
            a = _assemble(s, out[s["id"]])
            s["vi_parts"], s["vi"], s["vi_draft"] = a["parts"], a["text"], a["text"]
            if s.get("check_kind") == "restored":
                s.pop("check", None)
                s.pop("check_kind", None)
            n += 1
    write_json(p, segs)
    return n


def step_translate(wd: Path, review: bool = True, force=False):
    print("[4] Dịch sang tiếng Việt (theo từng vế)")
    if done(wd, "segments.vi.json", force=force):
        fill_restored(wd)
        return
    segs = read_json(wd / "segments.zh.json")
    if attach_ocr(wd, segs):
        print(f"  dùng phụ đề gốc trên video để đối chiếu ({sum('ocr' in s for s in segs)}/{len(segs)} câu)")
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    cps = SUB_READ_CPS if cfg.SUBS_ONLY else calibrate_cps(wd)   # chỉ phụ đề: độ dài theo tốc độ đọc chữ, không đo giọng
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
    redone, flagged = check_translation(wd, segs, final, terms, sh, sheet, heard=_heard(wd, segs))
    if redone or flagged:
        print(f"  soát bản dịch: dịch lại {redone} câu, {flagged} câu gắn Cần xem")
    for s in segs:
        d_ = _assemble(dict(s), draft.get(s["id"], []))
        f_ = _assemble(s, final.get(s["id"], []))
        s["vi_draft"], s["vi_parts"], s["vi"] = d_["text"], f_["parts"], f_["text"]
    write_json(wd / "segments.vi.json", segs)
    changed = sum(1 for s in segs if s["vi"] != s["vi_draft"])
    print(f"  → {len(segs)} câu / {sum(len(s['vi_parts']) for s in segs)} vế, lượt soát đã sửa {changed} câu")
