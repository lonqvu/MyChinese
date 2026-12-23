"""Âm Hán Việt: sửa tên riêng AI phiên âm sai (周星驰 → Châu Tinh Trì)."""
import re

from douyin_dub import paths
from douyin_dub.pipeline.util import HAN, read_json


_HV: dict = {}


def hv_readings(ch: str) -> list[str]:
    """Các âm Hán Việt của 1 chữ Hán (data/hanviet.json, có cả giản thể)."""
    if not _HV:
        p = paths.PKG / "data" / "hanviet.json"
        _HV.update(read_json(p) if p.exists() else {"_": []})
    return _HV.get(ch, [])


def _plain(w: str) -> str:
    import unicodedata
    w = w.lower().replace("đ", "d")
    return "".join(c for c in unicodedata.normalize("NFD", w) if not unicodedata.combining(c))


# cách viết tên quen dùng khác âm trong từ điển (周星驰 → Châu Tinh Trì) — coi là đúng, không sửa
HV_VARIANTS = {"周": {"châu"}, "邹": {"trâu"}, "刘": {"lưu"}, "吴": {"ngô"}, "姚": {"diêu", "dao"}}


def _hv_same(w: str, r: str) -> bool:
    """Cùng 1 âm, chỉ khác chỗ đặt dấu / i-y (Vỹ = Vĩ, Hoà = Hòa)."""
    import unicodedata
    def key(x):
        x = unicodedata.normalize("NFD", x.lower())
        marks = "".join(sorted(c for c in x if unicodedata.combining(c)))
        base = "".join(c for c in x if not unicodedata.combining(c)).replace("y", "i")
        return base, marks
    return key(w) == key(r)


def fix_hanviet(zh: str, vi: str) -> tuple[str, list]:
    """Tên riêng AI phiên âm sai Hán Việt (土总 → "sếp Tô") → sửa theo âm thật của chữ (→ "sếp Thổ").
    Chỉ đụng chữ viết HOA không phải âm của chữ Hán nào trong `zh`, mà rất gần (cùng chữ đầu, giống ≥ 70%) 1 âm
    của 1 chữ trong `zh` chưa được dùng. Trả (câu đã sửa, [(sai, đúng, chữ Hán)])."""
    import difflib
    chars = [c for c in zh if HAN.match(c)]
    reads = {c: hv_readings(c) for c in chars}
    allr = [r for c, rs in reads.items() for r in list(rs) + sorted(HV_VARIANTS.get(c, ()))]
    words = re.findall(r"\w+", vi)
    used = {w.lower() for w in words}
    name_like = bool(words) and all(w[:1].isupper() for w in words)   # cả cụm viết hoa = tên ("Vương Nhị Cẩu")
    fixes = []
    for i, w in enumerate(words):
        if not w[:1].isupper() or len(w) > 7 or (i == 0 and not name_like):
            continue                                 # chữ đầu câu viết hoa ("Thôi được") không phải tên
        if any(_hv_same(w, r) for r in allr):
            continue
        best = None
        for c, rs in reads.items():
            for r in rs:
                if r in used or _plain(r)[:1] != _plain(w)[:1]:
                    continue
                sc = difflib.SequenceMatcher(None, _plain(w), _plain(r)).ratio()
                if sc >= 0.7 and (best is None or sc > best[0]):
                    best = (sc, r, c)
        if best:
            right = best[1][:1].upper() + best[1][1:]
            vi = re.sub(rf"(?<!\w){re.escape(w)}(?!\w)", right, vi)
            used.add(best[1])
            fixes.append((w, right, best[2]))
    return vi, fixes


def fix_name_terms(terms: dict) -> list:
    """Soát tên riêng trong bảng thuật ngữ theo âm Hán Việt; trả các chỗ đã sửa [(sai, đúng, chữ Hán)]."""
    out = []
    for zh, vi in list(terms.items()):
        if isinstance(vi, str) and HAN.search(zh):
            new, fx = fix_hanviet(zh, vi)
            if fx:
                terms[zh] = new
                out += fx
    return out


def apply_name_fixes(text: str, fixes: list, zh: str | None = None) -> str:
    """Thay tên sai bằng tên đúng (cả từ); có `zh` thì chỉ thay khi câu gốc có đúng chữ Hán đó."""
    for wrong, right, ch in fixes or []:
        if zh is None or ch in zh:
            text = re.sub(rf"(?<!\w){re.escape(wrong)}(?!\w)", right, text)
    return text
