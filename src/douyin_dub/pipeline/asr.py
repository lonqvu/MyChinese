"""[3] Nhận dạng lời nói tiếng Trung (FunASR): chữ + mốc thời gian + người nói, chia vế câu."""
import os
import re
import time
from pathlib import Path

from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.config import DEVICE
from douyin_dub.pipeline.util import done, read_json, sh, write_json


FUNASR_MODELS = {                 # tên ngắn của FunASR → mã model trên ModelScope
    "paraformer-zh": "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
    "fsmn-vad": "iic/speech_fsmn_vad_zh-cn-16k-common-pytorch",
    "ct-punc": "iic/punc_ct-transformer_cn-en-common-vocab471067-large",
    "cam++": "iic/speech_campplus_sv_zh-cn_16k-common",
    "sensevoice": "iic/SenseVoiceSmall",
}


def local_model(name: str) -> str:
    """Model đã có trên máy → trả đường dẫn thư mục (FunASR dùng thẳng, KHÔNG hỏi lại ModelScope).
    FunASR 1.4 mỗi lần nạp đều hỏi server ModelScope "có bản mới không"; hỏi lỗi (mạng, ổ đầy) thì nó
    nuốt lỗi và báo khó hiểu "'paraformer-zh' is not registered". Chưa có trên máy → trả tên để tải."""
    mid = FUNASR_MODELS.get(name, name)
    org, repo = mid.split("/", 1)
    ms = Path(os.environ.get("MODELSCOPE_CACHE", Path.home() / ".cache/modelscope"))
    cands = []
    for root in (ms / "models", ms / "hub" / "models", ms / "hub", ms):
        cands += [root / org / repo, root / f"{org}--{repo}" / "snapshots" / "master"]
        snap = root / f"{org}--{repo}" / "snapshots"
        if snap.is_dir():
            cands += sorted(snap.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    for c in cands:
        if (c / "configuration.json").exists() and (any(c.glob("*.pt")) or any(c.glob("*.bin"))):
            return str(c)
    return name if name in ("paraformer-zh", "fsmn-vad", "ct-punc", "cam++") else mid   # tên FunASR tự hiểu / mã đầy đủ


def _one_speaker(wd: Path):
    """Dự án đã nhận dạng xong trước đó rồi mới bật "1 người nói": đổi mọi câu về người 0 ở cả bản Trung lẫn
    bản dịch (không gộp câu — giữ nguyên số thứ tự câu để bản dịch, lời đã sửa không bị lệch)."""
    changed = False
    for name in ("segments.zh.json", "segments.vi.json"):
        p = wd / name
        if p.exists():
            segs = read_json(p)
            if any(s.get("spk", 0) != 0 for s in segs):
                for s in segs:
                    s.setdefault("vspk", s.get("spk", 0))      # vẫn nhớ giọng thật để biết ai nói câu nào
                    s["spk"] = 0
                write_json(p, segs)
                changed = True
    if changed:
        print("  Chỉ 1 người nói: gộp mọi câu về cùng 1 người (bỏ kết quả phân tích nhân vật)", flush=True)


def step_asr(wd: Path, force=False):
    print("[3] Nhận dạng tiếng Trung (FunASR)")
    if done(wd, "segments.zh.json", force=force):
        if cfg.SINGLE_SPEAKER:
            _one_speaker(wd)
        return
    from funasr import AutoModel
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wd / "audio/vocals.wav",
        "-ac", "1", "-ar", "16000", wd / "audio/vocals_16k.wav"])
    model_paths = {n: local_model(n) for n in ("paraformer-zh", "fsmn-vad", "ct-punc", "cam++")}
    missing = [n for n, p in model_paths.items() if p == n]
    if missing:
        print(f"  Chưa có model {', '.join(missing)} trên máy → tải từ ModelScope (lần đầu ~2GB, mạng chậm có thể mất 10–30 phút).", flush=True)
    else:
        print("  Đang nạp model nhận dạng từ máy (không cần mạng)…", flush=True)
    for n, p in model_paths.items():
        print(f"    {n}: {p}", flush=True)
    t0 = time.time()
    model = AutoModel(model=model_paths["paraformer-zh"], vad_model=model_paths["fsmn-vad"], device=DEVICE, disable_update=True,
                      punc_model=model_paths["ct-punc"], spk_model=model_paths["cam++"], check_latest=False)
    print(f"  Nạp model xong sau {time.time() - t0:.0f}s. Đang nhận dạng trên {DEVICE.upper()}"
          + (" (CPU sẽ chậm hơn GPU nhiều lần)" if DEVICE == "cpu" else "") + "…", flush=True)
    audio_path = str(wd / "audio/vocals_16k.wav")
    try:
        res = model.generate(input=audio_path, batch_size_s=300)
    except RuntimeError as e:
        if not re.search(r"out of memory|cuda.*memory|memory.*alloc", str(e), re.I):
            raise
        # Video dài có thể làm lô 300 giây vượt VRAM. Thử lô nhỏ hơn trước;
        # nếu card vẫn không đủ, giải phóng model GPU và nhận dạng bằng CPU.
        import gc
        try:
            import torch
        except ImportError:
            torch = None
        recovered = False
        for batch_s in (60, 20, 5):
            print(f"  GPU thiếu bộ nhớ; thử lại với lô {batch_s} giây…", flush=True)
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
            try:
                res = model.generate(input=audio_path, batch_size_s=batch_s)
                recovered = True
                break
            except RuntimeError as retry_error:
                if not re.search(r"out of memory|cuda.*memory|memory.*alloc", str(retry_error), re.I):
                    raise
        if not recovered:
            print("  GPU vẫn thiếu bộ nhớ; chuyển nhận dạng sang CPU (có thể chậm hơn)…", flush=True)
            del model
            gc.collect()
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
            model = AutoModel(model=model_paths["paraformer-zh"], vad_model=model_paths["fsmn-vad"], device="cpu",
                              disable_update=True, punc_model=model_paths["ct-punc"], spk_model=model_paths["cam++"],
                              check_latest=False)
            res = model.generate(input=audio_path, batch_size_s=20)
    info = res[0].get("sentence_info") if res else None
    if not info:
        if cfg.TEXT_FROM in ("auto", "screen"):      # video không có lời nói → lấy lời từ chữ trên video
            print("  → không nghe thấy lời nói nào" + (" (sẽ thử lấy lời từ chữ trên video)" if cfg.TEXT_FROM == "auto" else ""))
            write_json(wd / "segments.zh.json", [])
            write_json(wd / "asr_voices.json", [])
            return
        raise RuntimeError("Không nhận dạng được lời nói nào. Video chỉ có chữ, không có tiếng nói? "
                           "Chọn \"Lấy lời từ: Chữ trên video\" rồi chạy lại.")
    segs = []
    for s in info:
        text = s["text"].strip()
        if not text:
            continue
        st, en = s["start"] / 1000, s["end"] / 1000
        cts = chars_ts_from_funasr(text, s.get("timestamp") or [])
        segs.append({"id": len(segs), "start": round(st, 3), "end": round(en, 3),
                     "spk": 0 if cfg.SINGLE_SPEAKER else int(s.get("spk", 0)), "vspk": int(s.get("spk", 0)), "zh": text,
                     "clauses": split_clauses(cts, st, en) if cts else [whole_clause(text, st, en)]})
    merged = merge_segments(segs)
    # giọng nào nói lúc nào (giữ riêng): lời lấy từ chữ trên video vẫn biết câu chữ nào là giọng ai
    write_json(wd / "asr_voices.json", [[s["start"], s["end"], s["vspk"]] for s in segs])
    write_json(wd / "segments.zh.json", merged)
    n_cl = sum(len(s["clauses"]) for s in merged)
    print(f"  → {len(segs)} đoạn, gộp còn {len(merged)} câu, {n_cl} vế")


