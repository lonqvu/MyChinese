"""Làm sạch chữ Trung đọc trên hình trước khi dịch.

Lớp 1 — sửa chữ đọc thiếu / sai:
  merge_fragments   ghép mẩu 1 chữ tách khỏi câu ngay trước (多少 + 个 → 多少个).
  fix_with_speech   chữ trên hình là CHÍNH, lời nghe được chỉ để so: AI chỉ sửa dòng đọc sai khác hẳn nghĩa lời nghe
                    được (我送入 → 我送人), hoặc chữ đọc nhầm hiển nhiên thành cụm vô nghĩa dù không có lời nghe được
                    (也不兴定 → 也不一定: chỉ thay tại chỗ 1-2 chữ). Không bổ sung, không viết lại câu.
Lớp 3 — bỏ chữ thừa không phải lời thoại:
  drop_outro        thẻ / logo kênh ở cuối video, sau câu phụ đề cuối cùng.
  drop_repeated     cùng 1 dòng chữ hiện lại ≥ 3 lần mà không lần nào có người nói → logo, watermark.
Mọi dòng bị bỏ đều ghi vào dropped.json (mục "Chữ đã bỏ" trong app, bấm Thêm lại được).
"""
from pathlib import Path

from douyin_dub.ai import prompts
from douyin_dub.ai.llm import ask_json_array
from douyin_dub.pipeline.asr import whole_clause
from douyin_dub.pipeline.config import ZH_FIX
from douyin_dub.pipeline.util import HAN, han_count, note_dropped, same_line

OUTRO_WHY = "Thẻ / logo kênh ở cuối video, sau câu phụ đề cuối cùng"
REPEAT_WHY = "Cùng 1 dòng chữ hiện lại nhiều lần mà không lần nào có người nói (logo, watermark)"


def heard_near(asr: list[dict], start: float, end: float, pad: float = 1.0) -> str:
    """Lời nghe được trong khoảng [start - pad, end + pad]."""
    return "".join(s.get("zh", "") for s in asr if s["start"] < end + pad and start - pad < s["end"])


def _similar(a: str, b: str, need: float) -> bool:
    """Phần lớn chữ Hán của a có trong b (theo thứ tự)."""
    import difflib
    a, b = "".join(HAN.findall(a)), "".join(HAN.findall(b))
    if not a or not b:
        return False
    hit = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return hit >= need * len(a)


def enough_speech(asr: list[dict]) -> bool:
    """Nhận dạng giọng nói ra đủ lời để so với chữ trên hình."""
    return sum(han_count(s.get("zh", "")) for s in asr) >= 20


# ---------------------------------------------------------------- lớp 1
def merge_fragments(segs: list[dict]) -> int:
    """Dòng phụ đề chỉ 1 chữ, hiện ngay sau dòng trước (cách ≤ 0,15 giây) → là đuôi bị tách của dòng đó
    (OCR đọc lúc chữ đang hiện dần). Ghép vào dòng trước. Trả số dòng đã ghép."""
    out, n = [], 0
    for s in segs:
        prev = out[-1] if out else None
        if (prev is not None and s.get("band") and prev.get("band") and han_count(s["zh"]) == 1
                and len(s["zh"].strip()) == 1 and 0 <= s["start"] - prev["end"] <= 0.15):
            prev["zh"] += s["zh"].strip()
            prev["end"] = s["end"]
            prev["clauses"] = [whole_clause(prev["zh"], prev["start"], prev["end"])]
            n += 1
            continue
        out.append(s)
    segs[:] = out
    return n


def _swapped(old: str, new: str) -> int:
    """Số chữ bị thay tại chỗ (cùng độ dài); khác độ dài → rất lớn."""
    return sum(a != b for a, b in zip(old, new)) if len(old) == len(new) else 99


def _accept(old: str, new: str, heard: str) -> bool:
    """Nhận 1 chỗ AI sửa chỉ khi: giữ phần lớn chữ cũ, dài thêm nhiều nhất 1 chữ (chỉ thay chữ đọc sai, không bổ
    sung / viết lại câu), và mọi chữ MỚI đều có trong lời nghe được (không bịa)."""
    if not new or new == old or not HAN.search(new):
        return False
    if len(HAN.findall(new)) > len(HAN.findall(old)) + 1 or not _similar(old, new, 0.5):
        return False                                     # chữ trên hình là chính: chỉ thay chữ đọc sai, không viết lại
    if heard and all(c in heard for c in HAN.findall(new) if c not in old):
        return True                                      # chữ mới đều có trong lời nghe được
    # không có (hoặc không khớp) lời nghe được: chỉ nhận thay tại chỗ 1 chữ (câu ≥ 6 chữ: 2 chữ) — chữ đọc nhầm
    # hiển nhiên thành cụm vô nghĩa (也不兴定 → 也不一定), giữ nguyên độ dài
    return len(old) >= 3 and _swapped(old, new) <= (2 if len(old) >= 6 else 1)


