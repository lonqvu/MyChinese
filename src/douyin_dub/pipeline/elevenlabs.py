"""ElevenLabs: clone giọng từng người nói (cần ELEVENLABS_API_KEY)."""
import os
import time
from pathlib import Path

from douyin_dub.pipeline.config import ELEVEN_MODEL
from douyin_dub.pipeline.speakers import load_speakers, voice_ref
from douyin_dub.pipeline.util import read_json, write_json


def _eleven_voice_id(wd: Path, spk: int) -> str:
    """Tạo (1 lần) bản clone giọng trên ElevenLabs từ voices/spk{N}.wav, lưu voice_id để dùng lại."""
    import requests
    p = wd / "voices/eleven_ids.json"
    ids = read_json(p) if p.exists() else {}
    if str(spk) in ids:
        return ids[str(spk)]
    ref = voice_ref(wd, spk)
    if not ref.exists():
        raise FileNotFoundError(f"Chưa có giọng mẫu cho người {spk}: {ref} — chạy bước voices trước")
    name = load_speakers(wd).get("names", {}).get(str(spk), f"spk{spk}")
    with open(ref, "rb") as f:
        r = requests.post("https://api.elevenlabs.io/v1/voices/add",
                          headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                          data={"name": f"{wd.resolve().name}-{name}", "remove_background_noise": "true"},
                          files=[("files", (ref.name, f, "audio/wav"))], timeout=120)
    r.raise_for_status()
    ids[str(spk)] = r.json()["voice_id"]
    write_json(p, ids)
    print(f"  ElevenLabs: đã clone giọng người {spk} → {ids[str(spk)]}")
    return ids[str(spk)]


def eleven_tts(wd: Path, text: str, spk: int, out: Path, rate_pct: int = 0):
    import requests
    vid = _eleven_voice_id(wd, spk)
    body = {"text": text, "model_id": ELEVEN_MODEL, "language_code": "vi"}
    if rate_pct:
        body["voice_settings"] = {"speed": round(min(max(1 + rate_pct / 100, 0.7), 1.2), 2)}
    for attempt in range(3):
        r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}",
                          headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "accept": "audio/mpeg"},
                          json=body, timeout=120)
        if r.status_code == 429:                      # quá giới hạn → chờ rồi thử lại
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        break
    Path(out).write_bytes(r.content)
