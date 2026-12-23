"""[6b] AI kiểm tra và sửa câu cho giọng Việt khớp thời gian người gốc nói."""
import json
from pathlib import Path

import numpy as np

from douyin_dub.ai import prompts
from douyin_dub.pipeline import config as cfg
from douyin_dub.ai.llm import ask_json_array
from douyin_dub.pipeline.config import MAX_SPEEDUP
from douyin_dub.pipeline.prosody import load_prosody
from douyin_dub.pipeline.segments import iter_parts, seg_clauses
from douyin_dub.pipeline.terms import load_sheet
from douyin_dub.pipeline.tts import any_vc, finalize_voices, tts_parts
from douyin_dub.pipeline.util import done, duration, progress, read_json, write_json


SYNC_MIN_FILL = 0.70           # giọng Việt phải lấp ≥70% thời gian người gốc nói vế đó


SYNC_MAX_OVERFLOW = 0.20       # không được đè sang vế sau quá 0.2s


SYNC_ROUNDS = 3


def _sync_status(m: dict) -> str:
    if m["overflow"] > SYNC_MAX_OVERFLOW:
        return "dài"
    if m["fill"] < SYNC_MIN_FILL:
        return "ngắn"
    return "ok"


def _sync_rewrite(bad: list[dict], rows: list, terms: dict, sheet: str = "") -> dict[int, str]:
    """AI reviewer: viết lại các vế lệch thời gian cho đúng số ký tự cần, giữ nghĩa, nối mạch với vế trước/sau."""
    items = []
    for k, m in bad:
        s, j, c, text = rows[k]
        # số ký tự cần: theo tốc độ đọc thật của chính vế này (raw), nhắm lấp ~90% thời gian gốc
        cps = len(text) / max(m.get("raw_speech") or m["raw_dur"], 0.2)   # chỉ tính phần có tiếng
        want = 0.9 * m["target"] if m["status"] == "ngắn" else min(0.9 * m["target"], m["avail"] * MAX_SPEEDUP * 0.95)
        items.append({"key": k, "spk": s["spk"], **({"who": s["who"], "to": s.get("to")} if s.get("who") else {}),
                      "zh": c["zh"], "vi": text, "len_now": len(text),
                      "len_target": max(3, int(want * cps)),
                      "can": "DÀI HƠN" if m["status"] == "ngắn" else "NGẮN HƠN",
                      "truoc": rows[k - 1][3] if k > 0 else "", "sau": rows[k + 1][3] if k + 1 < len(rows) else ""})
    prompt = prompts.render("sync_rewrite", cfg.WD, terms=terms, sheet=sheet or "(chưa có)", items=items)
    want = {k for k, _ in bad}
    out = {}
    try:
        rows = ask_json_array(prompt, kind="fast")
    except ValueError as e:
        print(f"  ! Không đọc được câu viết lại ({str(e)[:120]}) → giữ nguyên vòng này", flush=True)
        rows = []
    for t in rows:
        try:
            k = int(t.get("key"))
        except (TypeError, ValueError):
            continue
        if k in want and isinstance(t.get("vi"), str) and t["vi"].strip():
            out[k] = t["vi"].strip()
    return out


def _apply_text(segs: list, s_id: int, j: int, text: str):
    s = next(x for x in segs if x["id"] == s_id)
    parts = list(s.get("vi_parts") or [s["vi"]])
    if " ".join(parts) != s["vi"] or len(parts) != len(seg_clauses(s)):
        parts = [s["vi"]]
    parts[j] = text
    s["vi_parts"], s["vi"] = parts, " ".join(parts)


