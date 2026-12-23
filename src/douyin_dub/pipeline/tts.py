"""[6] Lồng tiếng: đọc từng vế (Edge, Piper, VieNeu, ElevenLabs, Seed-VC), co giãn cho khớp thời gian."""
import asyncio
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from douyin_dub.voice import library as voices_lib
from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.config import (MAX_SPEEDUP, PIPER_MODEL, SEEDVC_BATCH, SR, TRIM_SILENCE, TTS_BASE,
    VOICE_RMS_DB, VOICES)
from douyin_dub.pipeline.elevenlabs import eleven_tts
from douyin_dub.pipeline.mode import screen_mode
from douyin_dub.pipeline.prosody import load_prosody
from douyin_dub.pipeline.seedvc import seed_vc, seedvc_python, vc_batch, vc_groups
from douyin_dub.pipeline.segments import iter_parts
from douyin_dub.pipeline.speakers import load_speakers, resolve_spk, voice_ref
from douyin_dub.pipeline.util import done, duration, progress, read_json, sh, write_json


MIN_SLOWDOWN = 0.85            # giãn chậm tối đa (đọc chậm hơn 15% vẫn tự nhiên)


# giọng VieNeu luân phiên theo người nói (nam, nữ, nam, nữ…) — đủ nhiều nên không cần đổi cao độ như Edge
VIENEU_VOICES = [v.strip() for v in (os.getenv("VIENEU_VOICES") or
                 "Hải Đăng,Ngọc Huyền,Thiện Minh,Mai Anh,Quang Sơn,Trúc Ly,Minh Đức,Thùy Dung").split(",") if v.strip()]


_BASE_FAIL = {"warned": False}


def base_engine() -> str:
    """auto: có VieNeu (menu 5) và nạp được → VieNeu (chạy trên máy, không bị Microsoft chặn); không → Edge."""
    if TTS_BASE == "edge" or _BASE_FAIL["warned"]:
        return "edge"
    if TTS_BASE == "vieneu" or voices_lib.vieneu_available():
        return "vieneu"
    return "edge"


def base_tts(text: str, spk: int, out: Path, rate_pct: int = 0, pitch_st: float = 0.0, edge_extra: bool = True):
    """Giọng đọc thường của người nói spk (VieNeu hoặc Edge). VieNeu hỏng → chuyển hẳn sang Edge cho cả video."""
    if base_engine() == "vieneu":
        try:
            voices_lib.synth(f"vieneu:{VIENEU_VOICES[spk % len(VIENEU_VOICES)]}", text, out, rate_pct, pitch_st)
            return
        except Exception as e:  # noqa: BLE001
            _BASE_FAIL["warned"] = True
            print(f"  ! VieNeu lỗi ({type(e).__name__}: {str(e)[:200]}) → đọc bằng Edge cho phần còn lại", flush=True)
    extra = [0, 0, 2, 2, -2, -2, 4, 4][spk % 8] if edge_extra else 0   # Edge chỉ có 2 giọng Việt → thêm cao độ
    asyncio.run(_tts_one(text, VOICES[spk % len(VOICES)], out, rate_pct, pitch_st + extra))


async def _tts_one(text: str, voice: str, out: Path, rate_pct: int = 0, pitch_st: float = 0.0):
    # ~8Hz mỗi nửa cung ở giọng nói thường; gọi qua cổng chung của voices_lib (giới hạn tần suất, thử lại đồng bộ)
    await voices_lib.edge_one(text, voice, out, rate_pct, int(round(pitch_st * 8)))


_ENGINES = {}


_ENGINE_LOCK = threading.Lock()        # nhiều luồng đọc song song → chỉ 1 luồng nạp model giọng


def spk_voice(wd: Path, spk: int) -> str | None:
    """Giọng đã chọn cho người nói (tab Người nói → speakers.json "tts"), không có thì giọng chung của video."""
    return load_speakers(wd).get("tts", {}).get(str(spk)) or cfg.DEFAULT_VOICE


