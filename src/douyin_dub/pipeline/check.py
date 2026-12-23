"""[4] Soát bản dịch sau khi dịch: tìm câu dịch thiếu hoặc bịa, hỏi AI dịch lại đúng những câu đó.

Không tốn AI khi bản dịch ổn. Kiểm tra từng câu:
  - số trong câu Trung (40, 100…) phải có trong câu Việt (bằng số hoặc bằng chữ);
  - câu Việt không được quá ngắn so với câu Trung (dấu hiệu dịch thiếu vế);
  - tên riêng viết kiểu Hán Việt mà không có trong bộ quy ước / thuật ngữ (dấu hiệu AI phiên âm chữ đọc sai, vd 海训 →
    "Hải Huấn").
Câu không qua → hỏi AI dịch lại 1 lần (prompt recheck). Vẫn sai, hoặc AI báo không chắc nghĩa → gắn "Cần xem".
"""
import json
import re
from pathlib import Path

from douyin_dub.ai import prompts
from douyin_dub.ai.llm import ask_json_array
from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.hanviet import _hv_same, hv_readings
from douyin_dub.pipeline.segments import seg_clauses
from douyin_dub.pipeline.util import han_count

DIGIT_VI = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]


def number_said(n: str, low: str) -> bool:
    """Số n (chuỗi chữ số) có trong câu Việt `low` (chữ thường): bằng số, hoặc đọc bằng chữ (40 → "bốn mươi" /
    "bốn chục", 100 → "trăm", 4 → "bốn" / "tư"). Chỉ so phần đầu của cách đọc là đủ."""
    if n in low:
        return True
    v = int(n)
    if v < 10:
        keys = [DIGIT_VI[v]] + (["tư"] if v == 4 else [])
    elif v < 20:
        keys = ["mười"]
    elif v < 100:
        keys = [f"{DIGIT_VI[v // 10]} mươi", f"{DIGIT_VI[v // 10]} chục"]
    elif v < 1000:
        keys = ["trăm"]
    elif v < 10000:
        keys = ["nghìn", "ngàn"]
    else:
        keys = ["vạn", "triệu", "tỷ", "tỉ", "nghìn", "ngàn"]
    return any(re.search(rf"(?<!\w){k}(?!\w)", low) for k in keys)
NAME_ISSUE = "tên riêng lạ"


def _words(vi: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", vi)


def syllables(vi: str) -> int:
    """Số tiếng của câu Việt (chữ Hán lẫn trong câu tính mỗi chữ 1 tiếng)."""
    return len([w for w in _words(vi) if not re.search(r"[一-鿿]", w)]) + han_count(vi)


def odd_names(zh: str, vi: str, known: str) -> list[str]:
    """Cặp từ viết hoa liền nhau trong câu Việt đúng là âm Hán Việt của 2 chữ Trung liền nhau trong câu gốc,
    mà không có trong bộ quy ước / thuật ngữ (`known`, chữ thường) → tên riêng do AI tự phiên âm."""
    words, found = _words(vi), []
    for a, b in zip(words, words[1:]):
        if not (a[:1].isupper() and b[:1].isupper()):
            continue
        for j in range(len(zh) - 1):
            if (any(_hv_same(a, r) for r in hv_readings(zh[j]))
                    and any(_hv_same(b, r) for r in hv_readings(zh[j + 1]))):
                name = f"{a} {b}"
                if name.lower() not in known and zh[j:j + 2] not in known and name not in found:
                    found.append(name)
                break
    return found


def issues(zh: str, vi: str, known: str) -> list[str]:
    """Các vấn đề máy thấy ở 1 câu dịch (rỗng = ổn)."""
    vi = (vi or "").strip()
    if not vi:
        return ["chưa có bản dịch"]
    out = []
    low = vi.lower()
    for n in dict.fromkeys(re.findall(r"\d+", zh)):
        if not number_said(n, low):
            out.append(f"thiếu số {n}")
    han, syl = han_count(zh), syllables(vi)
    if han >= 5 and syl < 0.4 * han:
        out.append(f"bản dịch quá ngắn so với câu gốc ({syl} tiếng / {han} chữ Trung)")
    out += [f"{NAME_ISSUE}: {n} (không có trong bộ quy ước)" for n in odd_names(zh, vi, known)]
    return out


def known_text(terms, sheet: dict) -> str:
    """Mọi tên / thuật ngữ đã biết của video, gộp thành 1 chuỗi chữ thường để tra."""
    return json.dumps([terms, sheet], ensure_ascii=False).lower()


def check_translation(wd: Path, segs: list[dict], final: dict, terms, sheet_obj: dict, sheet: str,
                      heard: dict | None = None) -> tuple[int, int]:
    """Soát `final` ({id: [vế]}) tại chỗ. heard: {id: lời nghe được} (video lấy lời từ chữ trên hình).
    Trả (số câu đã dịch lại, số câu gắn Cần xem)."""
    if not cfg.TRANSLATE_CHECK:
        return 0, 0
    known = known_text(terms, sheet_obj)
    bad = {s["id"]: iss for s in segs if (iss := issues(s["zh"], " ".join(final.get(s["id"], [])), known))}
    if not bad:
        return 0, 0
    print(f"  soát bản dịch: {len(bad)} câu nghi thiếu / bịa → hỏi AI dịch lại", flush=True)
    by_id = {s["id"]: s for s in segs}
    items = []
    for sid, iss in bad.items():
        s = by_id[sid]
        it = {"id": sid, "spk": s.get("spk", 0), "parts_zh": [c["zh"] for c in seg_clauses(s)],
              "parts": final.get(sid, []), "problem": "; ".join(iss)}
        if s.get("who"):
            it["who"], it["to"] = s["who"], s.get("to") or "khán giả"
        if (heard or {}).get(sid):
            it["heard"] = heard[sid]
        if s.get("ocr"):
            it["zh_ocr"] = s["ocr"]
        items.append(it)
    replied, unclear, redone = set(), {}, 0
    try:
        rows = ask_json_array(prompts.render("recheck", wd, terms=terms, sheet=sheet, items=items))
    except Exception as e:  # noqa: BLE001  — bước phụ: lỗi thì giữ bản dịch, chỉ gắn Cần xem
        print(f"  ! Không soát lại được ({str(e)[:160]}) → gắn Cần xem", flush=True)
        rows = []
    want = {it["id"]: len(it["parts_zh"]) for it in items}
    for r in rows:
        try:
            sid = int(r["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if sid not in want:
            continue
        replied.add(sid)
        if r.get("unclear"):
            unclear[sid] = str(r["unclear"])
            continue
        parts = [str(x).strip() for x in (r.get("parts") or []) if str(x).strip()]
        if len(parts) == want[sid]:
            if parts != final.get(sid):
                redone += 1
            final[sid] = parts
    flagged = 0
    for sid in bad:
        iss = issues(by_id[sid]["zh"], " ".join(final.get(sid, [])), known)
        if sid in replied:                 # AI đã xem lại mà vẫn giữ tên → coi là tên thật
            iss = [x for x in iss if not x.startswith(NAME_ISSUE)]
        if sid in unclear:
            iss.insert(0, f"AI không chắc nghĩa câu Trung: {unclear[sid]}")
        if iss:
            s = by_id[sid]
            note = "Bản dịch cần xem: " + "; ".join(iss)
            s["check"] = f"{s['check']} | {note}" if s.get("check") else note
            s.setdefault("check_kind", "translate")
            flagged += 1
    return redone, flagged
