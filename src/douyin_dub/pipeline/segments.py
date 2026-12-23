"""Đọc các vế / câu trong segments.vi.json."""
from douyin_dub.pipeline.asr import whole_clause


def seg_clauses(s: dict) -> list[dict]:
    return s.get("clauses") or [whole_clause(s["zh"], s["start"], s["end"])]


def iter_parts(segs, include_overlays: bool = True):
    """Duyệt (câu, vế gốc, câu dịch của vế) theo thứ tự thời gian."""
    for s in segs:
        if (s.get("overlay_text") or s.get("silent")) and not include_overlays:
            continue
        if not s.get("vi"):
            continue
        parts = s.get("vi_parts") or [s["vi"]]
        if " ".join(parts) != s["vi"]:          # bạn đã sửa tay "vi" (không sửa vi_parts) → đọc cả câu 1 lần
            parts = [s["vi"]]
        cl = seg_clauses(s)
        if len(cl) != len(parts):
            cl = [whole_clause(s["zh"], s["start"], s["end"])]
            parts = [s["vi"]]
        for j, (c, p) in enumerate(zip(cl, parts)):
            yield s, j, c, p