PUNCT = set("，。！？、；：,.!?;:…")


def whole_clause(text, start, end):
    return {"start": round(start, 3), "end": round(end, 3), "speech_end": round(end, 3), "zh": text}


def chars_ts_from_funasr(text: str, ts_ms: list) -> list[tuple[str, float]]:
    """Ghép từng chữ (không tính dấu câu) với mốc thời gian FunASR trả về. Lệch số lượng → []."""
    chars = [c for c in text if c not in PUNCT and not c.isspace()]
    if not ts_ms or len(chars) != len(ts_ms):
        return []
    out, k = [], 0
    for c in text:
        if c.isspace():
            continue
        if c in PUNCT:
            out.append((c, out[-1][1] if out else ts_ms[0][0] / 1000))
        else:
            out.append((c, ts_ms[k][0] / 1000))
            k += 1
    return out


def split_clauses(chars_ts: list[tuple[str, float]], seg_start: float, seg_end: float,
                  min_dur: float = 1.0) -> list[dict]:
    """Tách câu thành các vế theo dấu câu, mỗi vế có mốc bắt đầu thật (từ timestamp từng chữ).
    Vế ngắn hơn min_dur được gộp vào vế bên cạnh để TTS không bị vụn."""
    cl, cur, cur_st, last_t = [], "", None, seg_start
    for ch, t in chars_ts:
        if ch in PUNCT:
            if cur:
                cl.append({"start": cur_st, "speech_end": last_t + 0.25, "zh": cur + ch})
                cur, cur_st = "", None
            elif cl:
                cl[-1]["zh"] += ch
            continue
        cur_st = t if cur_st is None else cur_st
        cur, last_t = cur + ch, t
    if cur:
        cl.append({"start": cur_st, "speech_end": last_t + 0.25, "zh": cur})
    if not cl:
        return []
    for i, c in enumerate(cl):
        c["start"] = max(c["start"], seg_start)
        c["end"] = cl[i + 1]["start"] if i + 1 < len(cl) else seg_end
        c["speech_end"] = min(c["speech_end"], c["end"])
    merged = []
    for c in cl:
        if merged and not TURN_END.search(merged[-1]["zh"]) and (
                c["end"] - c["start"] < min_dur or merged[-1]["end"] - merged[-1]["start"] < min_dur):
            merged[-1]["zh"] += c["zh"]
            merged[-1]["end"], merged[-1]["speech_end"] = c["end"], c["speech_end"]
        else:
            merged.append(dict(c))
    return [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in c.items()} for c in merged]


