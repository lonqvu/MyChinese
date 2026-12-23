"""[3b] AI đọc cả bài: tóm tắt, tên riêng, nhân vật, ai nói với ai, xưng hô (sheet.json, terms.json)."""
import json
from pathlib import Path

from douyin_dub.ai import prompts
from douyin_dub.pipeline import config as cfg
from douyin_dub.ai.llm import llm, parse_json_array, parse_json_object
from douyin_dub.pipeline.hanviet import apply_name_fixes, fix_name_terms
from douyin_dub.pipeline.mode import dialogue_video, meme_mode
from douyin_dub.pipeline.screen.detect import attach_ocr
from douyin_dub.pipeline.util import done, HAN, read_json, write_json


def _ask_terms(wd: Path) -> tuple[dict, dict]:
    """AI đọc toàn bộ transcript 1 lần → (thuật ngữ, bộ quy ước: tóm tắt / giọng điệu / ai là ai / xưng hô)."""
    segs = read_json(wd / "segments.zh.json")
    attach_ocr(wd, segs)
    transcript = "\n".join(f"[spk{s['spk']}] {s['zh']}" + (f"   (phụ đề gốc: {s['ocr']})" if s.get("ocr") else "")
                           for s in segs)[:30000]
    text = llm(prompts.render("terms", cfg.WD, transcript=transcript))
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
        obj = parse_json_object(llm(prompts.render("roles", cfg.WD, transcript=transcript,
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
