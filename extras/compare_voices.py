"""
compare_voices.py — So sánh các cách đọc tiếng Việt trên CÙNG một job của pipeline

Các phương án (cái nào lỗi / thiếu thư viện thì tự bỏ qua):
  A_phang      edge-tts, giọng phẳng
  B_prosody    edge-tts + chỉnh tốc độ / cao độ / âm lượng theo câu gốc (prosody.json)
  C_vtts       V-TTS: clone giọng + ngữ điệu, mỗi câu dùng chính đoạn gốc của câu đó làm giọng mẫu
  D_vieneu     VieNeu-TTS: clone giọng, giọng mẫu từng câu như C
  E_eleven     ElevenLabs Dubbing (cần ELEVENLABS_API_KEY) — dub nguyên đoạn video đầu

Yêu cầu: đã chạy pipeline tới bước translate (có segments.vi.json, audio/vocals.wav).

Colab:
  !pip -q install edge-tts praat-parselmouth soundfile
  !pip -q install git+https://github.com/tronghieuit/v-tts.git      # cho C
  !pip -q install vieneu                                             # cho D
  !python -m douyin_dub.pipeline video.mp4 --out job1 --only prosody          # nếu chưa có prosody.json
  !python compare_voices.py job1 --n 8
  # → job1/compare/nghe_thu.wav  (mỗi câu: gốc → A → B → C → D, cách nhau tiếng bíp)
  #   job1/compare/index.html    (bảng nghe từng ô)
"""
import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(_P(__file__).resolve().parent.parent / "src"))   # code app nằm ở src/douyin_dub
import argparse
import asyncio
import json
import os
import subprocess
import time
import traceback
from pathlib import Path

import numpy as np
import soundfile as sf

from douyin_dub.pipeline.config import VOICES
from douyin_dub.pipeline.prosody import load_prosody
from douyin_dub.pipeline.tts import _tts_one
from douyin_dub.pipeline.util import read_json

SR = 24000


def load_audio(path, sr=SR):
    tmp = str(path) + f".{sr}.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(sr), tmp], check=True)
    x, _ = sf.read(tmp, dtype="float32")
    os.remove(tmp)
    return x


def cut_ref(vocals: np.ndarray, sr: int, s: dict, min_len=3.5, max_len=9.0) -> np.ndarray:
    """Giọng mẫu = chính đoạn gốc của câu; nếu ngắn hơn 3.5s thì nới rộng 2 bên (model clone cần ≥3s)."""
    a, b = s["start"] - 0.1, s["end"] + 0.1
    while b - a < min_len:
        a, b = a - 0.25, b + 0.25
    a, b = max(a, 0), min(b, len(vocals) / sr, a + max_len)
    return vocals[int(a * sr):int(b * sr)]


# ------------------------------------------------------------------ các phương án
def make_edge(prosody_on: bool, pros: dict):
    def run(s, ref_path, out):
        p = pros.get(s["id"], {}) if prosody_on else {}
        mp3 = str(out) + ".mp3"
        asyncio.run(_tts_one(s["vi"], VOICES[s["spk"] % len(VOICES)], Path(mp3),
                               p.get("rate_pct", 0), p.get("pitch_st", 0.0)))
        x = load_audio(mp3)
        os.remove(mp3)
        if p.get("gain_db"):
            x = x * (10 ** (p["gain_db"] / 20))
        sf.write(out, np.clip(x, -1, 1), SR)
    return run


def make_vtts():
    from v_tts import ZeroShotTTS
    tts = ZeroShotTTS()
    def run(s, ref_path, out):
        tts.clone_voice(text=s["vi"], reference_audio=str(ref_path), output_path=str(out))
    return run


def make_vieneu():
    from vieneu import Vieneu
    v = Vieneu()
    def run(s, ref_path, out):
        audio = v.infer(s["vi"], ref_audio=str(ref_path))
        v.save(audio, str(out))
    return run


def eleven_dub(wd: Path, seconds: float, out_dir: Path) -> Path | None:
    """Dub đoạn đầu video bằng ElevenLabs (REST API). Chưa test được — lỗi thì gửi log, hoặc dùng web."""
    key = os.getenv("ELEVENLABS_API_KEY")
    if not key:
        print("  E_eleven: bỏ qua (chưa đặt ELEVENLABS_API_KEY)")
        return None
    import requests
    clip = out_dir / "eleven_input.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wd / "input.mp4"), "-t", str(seconds),
                    "-c", "copy", str(clip)], check=True)
    h = {"xi-api-key": key}
    with open(clip, "rb") as f:
        r = requests.post("https://api.elevenlabs.io/v1/dubbing", headers=h,
                          files={"file": ("clip.mp4", f, "video/mp4")},
                          data={"source_lang": "zh", "target_lang": "vi", "num_speakers": "0"})
    r.raise_for_status()
    dub_id = r.json()["dubbing_id"]
    print(f"  E_eleven: đã gửi, id={dub_id}, đang chờ...")
    for _ in range(120):
        st = requests.get(f"https://api.elevenlabs.io/v1/dubbing/{dub_id}", headers=h).json()
        if st.get("status") == "dubbed":
            break
        if st.get("status") == "failed":
            raise RuntimeError(st)
        time.sleep(10)
    a = requests.get(f"https://api.elevenlabs.io/v1/dubbing/{dub_id}/audio/vi", headers=h)
    a.raise_for_status()
    out = out_dir / "E_eleven_full.mp4"
    out.write_bytes(a.content)
    return out