TURN_END = re.compile(r"[？！?!]\s*$")          # hỏi / cảm thán xong → câu sau rất hay là người khác đáp


def merge_segments(segs, max_gap=0.8, short=2.0, max_dur=8.0):
    """Gộp các mảnh ngắn bị ASR/VAD cắt giữa câu (vd '今年呢是。' + '武汉大学建校130周年。').
    Không gộp sau câu hỏi / cảm thán, và câu đã có dấu chấm thì chỉ gộp khi gần như liền (≤0.3s):
    hỏi – đáp nhanh của 2 người hay bị nhận nhầm là 1 người, gộp vào sẽ thành 1 dòng phụ đề."""
    out = []
    for s in segs:
        s = dict(s, clauses=list(s.get("clauses") or [whole_clause(s["zh"], s["start"], s["end"])]))
        prev = out[-1] if out else None
        gap = s["start"] - prev["end"] if prev else 0
        if (prev and s["spk"] == prev["spk"] and s.get("vspk") == prev.get("vspk")   # khác giọng: không gộp
                and not TURN_END.search(prev["zh"])
                and gap <= (0.3 if re.search(r"[。.…]\s*$", prev["zh"]) else max_gap)
                and (prev["end"] - prev["start"] < short or s["end"] - s["start"] < short)
                and s["end"] - prev["start"] <= max_dur):
            prev["zh"] = prev["zh"].rstrip("。.") + "，" + s["zh"]
            prev["end"] = s["end"]
            prev["clauses"][-1]["end"] = s["clauses"][0]["start"]
            prev["clauses"] += s["clauses"]
        else:
            out.append(s)
    for i, s in enumerate(out):
        s["id"] = i
    return out
