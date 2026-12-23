"""[3c] Ngữ điệu: cảm xúc, cao độ, tốc độ nói của người gốc để giọng Việt đọc theo."""
import re
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from douyin_dub.pipeline.asr import local_model
from douyin_dub.pipeline.config import DEVICE, PITCH_FOLLOW
from douyin_dub.pipeline.mode import screen_mode
from douyin_dub.pipeline.util import done, HAN, progress, read_json, write_json


def analyze_audio(x: np.ndarray, sr: int) -> dict:
    """Âm lượng (dB), cao độ trung vị (Hz) và độ biến thiên cao độ (semitone) của 1 đoạn giọng."""
    rms = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
    out = {"db": round(20 * np.log10(rms), 2), "f0": None, "f0_range": None}
    try:
        import parselmouth
        f0 = parselmouth.Sound(x.astype(np.float64), sr).to_pitch(time_step=0.01, pitch_floor=65,
                                                                  pitch_ceiling=500).selected_array["frequency"]
        f0 = f0[f0 > 0]
        if len(f0) > 10:
            st = 12 * np.log2(f0 / np.median(f0))
            out["f0"] = round(float(np.median(f0)), 1)
            out["f0_range"] = round(float(np.percentile(st, 90) - np.percentile(st, 10)), 2)
    except ImportError:
        pass
    return out


_EMO = {"HAPPY", "SAD", "ANGRY", "NEUTRAL", "FEARFUL", "DISGUSTED", "SURPRISED"}


_EVT = {"Laughter", "Applause", "Cry", "BGM", "Cough", "Sneeze"}


def release_sensevoice():
    """Bỏ model SenseVoice đã nạp (free_gpu gọi để trả VRAM); lần sau cần thì nạp lại."""
    globals().pop("_SV", None)


def _sensevoice():
    """Nạp SenseVoice 1 lần. Nạp hỏng (thiếu model, mạng chặn ModelScope…) thì NHỚ là hỏng → không thử lại
    cho từng câu (trước đây mỗi câu thử tải lại → bước ngữ điệu mất hơn 10 phút)."""
    global _SV
    if "_SV" not in globals():
        t0 = time.time()
        try:
            from funasr import AutoModel
            _SV = AutoModel(model=local_model("sensevoice"), device=DEVICE, disable_update=True, check_latest=False)
        except Exception as e:  # noqa: BLE001
            _SV = None
            print(f"  ! Không nạp được SenseVoice ({type(e).__name__}: {str(e)[:160]}) sau {time.time() - t0:.0f}s"
                  " → bỏ qua nhận cảm xúc, video vẫn chạy tiếp", flush=True)
    return _SV


def _tags(text: str) -> tuple[str, str]:
    tags = re.findall(r"<\|([A-Za-z_]+)\|>", text)
    return next((t for t in tags if t in _EMO), ""), next((t for t in tags if t in _EVT), "")


def detect_emotion(wav: Path) -> tuple[str, str]:
    """Nhãn cảm xúc + sự kiện âm thanh từ SenseVoice (FunASR). Trả ('', '') nếu không dùng được."""
    sv = _sensevoice()
    if sv is None:
        return "", ""
    try:
        return _tags(sv.generate(input=str(wav), language="zh", use_itn=False)[0]["text"])
    except Exception:  # noqa: BLE001
        return "", ""


def detect_emotions(wavs: list[Path]) -> list[tuple[str, str]]:
    """Nhận cảm xúc cho nhiều đoạn trong 1 lần gọi SenseVoice (nhanh hơn gọi từng đoạn)."""
    sv = _sensevoice()
    if sv is None:
        return [("", "")] * len(wavs)
    t0 = time.time()
    try:
        res = sv.generate(input=[str(w) for w in wavs], language="zh", use_itn=False, batch_size=16)
        if len(res) == len(wavs):
            print(f"  cảm xúc: {len(wavs)} câu trong {time.time() - t0:.0f}s", flush=True)
            return [_tags(r["text"]) for r in res]
    except Exception as e:  # noqa: BLE001
        print(f"  ! SenseVoice chạy cả lô lỗi ({str(e)[:120]}) → chạy từng câu", flush=True)
    return [detect_emotion(w) for w in wavs]          # model đã nạp → từng câu vẫn nhanh