# ------------------------------------------------------------------ main
def pick_segments(segs, pros, n):
    """Ưu tiên câu có cảm xúc rõ / ngữ điệu khác thường, rồi tới câu dài — để nghe ra khác biệt."""
    def score(s):
        p = pros.get(s["id"], {})
        emo = 2 if p.get("emotion") not in ("", "NEUTRAL", None) else 0
        return emo + abs(p.get("pitch_st", 0)) / 3 + abs(p.get("gain_db", 0)) / 6 + (s["end"] - s["start"]) / 10
    chosen = sorted(segs, key=score, reverse=True)[:n]
    return sorted(chosen, key=lambda s: s["start"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wd")
    ap.add_argument("--n", type=int, default=8, help="số câu đem so sánh")
    ap.add_argument("--only", nargs="*", help="chỉ chạy các phương án này, vd: A_phang C_vtts")
    ap.add_argument("--eleven-seconds", type=float, default=60)
    a = ap.parse_args()

    wd = Path(a.wd)
    out_dir = wd / "compare"
    out_dir.mkdir(exist_ok=True)
    segs = [s for s in read_json(wd / "segments.vi.json") if s.get("vi")]
    pros = load_prosody(wd)
    vocals = load_audio(wd / "audio/vocals.wav")
    chosen = pick_segments(segs, pros, a.n)

    builders = {
        "A_phang": lambda: make_edge(False, pros),
        "B_prosody": lambda: make_edge(True, pros),
        "C_vtts": make_vtts,
        "D_vieneu": make_vieneu,
    }
    methods = {}
    for name, build in builders.items():
        if a.only and name not in a.only:
            continue
        try:
            methods[name] = build()
            print(f"✓ {name} sẵn sàng")
        except Exception as e:
            print(f"✗ {name} bỏ qua: {type(e).__name__}: {e}")

    results = []         # [(seg, {method: path})]
    for s in chosen:
        ref = out_dir / f"ref_{s['id']:04}.wav"
        orig = out_dir / f"orig_{s['id']:04}.wav"
        sf.write(ref, cut_ref(vocals, SR, s), SR)
        sf.write(orig, vocals[int(s["start"] * SR):int(s["end"] * SR)], SR)
        row = {"0_goc": orig}
        for name, run in methods.items():
            out = out_dir / f"{name}_{s['id']:04}.wav"
            t = time.time()
            try:
                run(s, ref, out)
                row[name] = out
                print(f"  câu {s['id']:3} {name:10} {time.time() - t:5.1f}s")
            except Exception:
                print(f"  câu {s['id']:3} {name:10} LỖI\n{traceback.format_exc(limit=2)}")
        results.append((s, row))

    # file nghe nối tiếp: gốc → A → B → C → D, giữa các bản có tiếng bíp ngắn
    beep = 0.15 * np.sin(2 * np.pi * 880 * np.arange(int(0.12 * SR)) / SR).astype(np.float32)
    gap = np.zeros(int(0.35 * SR), np.float32)
    parts, order = [], ["0_goc"] + list(methods)
    for s, row in results:
        for name in order:
            if name in row:
                parts += [load_audio(row[name]), gap, beep, gap]
        parts.append(np.zeros(int(1.0 * SR), np.float32))
    if parts:
        sf.write(out_dir / "nghe_thu.wav", np.concatenate(parts), SR)

    # bảng HTML để nghe từng ô
    pros_txt = lambda i: " ".join(f"{k}={v}" for k, v in pros.get(i, {}).items() if k in ("emotion", "rate_pct", "gain_db", "pitch_st"))
    th = "".join(f"<th>{n}</th>" for n in order)
    rows = ""
    for s, row in results:
        cells = "".join(f'<td><audio controls src="{row[n].name}"></audio></td>' if n in row else "<td>—</td>" for n in order)
        rows += f"<tr><td><b>{s['zh']}</b><br>{s['vi']}<br><small>{pros_txt(s['id'])}</small></td>{cells}</tr>"
    (out_dir / "index.html").write_text(
        f"<meta charset=utf-8><style>body{{font-family:sans-serif}}td{{border-top:1px solid #ccc;padding:6px;vertical-align:top}}"
        f"audio{{width:180px}}</style><h2>So sánh giọng đọc</h2><table><tr><th>Câu</th>{th}</tr>{rows}</table>",
        encoding="utf-8")

    if not a.only or "E_eleven" in a.only:
        try:
            p = eleven_dub(wd, a.eleven_seconds, out_dir)
            if p:
                print(f"  E_eleven: xong → {p} (so với {a.eleven_seconds:.0f}s đầu của video gốc)")
        except Exception as e:
            print(f"✗ E_eleven lỗi: {e}  — có thể thử trên web: elevenlabs.io/app/dubbing")

    print(f"\n✅ Nghe: {out_dir / 'nghe_thu.wav'}  (thứ tự mỗi câu: {' → '.join(order)})")
    print(f"   Bảng: {out_dir / 'index.html'}")


if __name__ == "__main__":
    main()
