"""Prompt AI có thể tuỳ chỉnh.

Thứ tự ưu tiên khi lấy 1 prompt:
  1. jobs/<dự án>/prompts/<tên>.md   — chỉ cho dự án đó
  2. prompts_custom/<tên>.md         — bạn sửa trên trang "Prompt AI", dùng cho mọi dự án
  3. prompts/<tên>.md                — mặc định đi kèm app (không sửa file này, cập nhật app sẽ ghi đè)

Trong prompt dùng {{biến}}: style, notes, rules, van_noi, sheet, terms, context, items, transcript, name, script.
Phần yêu cầu định dạng trả về (JSON) do code tự gắn vào cuối (FORMAT) để sửa prompt không làm hỏng việc đọc kết quả.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from douyin_dub.paths import ROOT as HERE   # thư mục gốc của app
DEFAULT_DIR = HERE / "prompts"
CUSTOM_DIR = HERE / "prompts_custom"

FORMAT = {
    "terms": ('Chỉ trả về JSON object: {"summary": "...", "tone": "...", '
              '"speakers": [{"spk": 0, "who": "..."}], '
              '"address": [{"from": 0, "to": 1, "self": "...", "other": "..."}], '
              '"terms": [{"zh": "...", "vi": "...", "note": "giải thích ngắn"}]}'),
    "roles": ('Chỉ trả về JSON object: {"characters": [{"name": "...", "who": "..."}], '
              '"lines": [{"id": 0, "who": "<tên nhân vật>", "to": "<tên nhân vật hoặc khán giả>"}], '
              '"address": [{"from": "<tên>", "to": "<tên>", "self": "...", "other": "..."}]}'),
    "fix_zh": ('Chỉ trả JSON array các dòng đã sửa: [{"id": <id>, "zh": "chữ Trung đã sửa", "why": "lý do ngắn, tiếng Việt"}] '
               '(không sửa dòng nào thì trả [])'),
    "recheck": ('Chỉ trả JSON array: [{"id": <id>, "parts": [...]}] hoặc [{"id": <id>, "unclear": "lý do ngắn"}] '
                'cho câu không đoán được nghĩa'),
    "translate": 'Chỉ trả về JSON array: [{"id": <id>, "parts": ["vế 1", "vế 2", ...]}]',
    "review": 'Chỉ trả JSON array: [{"id": <id>, "parts": [...]}]',
    "repair_counts": 'Chỉ trả JSON array: [{"id": <id>, "parts": [...]}]',
    "shorten": 'Chỉ trả JSON array: [{"id": <id>, "parts": [...]}]',
    "fix_address": 'Chỉ trả JSON array các câu đã sửa: [{"id": <id>, "parts": [...]}] (không sửa câu nào thì trả [])',
    "sync_rewrite": 'Chỉ trả JSON array: [{"key": <key>, "vi": "..."}]',
    "package": ('Chỉ trả về JSON object: {"seo_title": "...", "titles": [...], "description": "...", '
                '"hashtags": [...], "keywords": [...]}'),
    "title_vi": 'Chỉ trả về JSON object: {"title": "..."}',
    "rules": "",
    "van_noi": "",
}
SHARED = ("rules", "van_noi")        # prompt dùng chung, tự chèn vào chỗ {{tên}}
DEFAULT_STYLE = "tu_nhien"


def _read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def index() -> dict:
    return json.loads((DEFAULT_DIR / "index.json").read_text(encoding="utf-8"))


def source(name: str, wd: Path | None = None) -> tuple[str, str]:
    """(nội dung, nguồn) — nguồn: 'project' | 'custom' | 'default'."""
    if wd is not None:
        t = _read(Path(wd) / "prompts" / f"{name}.md")
        if t is not None:
            return t, "project"
    t = _read(CUSTOM_DIR / f"{name}.md")
    if t is not None:
        return t, "custom"
    t = _read(DEFAULT_DIR / f"{name}.md")
    if t is None:
        raise KeyError(f"Không có prompt {name}")
    return t, "default"


def styles() -> dict:
    base = json.loads((DEFAULT_DIR / "styles.json").read_text(encoding="utf-8"))
    custom = _read(CUSTOM_DIR / "styles.json")
    if custom:
        base.update(json.loads(custom))
    return base


def ai_style(wd: Path | None) -> dict:
    """Văn phong + ghi chú của dự án (server ghi vào jobs/<id>/ai_style.json khi tạo / chạy lại)."""
    st = {}
    if wd is not None:
        t = _read(Path(wd) / "ai_style.json")
        st = json.loads(t) if t else {}
    key = st.get("style") or DEFAULT_STYLE
    s = styles().get(key) or styles()[DEFAULT_STYLE]
    notes = (st.get("notes") or "").strip()
    src = _read(Path(wd) / "text_source.json") if wd is not None else None
    info = json.loads(src) if src else {}
    if info.get("meme") or info.get("source") == "screen":
        note = MEME_NOTE if info.get("meme") and not info.get("dialogue") else DIALOGUE_NOTE
        notes = (note + (" " + notes if notes else "")).strip()
    return {"style": st.get("style_text") or s["text"], "notes": notes}


MEME_NOTE = ("Đây là video MEME: mỗi dòng là chữ chú thích in trên hình (caption hài), không phải lời thoại. "
             "Dịch ngắn gọn, đúng chất meme / cách nói trên mạng của người Việt, giữ đúng chỗ gây cười, "
             "câu dịch dài gần bằng câu gốc để vừa chỗ chữ Trung. Chữ rất ngắn (nhãn trên đồ vật, vd 保险) "
             "dịch thành nhãn ngắn (vd \"Bảo hiểm\").")


DIALOGUE_NOTE = ("Lời lấy từ phụ đề in trên video: mỗi dòng là 1 dòng phụ đề LỜI THOẠI. 1 câu nói hay bị cắt thành "
                 "2-3 dòng liền nhau (vd \"全世界\" / \"接待甲方能力下降一万倍\") → luôn đọc dòng trước và dòng sau để "
                 "hiểu trọn câu rồi mới dịch phần của từng dòng; câu có nhiều vế (parts_zh) là các dòng phụ đề liền nhau "
                 "của cùng 1 người: dịch trọn ý cả câu rồi chia lại đúng số vế, mỗi vế khớp dòng của nó. Dịch tự nhiên "
                 "như lời thoại phim, đúng xưng hô theo nhân vật; câu dịch gọn để vừa chỗ chữ Trung.")


def sheet_text(sh: dict) -> str:
    """Bộ quy ước (sheet.json) → chữ để chèn vào chỗ {{sheet}}: nội dung, giọng điệu, ai là ai, xưng hô từng cặp."""
    if not sh:
        return "(chưa có — tự giữ xưng hô nhất quán giữa các câu)"
    lines = []
    if sh.get("summary"):
        lines.append(f"  Nội dung: {sh['summary']}")
    if sh.get("tone"):
        lines.append(f"  Giọng điệu: {sh['tone']}")
    if sh.get("characters"):                  # nhân vật đặt tên theo vai (khi máy không phân biệt được giọng)
        for c in sh["characters"]:
            lines.append(f"  {c.get('name', '')}: {c.get('who', '')}")
    else:
        for sp in sh.get("speakers") or []:
            lines.append(f"  spk{sp.get('spk')}: {sp.get('who', '')}")
    for a in sh.get("address") or []:
        if not (a.get("self") or a.get("other")):          # cặp chưa chốt xưng hô → để AI tự chọn
            continue
        lines.append(f"  {who_label(a.get('from'))} nói với {who_label(a.get('to'), True)}: "
                     f"xưng \"{a.get('self', '')}\", gọi \"{a.get('other', '')}\"")
    if sh.get("lines"):
        lines.append("  Mỗi câu có \"who\" (ai đang nói) và \"to\" (nói với ai): xưng hô ĐÚNG theo cặp who → to ở trên, "
                     "không lấy xưng hô của cặp khác.")
    return "\n".join(lines)


def who_label(x, to: bool = False) -> str:
    """Người nói trong bộ quy ước: số (spk của máy) → "spkN"; tên nhân vật giữ nguyên; trống → khán giả."""
    if x in ("khán giả", "audience", None, ""):
        return "khán giả" if to else "?"
    s = str(x).strip()
    return f"spk{s}" if s.isdigit() else s


def render(name: str, wd: Path | None = None, /, **vars) -> str:
    tpl, _ = source(name, wd)
    sty = ai_style(wd)
    vals = {"style": sty["style"],
            "notes": f"- Ghi chú riêng cho video này (ưu tiên làm theo): {sty['notes']}" if sty["notes"] else "",
            **{k: (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in vars.items()}}
    for k in SHARED:
        if "{{" + k + "}}" in tpl and k not in vars:
            vals[k] = source(k, wd)[0].strip()
    sheet = vals.get("sheet", "")
    if sheet and "{{sheet}}" not in tpl:     # prompt đã sửa từ bản cũ (chưa có {{sheet}}) → vẫn gắn bộ quy ước
        tpl = tpl.replace("{{items}}", "Bộ quy ước của video:\n{{sheet}}\n\n{{items}}") \
            if "{{items}}" in tpl else tpl + "\n\nBộ quy ước của video:\n{{sheet}}"
    out = re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: vals.get(m.group(1), m.group(0)), tpl)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    fmt = FORMAT.get(name, "")
    return f"{out}\n\n{fmt}" if fmt else out


def save_custom(name: str, text: str, wd: Path | None = None):
    d = (Path(wd) / "prompts") if wd is not None else CUSTOM_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.md").write_text(text.replace("\r\n", "\n"), encoding="utf-8")


def reset(name: str, wd: Path | None = None):
    p = ((Path(wd) / "prompts") if wd is not None else CUSTOM_DIR) / f"{name}.md"
    if p.exists():
        p.unlink()


def save_styles(custom: dict):
    CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
    (CUSTOM_DIR / "styles.json").write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
