"""
Hồ sơ cấu hình: mỗi kênh đăng (vd "TikTok A") có 1 bộ tuỳ chọn riêng — video meme hay thường, lồng tiếng /
thuyết minh / chỉ phụ đề, giọng, văn phong, ghi chú cho AI… Lưu ở profiles.json cạnh app.

Dùng khi: tạo dự án trên web (chọn hồ sơ), gửi link qua Telegram kèm tên hồ sơ (vd "link @TikTok A"),
gắn hồ sơ cho kênh Douyin đang theo dõi (video mới của kênh làm theo hồ sơ đó).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from douyin_dub import paths

FILE = paths.ROOT / "profiles.json"
_LOCK = threading.RLock()
SKIP = ("cookies", "profile")          # không lưu vào hồ sơ: cookie trình duyệt, tên hồ sơ (tự gắn khi dùng)


def load() -> list[dict]:
    with _LOCK:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [p for p in data.get("profiles", []) if isinstance(p, dict) and p.get("name")]


def _save(items: list[dict]):
    with _LOCK:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"profiles": items}, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, FILE)


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def get(name: str) -> dict | None:
    k = _key(name)
    return next((p for p in load() if _key(p["name"]) == k), None) if k else None


def upsert(name: str, options: dict) -> dict:
    """Thêm hoặc ghi đè hồ sơ cùng tên."""
    name = re.sub(r"\s+", " ", (name or "").strip())[:40]
    if not name:
        raise ValueError("Tên hồ sơ trống")
    opts = {k: v for k, v in (options or {}).items() if k not in SKIP}
    with _LOCK:
        items = load()
        hit = next((p for p in items if _key(p["name"]) == _key(name)), None)
        if hit:
            hit.update(name=name, options=opts, updated=time.time())
        else:
            hit = {"name": name, "options": opts, "created": time.time(), "updated": time.time()}
            items.append(hit)
        _save(items)
    return hit


def delete(name: str) -> bool:
    with _LOCK:
        items = load()
        left = [p for p in items if _key(p["name"]) != _key(name)]
        if len(left) == len(items):
            return False
        _save(left)
    return True


def from_text(text: str) -> tuple[dict | None, str]:
    """Tìm tên hồ sơ trong chữ gõ kèm link ("@TikTok A" hoặc "TikTok A") → (hồ sơ, phần chữ còn lại).
    Tên dài khớp trước (có "TikTok A" và "TikTok AB" thì không nhầm)."""
    for p in sorted(load(), key=lambda p: -len(p["name"])):
        m = re.search(r"(?<![\w@])@?" + re.escape(p["name"]) + r"(?!\w)", text or "", re.I)
        if m:
            return p, re.sub(r"\s{2,}", " ", text[:m.start()] + " " + text[m.end():]).strip(" ,.;-|")
    return None, text


def apply(p: dict) -> dict:
    """Tuỳ chọn để tạo dự án theo hồ sơ (kèm tên hồ sơ để biết video này đăng ở kênh nào)."""
    return {**p.get("options", {}), "profile": p["name"]}


def summary(p: dict) -> str:
    o = p.get("options", {})
    parts = ["video meme" if o.get("video_kind") == "meme" else "video thường",
             {"dub": "lồng tiếng", "subs": "chỉ phụ đề"}.get(o.get("mode"), "thuyết minh")]
    if o.get("style"):
        parts.append(f"văn phong {o['style']}")
    if o.get("notes"):
        parts.append(f"ghi chú: {o['notes'][:40]}")
    return ", ".join(parts)
