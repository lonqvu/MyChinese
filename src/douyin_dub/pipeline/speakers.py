"""Người nói: giọng riêng từng người (speakers.json), đoạn giọng mẫu của người gốc."""
from pathlib import Path

from douyin_dub.pipeline.util import read_json


def load_speakers(wd: Path) -> dict:
    """speakers.json (sửa tay được):
       merge: gộp người bị tách nhầm, vd {"3": 1} → người 3 thực ra là người 1
       voice: chỉ định file giọng mẫu riêng cho 1 người, vd {"0": "giong_thuyet_minh.wav"}
       names: tên hiển thị cho dễ nhớ
       tts:   giọng đọc riêng từng người (mã voices_lib), vd {"0": "preset:be-gai", "1": "vc"}"""
    p = wd / "speakers.json"
    return read_json(p) if p.exists() else {"merge": {}, "voice": {}, "names": {}}


def resolve_spk(wd: Path, spk: int) -> int:
    merge = {int(k): int(v) for k, v in load_speakers(wd).get("merge", {}).items()}
    seen = set()
    while spk in merge and spk not in seen:
        seen.add(spk)
        spk = merge[spk]
    return spk


def voice_ref(wd: Path, spk: int) -> Path:
    custom = load_speakers(wd).get("voice", {}).get(str(spk))
    return Path(custom) if custom else wd / f"voices/spk{spk}.wav"