def step_sync(wd: Path, force=False):
    """Đo độ khớp từng vế → vế lệch thì AI reviewer viết lại → đọc lại → đo lại (tối đa SYNC_ROUNDS vòng).
    Kết quả: sync_report.json; vế vẫn lệch được đánh dấu needs_review cho người xem."""
    print("[6b] Kiểm tra & sửa đồng bộ (AI reviewer)")
    if done(wd, "sync_report.json", force=force):
        return
    terms = read_json(wd / "terms.json") if (wd / "terms.json").exists() else {}
    total, pros = duration(wd / "input.mp4"), load_prosody(wd)
    manifest = read_json(wd / "tts/manifest.json")
    history = []
    draft = any_vc(wd, list(iter_parts(read_json(wd / "segments.vi.json"), include_overlays=False)))
    hi = 0.3 if draft else 1.0                               # vc: 30% đầu là khớp thời gian (nhanh), 70% là đổi giọng
    for rnd in range(1, SYNC_ROUNDS + 1):
        segs = read_json(wd / "segments.vi.json")
        rows = list(iter_parts(segs, include_overlays=False))
        if len(rows) != len(manifest):                       # dữ liệu đổi từ ngoài → đọc lại toàn bộ
            done_ = tts_parts(wd, rows, list(range(len(rows))), pros, total, report=False, draft=draft)
            manifest = [done_[k] for k in range(len(rows))]
        for m in manifest:
            m["status"] = _sync_status(m)
        bad = [(k, m) for k, m in enumerate(manifest) if m["status"] != "ok"]
        history.append({"round": rnd, "bad": len(bad), "total": len(manifest)})
        progress(hi * rnd / (SYNC_ROUNDS + 0.5))
        print(f"  vòng {rnd}: {len(manifest) - len(bad)}/{len(manifest)} vế khớp"
              + (f" — sửa {len(bad)} vế ({sum(m['status'] == 'ngắn' for _, m in bad)} ngắn, "
                 f"{sum(m['status'] == 'dài' for _, m in bad)} dài)" if bad else ""))
        if not bad:
            break
        if rnd == SYNC_ROUNDS:
            break
        new = _sync_rewrite(bad, rows, terms, load_sheet(wd))
        trial = json.loads(json.dumps(segs))                 # đọc thử câu mới trước, chưa ghi vào bản dịch
        for k, text in new.items():
            s, j, c, _ = rows[k]
            _apply_text(trial, s["id"], j, text)
        res = tts_parts(wd, list(iter_parts(trial, include_overlays=False)), list(new), pros, total, report=False, draft=draft,
                        keep=manifest)
        for k, m in res.items():
            if m.get("tts_error"):                           # đọc lỗi → giữ cả chữ lẫn âm thanh cũ (luôn khớp nhau)
                manifest[k] = m
                continue
            s, j, c, _ = rows[k]
            _apply_text(segs, s["id"], j, new[k])
            manifest[k] = m
        write_json(wd / "segments.vi.json", segs)
        write_json(wd / "tts/manifest.json", manifest)
    write_json(wd / "tts/manifest.json", manifest)
    if finalize_voices(wd, span=(hi, 1.0)):
        manifest = read_json(wd / "tts/manifest.json")       # độ dài sau đổi giọng (gần như y nguyên bản nháp)
    for m in manifest:
        m["status"] = _sync_status(m)
    write_json(wd / "tts/manifest.json", manifest)
    review = [{"id": m["id"], "part": m["part"], "start": m["start"], "text": m["text"],
               "status": m["status"] if m["status"] != "ok" else "không đọc lại được",
               "fill": m["fill"], "overflow": m["overflow"], **({"tts_error": m["tts_error"]} if m.get("tts_error") else {})}
              for m in manifest if m["status"] != "ok" or m.get("tts_error")]
    fills = np.array([m["fill"] for m in manifest])
    report = {"rounds": history, "parts": len(manifest), "ok": len(manifest) - len(review),
              "fill_mean": round(float(fills.mean()), 2), "needs_review": review}
    write_json(wd / "sync_report.json", report)
    print(f"  → khớp {report['ok']}/{report['parts']} vế, lấp trung bình {report['fill_mean'] * 100:.0f}%"
          + (f"; {len(review)} vế cần người xem (sync_report.json → needs_review)" if review else ""))