PITCH_MAX = 1.5                                           # tối đa ±1.5 nửa cung, quá mức này nghe như đổi người


RATE_FOLLOW = 0.6


def _pitch_shift(f: dict, m_f0: float) -> float:
    """Độ lệch cao độ của câu so với giọng thường của người đó, đã giảm nhẹ.
    Bỏ qua khi phép đo không đáng tin: lẫn nhạc/tiếng cười, hoặc lệch quá xa (đo nhầm quãng 8)."""
    if not f.get("f0") or not m_f0:
        return 0.0
    if f.get("event") and f["event"] not in ("Speech", ""):
        return 0.0
    ratio = f["f0"] / m_f0
    if not 0.7 < ratio < 1.45:
        return 0.0
    return round(float(np.clip(12 * np.log2(ratio) * PITCH_FOLLOW, -PITCH_MAX, PITCH_MAX)), 1)


def step_prosody(wd: Path, force=False, emotion=True):
    """Đo ngữ điệu từng câu gốc so với mức trung bình của chính người nói đó → prosody.json.
    Chỉ chuyển đặc trưng tổng thể (nhanh/chậm, to/nhỏ, cao/trầm, cảm xúc) — KHÔNG chép đường cao độ,
    vì tiếng Trung và tiếng Việt đều có thanh điệu, chép contour sẽ làm sai dấu tiếng Việt."""
    print("[3c] Phân tích ngữ điệu câu gốc")
    if done(wd, "prosody.json", force=force):
        return
    if screen_mode(wd):
        print("  bỏ qua — lời lấy từ chữ trên video, không có giọng gốc để đo")
        write_json(wd / "prosody.json", {})
        return
    segs = read_json(wd / "segments.zh.json")
    x, sr = sf.read(wd / "audio/vocals.wav", dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    (wd / "tts").mkdir(exist_ok=True)
    feats, t0 = {}, time.time()
    segs = [s for s in segs if not s.get("overlay_text") and not s.get("ocr_fill")]
    for n_, s in enumerate(segs):
        progress(0.7 * n_ / max(len(segs), 1))
        clip = x[int(s["start"] * sr):int(s["end"] * sr)]
        f = analyze_audio(clip, sr)
        f["rate"] = len(HAN.findall(s["zh"])) / max(s["end"] - s["start"], 0.3)   # âm tiết / giây
        if emotion:
            tmp = wd / f"tts/emo_{s['id']:04}.wav"
            sf.write(tmp, clip, sr)
            f["_emo_wav"] = tmp
        feats[s["id"]] = f
    print(f"  đo cao độ / âm lượng: {len(segs)} câu trong {time.time() - t0:.0f}s", flush=True)
    if emotion and feats:
        ids = list(feats)
        for i, (emo, ev) in zip(ids, detect_emotions([feats[i].pop("_emo_wav") for i in ids])):
            feats[i]["emotion"], feats[i]["event"] = emo, ev
    # so với mức trung vị của từng người nói
    out = {}
    for spk in {s["spk"] for s in segs}:
        ids = [s["id"] for s in segs if s["spk"] == spk]
        med = lambda k: float(np.median([feats[i][k] for i in ids if feats[i].get(k) is not None] or [0]))
        m_rate, m_db, m_f0 = med("rate"), med("db"), med("f0")
        for i in ids:
            f = feats[i]
            out[i] = {
                "rate_pct": int(np.clip((f["rate"] / m_rate - 1) * 100 * RATE_FOLLOW, -10, 12)) if m_rate else 0,
                "gain_db": round(float(np.clip(f["db"] - m_db, -4, 4)), 1),
                "pitch_st": _pitch_shift(f, m_f0),
                "emotion": f.get("emotion", ""), "event": f.get("event", ""),
                "raw": f,
            }
    write_json(wd / "prosody.json", {str(k): v for k, v in sorted(out.items())})
    emo = [v["emotion"] for v in out.values() if v["emotion"] and v["emotion"] != "NEUTRAL"]
    print(f"  → {len(out)} câu; cảm xúc khác trung tính: {len(emo)} ({', '.join(sorted(set(emo))) or '-'})")


def load_prosody(wd: Path) -> dict:
    p = wd / "prosody.json"
    return {int(k): v for k, v in read_json(p).items()} if p.exists() else {}