def fix_with_speech(wd: Path, segs: list[dict], asr: list[dict]) -> int:
    """AI sửa dòng chữ đọc sai: khác hẳn nghĩa lời nghe được, hoặc (không cần nghe) chữ đọc nhầm hiển nhiên thành
    cụm vô nghĩa. Dòng đã sửa giữ chữ cũ ở "zh_screen", lý do ở "zh_fix". 1 lượt AI cho cả video."""
    if not ZH_FIX:
        return 0
    if not enough_speech(asr):
        asr = []
    items, heard_by = [], {}
    for s in segs:
        if not s.get("band"):
            continue
        h = heard_near(asr, s["start"], s["end"])[:60]
        it = {"id": s["id"], "screen": s["zh"]}
        if h and HAN.findall(h) != HAN.findall(s["zh"]):        # giống hệt lời nghe được → khỏi gửi
            it["heard"] = h
            heard_by[s["id"]] = h
        items.append(it)
    if not items:
        return 0
    try:
        rows = ask_json_array(prompts.render("fix_zh", wd, items=items))
    except Exception as e:  # noqa: BLE001  — bước phụ: lỗi thì giữ chữ đọc được
        print(f"  ! Không sửa được chữ Trung ({str(e)[:160]}) → giữ chữ đọc trên hình", flush=True)
        return 0
    by_id, n = {s["id"]: s for s in segs}, 0
    for r in rows:
        try:
            sid, new = int(r["id"]), str(r.get("zh") or "").strip()
        except (KeyError, TypeError, ValueError):
            continue
        s = by_id.get(sid)
        if s is None or not _accept(s["zh"], new, heard_by.get(sid, "")):
            continue
        print(f"  Sửa chữ Trung {s['start']:.1f}s: {s['zh']} → {new}" + (f" ({r['why']})" if r.get("why") else ""),
              flush=True)
        s["zh_screen"], s["zh_fix"] = s["zh"], str(r.get("why") or "sửa theo lời nghe được")
        s["zh"] = new
        s["clauses"] = [whole_clause(new, s["start"], s["end"])]
        n += 1
    return n


# ---------------------------------------------------------------- lớp 3
def drop_outro(wd: Path, lines: list[dict], band: list[dict], video_sec: float) -> list[dict]:
    """Chữ NGOÀI dải phụ đề (`band` = các dòng phụ đề), hiện sau câu phụ đề cuối cùng, trong vài giây cuối video
    → thẻ / logo kênh (陈翔六点半…). Chỉ làm khi video có dải phụ đề (≥ 6 dòng)."""
    if len(band) < 6 or not video_sec:
        return lines
    last = max(ln["end"] for ln in band)
    cut = [ln for ln in lines if not ln.get("band") and ln["start"] >= last + 0.5 and ln["start"] >= video_sec - 8]
    if cut:
        print(f"  Bỏ {len(cut)} chữ cuối video (thẻ / logo kênh): " + ", ".join(ln["zh"] for ln in cut[:3]), flush=True)
        note_dropped(wd, cut, OUTRO_WHY)
    return [ln for ln in lines if ln not in cut]


def drop_repeated(wd: Path, lines: list[dict], asr: list[dict]) -> list[dict]:
    """Cùng 1 dòng chữ (≥ 2 chữ Hán) hiện ≥ 3 lần cách nhau, không lần nào có người nói câu đó → logo / watermark.
    Cần lời nghe được để so; không có thì không bỏ gì."""
    if not enough_speech(asr):
        return lines
    groups: list[list[dict]] = []
    for ln in sorted(lines, key=lambda x: x["start"]):
        if han_count(ln["zh"]) < 2:
            continue
        g = next((g for g in groups if same_line(g[0]["zh"], ln["zh"])), None)
        if g is None:
            groups.append([ln])
        elif ln["start"] - g[-1]["end"] > 2.0:            # lần hiện mới, không phải 1 dòng bị ngắt quãng
            g.append(ln)
    cut: list[dict] = []
    for g in groups:
        if len(g) >= 3 and not any(_similar(x["zh"], heard_near(asr, x["start"], x["end"]), 0.5) for x in g):
            cut += g
    if cut:
        names = list(dict.fromkeys(ln["zh"] for ln in cut))
        print(f"  Bỏ {len(cut)} dòng chữ lặp lại mà không ai nói (logo / watermark): " + ", ".join(names[:3]), flush=True)
        note_dropped(wd, cut, REPEAT_WHY)
    ids = {id(x) for x in cut}
    return [ln for ln in lines if id(ln) not in ids]