def voice_for(wd: Path, spk: int) -> tuple[str, str | None]:
    """(cách đọc, mã giọng): cách đọc là edge/piper/clone/eleven/vc như cũ, hoặc "lib" = giọng trong voices_lib."""
    v = spk_voice(wd, resolve_spk(wd, spk))
    if screen_mode(wd) and (v or cfg.TTS_ENGINE) in ("vc", "clone", "eleven"):
        return "edge", None                         # lời từ chữ: không có giọng người gốc để bắt chước
    if not v:
        return cfg.TTS_ENGINE, None
    if v in ("vc", "clone", "eleven"):
        if v == "vc" and seedvc_python() == sys.executable:
            return "edge", None                     # chọn giống người gốc mà chưa cài Seed-VC → giọng thường
        return v, None
    return "lib", v


def synth(wd: Path, text: str, spk: int, out: Path, rate_pct: int = 0, pitch_st: float = 0.0, draft: bool = False):
    """Đọc 1 câu bằng giọng của người nói spk, theo engine đang chọn.
    draft=True (chỉ ý nghĩa với vc): đọc giọng Edge, CHƯA đổi giọng — để đo/khớp thời gian cho nhanh."""
    eng, lib_voice = voice_for(wd, spk)
    spk = resolve_spk(wd, spk)
    if eng == "lib":                                 # giọng chọn trong thư viện giọng (nghe thử trên web)
        voices_lib.synth(lib_voice, text, out, rate_pct, pitch_st)
    elif eng == "edge":                              # giọng thường: VieNeu nếu có, không thì Edge
        base_tts(text, spk, out, rate_pct, pitch_st)
    elif eng == "piper":
        import wave
        from piper import PiperVoice, SynthesisConfig
        with _ENGINE_LOCK:
            if "piper" not in _ENGINES:
                _ENGINES["piper"] = PiperVoice.load(PIPER_MODEL)
        tmp = Path(str(out) + ".tmp.wav")
        with wave.open(str(tmp), "wb") as w:
            _ENGINES["piper"].synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=1 / (1 + rate_pct / 100)))
        shift = [0, -4, 3, -2, 5, -6, 2, -3][spk % 8] + pitch_st      # mỗi người 1 độ cao giọng khác
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-af", f"rubberband=pitch={2 ** (shift / 12):.4f}",
            "-f", "wav", out])
        tmp.unlink()
    elif eng == "clone":
        # Clone giọng thật của từng người từ voices/spk{N}.wav (bước voices tạo ra)
        from vieneu import Vieneu
        with _ENGINE_LOCK:
            if "clone" not in _ENGINES:
                _ENGINES["clone"] = Vieneu()
        ref = voice_ref(wd, spk)
        if not ref.exists():
            raise FileNotFoundError(f"Chưa có giọng mẫu cho người {spk}: {ref} — chạy bước voices trước")
        v = _ENGINES["clone"]
        tmp = Path(str(out) + ".tmp.wav")
        v.save(v.infer(text, ref_audio=str(ref)), str(tmp))
        # giọng clone đã mang âm sắc người gốc → chỉ chỉnh thêm tốc độ theo prosody
        f = f"atempo={1 + rate_pct / 100:.3f}" if rate_pct else "anull"
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-af", f, "-f", "wav", out])
        tmp.unlink()
    elif eng == "eleven":
        eleven_tts(wd, text, spk, out, rate_pct)
    elif eng == "vc":
        # đọc bằng giọng TTS thường (giữ đúng thanh điệu tiếng Việt) → Seed-VC đổi âm sắc sang giọng người gốc
        if draft:
            base_tts(text, spk, out, rate_pct, 0.0, edge_extra=False)
            return
        base = Path(str(out) + ".base.mp3")
        base_tts(text, spk, base, rate_pct, 0.0, edge_extra=False)
        seed_vc(base, voice_ref(wd, spk), out)
        base.unlink()
    else:
        raise ValueError(f"TTS engine không hỗ trợ: {eng}")


_LEAD, _TAIL = 0.03, 0.08                                   # chừa lại trước / sau phần có tiếng (giây)


