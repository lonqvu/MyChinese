"""[7] Trộn âm: nhạc nền + giọng Việt (+ giọng gốc nhỏ kiểu thuyết minh), chuẩn hoá âm lượng."""
import json
import re
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from douyin_dub.pipeline.config import DUCK_RATIO, MIX_LUFS, SR, VOICE_GAIN
from douyin_dub.pipeline.tts import finalize_voices, soft_limit
from douyin_dub.pipeline.util import done, duration, read_json, sh


def build_voice_track(wd: Path, total: float) -> Path:
    track = np.zeros(int(total * SR) + SR, dtype=np.float32)
    for m in read_json(wd / "tts/manifest.json"):
        audio, _ = sf.read(wd / "tts" / m["wav"], dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        a = int(m["start"] * SR)
        b = min(a + len(audio), len(track))
        track[a:b] += audio[: b - a]
    track = soft_limit(track)                   # 2 vế chồng nhau → nén đỉnh mềm, không cắt cứng gây rè
    out = wd / "audio/voice_vi.wav"
    sf.write(out, track, SR, subtype="FLOAT")
    return out


def _loudnorm_measure(inputs: list, graph: str) -> dict | None:
    """Lượt 1 của loudnorm: đo độ to thật của bản trộn để lượt 2 chỉnh tuyến tính (không bơm/nén âm lượng)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", *inputs, "-filter_complex",
           graph + f",loudnorm=I={MIX_LUFS}:TP=-1.5:LRA=11:print_format=json[out]", "-map", "[out]", "-f", "null", "-"]
    r = subprocess.run(list(map(str, cmd)), capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr or "")
    if r.returncode != 0 or not m:
        return None
    try:
        d = json.loads(m.group(0))
        return d if all(k in d for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")) \
            and "inf" not in d["input_i"] else None
    except ValueError:
        return None


def step_mix(wd: Path, orig_voice_vol: float, force=False):
    print("[7] Trộn audio")
    if finalize_voices(wd):                      # còn vế giọng nháp (vd tắt bước sync) → đổi giọng trước khi trộn
        force = True
    if done(wd, "audio/final.wav", force=force):
        return
    voice = build_voice_track(wd, duration(wd / "input.mp4"))
    inputs = ["-i", wd / "audio/no_vocals.wav", "-i", voice]
    if DUCK_RATIO > 1:   # giọng Việt điều khiển bộ nén nhạc nền: có lời → nhạc nhỏ xuống, hết lời → to lại
        mix = (f"[1:a]volume={VOICE_GAIN},asplit=2[vi][sc];"
               f"[0:a][sc]sidechaincompress=threshold=0.04:ratio={DUCK_RATIO}:attack=20:release=350[bg];")
    else:
        mix = f"[0:a]volume=1.0[bg];[1:a]volume={VOICE_GAIN}[vi];"
    labels = "[bg][vi]"
    if orig_voice_vol > 0 and (wd / "audio/vocals.wav").exists():   # kiểu thuyết minh: vẫn nghe tiếng gốc rất nhỏ
        inputs += ["-i", wd / "audio/vocals.wav"]
        mix += f"[2:a]volume={orig_voice_vol}[og];"
        labels += "[og]"
    n = labels.count("[")
    mix += f"{labels}amix=inputs={n}:duration=first:normalize=0"
    m = _loudnorm_measure(inputs, mix)
    if m:
        ln = (f"loudnorm=I={MIX_LUFS}:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
              f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    else:
        print("  ! không đo được độ to bản trộn → chuẩn hoá 1 lượt", flush=True)
        ln = f"loudnorm=I={MIX_LUFS}:TP=-1.5:LRA=11"
    sh(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", f"{mix},{ln}[out]",
        "-map", "[out]", "-ar", SR, wd / "audio/final.wav"])
