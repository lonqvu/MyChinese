"""Giọng mẫu: cắt đoạn giọng sạch của từng người nói để clone / đổi giọng."""
from pathlib import Path

import numpy as np
import soundfile as sf

from douyin_dub.pipeline.mode import screen_mode
from douyin_dub.pipeline.speakers import resolve_spk
from douyin_dub.pipeline.util import done, read_json, write_json


def step_voices(wd: Path, force=False, min_total=6.0, max_total=12.0):
    """Mỗi người nói → 1 file giọng mẫu sạch (voices/spk{N}.wav, 6-12s), ghép từ những câu tốt nhất của chính họ:
    đủ dài, to rõ, KHÔNG sát câu của người khác (tránh lẫn giọng). Kèm voices/spk{N}.txt (lời gốc của mẫu)."""
    print("[3d] Tạo giọng mẫu cho từng người nói")
    if done(wd, "voices/index.json", force=force):
        return
    if screen_mode(wd):
        print("  bỏ qua — lời lấy từ chữ trên video, không có giọng người để lấy mẫu (đọc bằng giọng thư viện)")
        return
    segs = [s for s in read_json(wd / "segments.zh.json") if not s.get("overlay_text") and not s.get("ocr_fill")]
    x, sr = sf.read(wd / "audio/vocals.wav", dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    (wd / "voices").mkdir(exist_ok=True)
    if not (wd / "speakers.json").exists():
        write_json(wd / "speakers.json", {"merge": {}, "voice": {}, "names": {}})
    index = {}
    spks = sorted({resolve_spk(wd, s["spk"]) for s in segs})
    for spk in spks:
        mine = [s for s in segs if resolve_spk(wd, s["spk"]) == spk]
        others = [s for s in segs if resolve_spk(wd, s["spk"]) != spk]
        cands = []
        for s in mine:
            dur = s["end"] - s["start"]
            gap = min([min(abs(s["start"] - o["end"]), abs(o["start"] - s["end"])) for o in others] or [9])
            overlap = any(o["start"] < s["end"] and s["start"] < o["end"] for o in others)
            if overlap or dur < 1.0:
                continue
            clip = x[int(s["start"] * sr):int(s["end"] * sr)]
            loud = 20 * np.log10(np.sqrt(np.mean(clip ** 2)) + 1e-9)
            # điểm: ưu tiên câu dài 2-8s, cách xa người khác, đủ to
            score = min(dur, 8) - max(dur - 10, 0) + min(gap, 1.0) * 2 + (loud + 40) / 10
            cands.append((score, s, clip))
        cands.sort(key=lambda c: -c[0])
        picked, total = [], 0.0
        for score, s, clip in cands:
            if total >= min_total:
                break
            clip = clip[: int((max_total - total) * sr)]
            picked.append((s, clip))
            total += len(clip) / sr
        if not picked:
            print(f"  người {spk}: ⚠ không có đoạn đủ sạch — sẽ dùng giọng mặc định")
            index[spk] = {"ok": False, "seconds": 0}
            continue
        picked.sort(key=lambda p: p[0]["start"])
        gap = np.zeros(int(0.25 * sr), np.float32)
        ref = np.concatenate([np.concatenate([c, gap]) for _, c in picked])
        sf.write(wd / f"voices/spk{spk}.wav", ref, sr)
        (wd / f"voices/spk{spk}.txt").write_text("，".join(p[0]["zh"].rstrip("。") for p in picked) + "。", encoding="utf-8")
        index[spk] = {"ok": total >= 3.0, "seconds": round(total, 1), "lines": len(mine),
                      "clips": [[round(p[0]["start"], 2), round(p[0]["end"], 2)] for p in picked]}
        flag = "" if total >= min_total else f"  ⚠ chỉ có {total:.1f}s (nên ≥{min_total:.0f}s)"
        print(f"  người {spk}: {len(mine)} câu → giọng mẫu {total:.1f}s từ {len(picked)} đoạn{flag}")
    write_json(wd / "voices/index.json", {str(k): v for k, v in index.items()})
    print(f"  → {len(spks)} người nói. Nghe thử voices/spk*.wav; nhận nhầm thì sửa speakers.json (merge) rồi chạy lại.")