def _frames_db(x: np.ndarray, sr: int, win: float = 0.01) -> np.ndarray:
    n = max(1, int(win * sr))
    m = len(x) // n
    if m == 0:
        return np.zeros(0, dtype=np.float32)
    return 20 * np.log10(np.sqrt(np.mean(x[:m * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)


def soft_limit(x: np.ndarray, knee: float = 0.75, ceil: float = 0.95) -> np.ndarray:
    """Giới hạn đỉnh mềm: dưới `knee` giữ nguyên, trên đó nén dần về `ceil` (không vỡ tiếng như cắt cứng)."""
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    y = x.copy()
    y[over] = np.sign(x[over]) * (knee + (ceil - knee) * np.tanh((a[over] - knee) / (ceil - knee)))
    return y


def prepare_voice(raw: Path, gain_db: float = 0.0) -> np.ndarray:
    """Câu đọc → mono SR: cắt lặng đầu/cuối, đưa về VOICE_RMS_DB (+ độ to tương đối theo câu gốc), giới hạn đỉnh.
    Giọng Edge, Seed-VC, thư viện… to nhỏ khác nhau → sau bước này mọi câu nghe đều nhau."""
    tmp = raw.with_name(raw.stem + ".dec.wav")
    try:
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", raw, "-ac", "1", "-ar", SR, "-c:a", "pcm_f32le", tmp])
        x, _ = sf.read(tmp, dtype="float32")
    finally:
        tmp.unlink(missing_ok=True)
    if x.ndim > 1:
        x = x.mean(axis=1)
    db = _frames_db(x, SR)
    if not len(db) or db.max() < -60:
        return x
    active = np.where(db > max(db.max() - 35, -60))[0]
    if TRIM_SILENCE:
        a = max(0, int((active[0] * 0.01 - _LEAD) * SR))
        b = min(len(x), int(((active[-1] + 1) * 0.01 + _TAIL) * SR))
        x = x[a:b]
    loud = db[np.where(db > db.max() - 20)[0]]                 # mức to của phần có tiếng (bỏ hơi thở, lặng)
    rms_db = 10 * np.log10(np.mean(10 ** (loud / 10)))
    gain = float(np.clip(VOICE_RMS_DB - rms_db, -12, 12)) + gain_db
    return soft_limit(x * (10 ** (gain / 20))).astype(np.float32)


def fit_to_slot(raw: Path, out: Path, avail: float, gain_db: float = 0.0, target: float | None = None) -> float:
    """Khớp thời lượng 2 chiều: dài hơn chỗ trống → tăng tốc (≤MAX_SPEEDUP);
    ngắn hơn nhiều so với lúc người gốc nói → giãn chậm (≥0.85x). Đã cắt lặng, đều âm lượng, có fade 2 đầu."""
    x = prepare_voice(raw, gain_db)
    d = len(x) / SR
    if avail > 0 and d > avail:
        speed = min(d / avail, MAX_SPEEDUP)
    elif target and d < 0.8 * target:
        speed = max(d / (0.9 * target), MIN_SLOWDOWN)
    else:
        speed = 1.0
    tmp = out.with_name(out.stem + ".fit.wav")
    sf.write(tmp, x, SR, subtype="FLOAT")
    fade_out = max(d / speed - 0.015, 0)
    try:
        sh(["ffmpeg", "-y", "-loglevel", "error", "-i", tmp, "-ac", "1", "-ar", SR, "-filter:a",
            f"atempo={speed:.3f},afade=t=in:d=0.01,afade=t=out:st={fade_out:.3f}:d=0.015", out])
    finally:
        tmp.unlink(missing_ok=True)
    return speed


def speech_span(wav: Path) -> tuple[float, float]:
    """Khoảng thực sự có tiếng nói trong file (bỏ lặng đầu/cuối)."""
    x, sr = sf.read(wav, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    n = int(0.01 * sr)
    if len(x) < n:
        return 0.0, 0.0
    db = 20 * np.log10(np.sqrt(np.mean(x[: len(x) // n * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)
    idx = np.where(db > db.max() - 30)[0]
    return (idx[0] * 0.01, (idx[-1] + 1) * 0.01) if len(idx) else (0.0, 0.0)


_VOCALS = {}


def audio_speech_bounds(wd: Path, start: float, end: float) -> tuple[float, float] | None:
    """Estimate voiced bounds inside an ASR clause to prevent captions spanning silence."""
    p = wd / "audio/vocals.wav"
    if not p.exists() or end - start < 0.15 or end - start > 30:
        return None
    key = str(wd)
    if key not in _VOCALS:
        x, sr = sf.read(p, dtype="float32")
        _VOCALS[key] = (x.mean(axis=1) if x.ndim > 1 else x, sr)
    x, sr = _VOCALS[key]
    a, b = max(0, int(start * sr)), min(len(x), int(end * sr))
    seg = x[a:b]
    n = max(1, int(0.02 * sr))
    count = len(seg) // n
    if count < 4:
        return None
    rms = np.sqrt(np.mean(seg[:count * n].reshape(-1, n) ** 2, axis=1))
    db = 20 * np.log10(rms + 1e-9)
    peak = float(db.max())
    if peak < -48:
        return None
    active = np.where(db > max(peak - 18, -46))[0]
    if len(active) < 3:
        return None
    cuts = np.where(np.diff(active) > 10)[0] + 1
    groups = [g for g in np.split(active, cuts) if len(g) >= 3]
    if not groups:
        return None
    first, last = int(groups[0][0]), int(groups[-1][-1]) + 1
    return max(0.0, start + first * 0.02 - 0.08), min(end, start + last * 0.02 + 0.16)


def real_speech_end(wd: Path, c: dict) -> float:
    """Điểm người gốc thực sự ngừng nói trong vế (đo từ audio), vì hay kéo dài chữ cuối hơn mốc ASR."""
    if screen_mode(wd):                     # lời lấy từ chữ: không có người nói, đọc trong lúc chữ còn hiện
        return c["end"]
    key = str(wd)
    if key not in _VOCALS:
        x, sr = sf.read(wd / "audio/vocals.wav", dtype="float32")
        _VOCALS[key] = (x.mean(axis=1) if x.ndim > 1 else x, sr)
    x, sr = _VOCALS[key]
    a, b = int(c["start"] * sr), int(c["end"] * sr)
    seg = x[a:b]
    n = int(0.02 * sr)
    if len(seg) < n * 3:
        return c["speech_end"]
    db = 20 * np.log10(np.sqrt(np.mean(seg[: len(seg) // n * n].reshape(-1, n) ** 2, axis=1)) + 1e-9)
    idx = np.where(db > db.max() - 20)[0]
    end = c["start"] + (idx[-1] + 1) * 0.02 if len(idx) else c["speech_end"]
    # chỉ cho kéo dài tối đa 0.8s sau mốc chữ cuối (kéo âm cuối), tránh tính nhầm tiếng vỗ tay / ồn nền
    return float(np.clip(end, c["speech_end"], min(c["end"], c["speech_end"] + 0.8)))


def tts_part(wd: Path, rows: list, k: int, pros: dict, total: float, draft: bool = False) -> dict:
    """Đọc 1 vế, khớp thời lượng, trả thông tin đo được (dùng cho cả step_tts và step_sync)."""
    s, j, c, text = rows[k]
    draft = draft and voice_for(wd, s["spk"])[0] == "vc"     # chỉ người nói dùng Seed-VC mới có bản nháp
    c = dict(c, speech_end=real_speech_end(wd, c))
    name = f"{s['id']:04}_{j}"
    raw, wav = wd / f"tts/{name}.mp3", wd / f"tts/{name}.wav"
    p = pros.get(s["id"], {})
    tmp = raw.with_name(raw.stem + ".new.mp3")
    try:
        synth(wd, text, s["spk"], tmp, p.get("rate_pct", 0), p.get("pitch_st", 0.0), draft=draft)
        os.replace(tmp, raw)                       # chỉ thay khi đọc xong trọn vẹn → lỗi thì âm thanh cũ còn nguyên
    finally:
        tmp.unlink(missing_ok=True)
    return measure_part(wd, rows, k, pros, total, draft)


def measure_part(wd: Path, rows: list, k: int, pros: dict, total: float, draft: bool = False) -> dict:
    """File tts/<vế>.mp3 đã có → khớp vào chỗ trống (tốc độ, âm lượng) thành .wav và đo độ khớp."""
    s, j, c, text = rows[k]
    c = dict(c, speech_end=real_speech_end(wd, c))
    name = f"{s['id']:04}_{j}"
    raw, wav = wd / f"tts/{name}.mp3", wd / f"tts/{name}.wav"
    p = pros.get(s["id"], {})
    nxt = rows[k + 1][2]["start"] if k + 1 < len(rows) else total
    avail = max(nxt - c["start"] - 0.05, 0.3)
    target = max(c["speech_end"] - c["start"], 0.3)
    speed = fit_to_slot(raw, wav, avail, p.get("gain_db", 0.0), target)
    raw_dur = duration(wav) * speed                            # độ dài câu đọc (đã cắt lặng) ở tốc độ gốc của TTS
    a, b = speech_span(wav)
    return {"id": s["id"], "part": j, "start": c["start"], "wav": wav.name, "text": text,
            "speed": round(speed, 2), "raw_dur": round(raw_dur, 2),
            "raw_speech": round((b - a) * speed, 2),           # thời lượng có tiếng ở tốc độ gốc của TTS
            "target": round(target, 2),
            "avail": round(avail, 2), "speech": round(b - a, 2),
            "fill": round((b - a) / target, 2), "overflow": round(max(b - avail, 0), 2), "draft": draft}


def any_vc(wd: Path, rows: list) -> bool:
    return any(voice_for(wd, r[0]["spk"])[0] == "vc" for r in rows)


def tts_workers() -> int:
    """Số vế đọc song song: giọng gọi qua mạng (edge, ElevenLabs) chạy nhiều luồng; vc đọc bản gốc edge song song,
    phần đổi giọng trên GPU tự xếp hàng; Piper/VieNeu chạy trên máy nên giữ 1 luồng."""
    env = os.getenv("TTS_WORKERS")
    if env:
        return max(1, int(env))
    return {"edge": 3, "eleven": 3, "vc": 3, "piper": 3}.get(cfg.TTS_ENGINE, 1)   # Edge gọi dồn > 3 luồng hay bị chặn (1006)


def tts_parts(wd: Path, rows: list, ks: list[int], pros: dict, total: float, report: bool = True,
              draft: bool = False, span: tuple[float, float] = (0.0, 1.0), keep: list | None = None) -> dict[int, dict]:
    """Đọc nhiều vế cùng lúc (mỗi vế độc lập: chỉ cần mốc bắt đầu của vế sau).
    span: khoảng % của bước dành cho việc này (vd bước sync: 0.3→1.0 là phần đổi giọng).
    keep: manifest cũ — vế nào đọc lại lỗi thì GIỮ bản cũ (đánh dấu tts_error) thay vì làm dừng cả bước."""

    def got(k, f):
        try:
            return f()
        except Exception as e:  # noqa: BLE001
            if keep is None or k >= len(keep):
                raise
            print(f"  ! Không đọc lại được vế {k + 1} ({type(e).__name__}: {str(e)[:120]}) → giữ bản cũ", flush=True)
            return dict(keep[k], tts_error=f"{type(e).__name__}: {str(e)[:200]}")
    n = tts_workers()                              # nháp vc = 3 luồng: 6 luồng gọi dồn bị Microsoft chặn (lỗi 1006)
    lo, hi = span
    out = {}
    if n == 1 or len(ks) < 2:
        for k in ks:
            out[k] = got(k, lambda: tts_part(wd, rows, k, pros, total, draft))
            if report:
                progress(lo + (hi - lo) * len(out) / len(ks))
        return out
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(n) as ex:
        futs = {ex.submit(tts_part, wd, rows, k, pros, total, draft): k for k in ks}
        for f in as_completed(futs):
            out[futs[f]] = got(futs[f], f.result)
            if report:
                progress(lo + (hi - lo) * len(out) / len(ks))
    return out


def finalize_voices(wd: Path, span: tuple[float, float] = (0.0, 1.0)) -> int:
    """Chế độ vc: các vế đang là giọng nháp Edge (đã khớp thời gian xong) → đổi giọng Seed-VC, MỖI VẾ ĐÚNG 1 LẦN.
    Gộp SEEDVC_BATCH vế liền nhau vào 1 lần chạy (giọng mẫu chỉ phải xử lý 1 lần cho cả lô → nhanh hơn ~2 lần).
    Seed-VC giữ nguyên độ dài câu nên thời gian đã khớp vẫn giữ. Trả số vế đã đổi."""
    mp = wd / "tts/manifest.json"
    if not mp.exists():
        return 0
    manifest = read_json(mp)
    ks = [k for k, m in enumerate(manifest) if m.get("draft")]
    if not ks:
        return 0
    rows = list(iter_parts(read_json(wd / "segments.vi.json"), include_overlays=False))
    if len(rows) != len(manifest):
        raise RuntimeError("segments.vi.json và tts/manifest.json lệch số vế — chạy lại bước tts")
    total, pros = duration(wd / "input.mp4"), load_prosody(wd)
    t0 = time.time()
    for k in ks:                                 # bản nháp Edge phải còn (vd bị xoá tay) — thiếu thì đọc lại
        s, j, c, text = rows[k]
        if not (wd / f"tts/{s['id']:04}_{j}.mp3").exists():
            p = pros.get(s["id"], {})
            synth(wd, text, s["spk"], wd / f"tts/{s['id']:04}_{j}.mp3", p.get("rate_pct", 0), 0.0, draft=True)
    groups = vc_groups(wd, rows, ks) if SEEDVC_BATCH > 1 else [[k] for k in ks]
    print(f"  đổi giọng Seed-VC cho {len(ks)} vế trong {len(groups)} lần chạy "
          f"(gộp ≤{SEEDVC_BATCH} vế/lần, sau khi đã khớp thời gian)…", flush=True)
    lo, hi = span
    runs, n, queue = 0, 0, list(groups)

    def one(k):
        s, j, *_ = rows[k]
        raw = wd / f"tts/{s['id']:04}_{j}.mp3"
        src = raw.with_suffix(".edge.mp3")
        shutil.copy(raw, src)
        seed_vc(src, voice_ref(wd, resolve_spk(wd, s["spk"])), raw)
        src.unlink()

    while queue:
        g = queue.pop(0)
        if len(g) > 1:
            try:
                vc_batch(wd, rows, g)
                runs += 1
            except Exception as e:  # noqa: BLE001
                print(f"  ! Gộp vế lỗi ({type(e).__name__}: {str(e)[:160]}) → đổi giọng từng vế cho phần còn lại",
                      flush=True)
                queue = [[k] for k in g] + [[k] for grp in queue for k in grp]
                continue
        else:
            one(g[0])
            runs += 1
        for k in g:
            old = manifest[k]
            manifest[k] = measure_part(wd, rows, k, pros, total, draft=False)
            if old.get("tts_error"):              # giữ dấu "không đọc lại được" để hiện trong danh sách cần xem
                manifest[k]["tts_error"] = old["tts_error"]
        write_json(mp, manifest)                  # dừng giữa chừng → lần sau chỉ đổi các vế còn nháp
        n += len(g)
        progress(lo + (hi - lo) * n / len(ks))
    print(f"  ({len(ks)} vế đổi giọng trong {time.time() - t0:.0f}s, {runs} lần chạy Seed-VC)", flush=True)
    return len(ks)


def step_tts(wd: Path, force=False):
    print("[6] TTS tiếng Việt (từng vế, đặt đúng lúc người gốc nói)")
    if done(wd, "tts/manifest.json", force=force):
        return
    (wd / "tts").mkdir(exist_ok=True)
    rows = list(iter_parts(read_json(wd / "segments.vi.json"), include_overlays=False))
    total, pros = duration(wd / "input.mp4"), load_prosody(wd)
    t0 = time.time()
    draft = any_vc(wd, rows)
    if cfg.TTS_ENGINE in ("edge", "vc") or draft:
        print("  giọng đọc thường" + (" (bản đọc trước cho Seed-VC)" if draft else "") + ": "
              + ("VieNeu, chạy trên máy" if base_engine() == "vieneu"
                 else "Microsoft Edge" + (" — bật VieNeu (menu 5) để khỏi bị chặn" if TTS_BASE == "auto" else "")),
              flush=True)
    if draft:
        print("  đọc nháp bằng giọng thường để khớp thời gian; đổi giọng Seed-VC làm 1 lần ở cuối bước 6b")
    voices = {resolve_spk(wd, r[0]["spk"]): spk_voice(wd, resolve_spk(wd, r[0]["spk"])) for r in rows}
    if any(voices.values()):
        print("  giọng: " + ", ".join(f"người {k + 1} → {v or cfg.TTS_ENGINE}" for k, v in sorted(voices.items())))
    done_ = tts_parts(wd, rows, list(range(len(rows))), pros, total, draft=draft)
    manifest = [done_[k] for k in range(len(rows))]
    write_json(wd / "tts/manifest.json", manifest)
    print(f"  ({len(rows)} vế trong {time.time() - t0:.0f}s, {tts_workers()} luồng)")
    print(f"  → {len(manifest)} vế, giọng Việt lấp trung bình "
          f"{np.mean([m['fill'] for m in manifest]) * 100:.0f}% thời gian người gốc nói")
