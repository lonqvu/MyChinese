"""Thư viện giọng đọc tiếng Việt: danh mục tất cả giọng miễn phí + đọc thử + đọc thật.

Dùng chung cho web (nghe thử, chọn giọng) và douyin_dub.py (lồng tiếng).
Mã giọng (voice id):
  edge:<ShortName>            giọng Microsoft Edge (vd edge:vi-VN-HoaiMyNeural)
  preset:<tên>                giọng Edge đã chỉnh cao độ / tốc độ (bé gái, ông cụ…)
  google                      "chị Google" (Google Dịch)
  piper:<model>               giọng offline Piper (chạy trên máy)
  vc                          giống giọng nhân vật gốc (Seed-VC) — xử lý trong douyin_dub.py
  clone / eleven              VieNeu / ElevenLabs — xử lý trong douyin_dub.py
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import portable

ROOT = portable.ROOT
MODELS = ROOT / "models"
CACHE = ROOT / "cache"
PREVIEW_DIR = CACHE / "voice_preview"
EDGE_LIST = CACHE / "edge_voices.json"

SAMPLE_TEXT = "Xin chào! Mình là bé mèo giao hàng. Hôm nay trời đẹp quá, đi giao đồ ăn thôi nào!"

# giọng Edge tiếng Việt (chỉ có 2) — cao độ trung bình để quy đổi nửa cung → Hz cho tham số pitch của Edge
EDGE_VI = {"vi-VN-HoaiMyNeural": ("HoaiMy", "Nữ, miền Bắc, rõ ràng", 210.0),
           "vi-VN-NamMinhNeural": ("NamMinh", "Nam, miền Bắc, trầm ấm", 120.0)}

# biến thể: giọng Edge chỉnh cao độ (nửa cung) + tốc độ (%) — nghe thử rồi chọn
PRESETS = {
    "be-gai":   ("Bé gái", "Giọng em bé, cao, nhí nhảnh — hợp video thú cưng, hoạt hình", "vi-VN-HoaiMyNeural", 5, 8),
    "be-trai":  ("Bé trai", "Cậu bé lém lỉnh", "vi-VN-NamMinhNeural", 7, 6),
    "nu-tre":   ("Cô gái trẻ", "Trong trẻo, tươi tắn", "vi-VN-HoaiMyNeural", 2, 4),
    "nu-tram":  ("Chị kể chuyện", "Nữ trầm, chậm rãi — đọc truyện, tâm sự", "vi-VN-HoaiMyNeural", -2, -6),
    "nam-tre":  ("Chàng trai trẻ", "Nam cao hơn, vui vẻ", "vi-VN-NamMinhNeural", 3, 4),
    "nam-tram": ("Anh review phim", "Nam trầm, chắc — review phim, kể chuyện bí ẩn", "vi-VN-NamMinhNeural", -3, -4),
    "ong-cu":   ("Ông cụ", "Già, chậm", "vi-VN-NamMinhNeural", -5, -14),
    "ba-cu":    ("Bà cụ", "Già, chậm, hiền", "vi-VN-HoaiMyNeural", -4, -14),
    "hai-huoc": ("Chuột chũi (hài)", "Rất cao và nhanh — kiểu giọng hài", "vi-VN-HoaiMyNeural", 10, 14),
}

# giọng offline Piper tiếng Việt (rhasspy/piper-voices) — tải lần đầu khi dùng
PIPER = {"vi_VN-vais1000-medium": ("Piper VAIS", "Nữ, offline — không cần mạng"),
         "vi_VN-25hours_single-low": ("Piper 25hours", "Nữ, offline, chất lượng thấp hơn"),
         "vi_VN-vivos-x_low": ("Piper VIVOS", "Offline, chất lượng thấp, rất nhẹ")}

# giọng có sẵn của VieNeu-TTS v3 Turbo (chạy trên máy, 48 kHz, không cần mạng): tên → (miền, giới tính, nổi bật)
VIENEU = {
    "Hải Đăng": ("Bắc", "Nam", True), "Ngọc Huyền": ("Bắc", "Nữ", True), "Thiện Minh": ("Bắc", "Nam", True),
    "Mai Anh": ("Bắc", "Nữ", True), "Trúc Ly": ("Bắc", "Nữ", True), "Adam bựa": ("Bắc", "Nam", True),
    "Thiền Tâm Đức": ("Bắc", "Nam", True), "Thùy Dung": ("Nam", "Nữ", True), "Quang Sơn": ("Trung", "Nam", True),
    "Ngọc Trân": ("Trung", "Nữ", True), "Minh Đức": ("Bắc", "Nam", False), "Phạm Tuyên": ("Bắc", "Nam", False),
    "Xuân Vĩnh": ("Bắc", "Nam", False), "Thanh Bình": ("Bắc", "Nam", False), "Ngọc Linh": ("Bắc", "Nữ", False),
    "Đoan Trang": ("Bắc", "Nữ", False), "Quỳnh Anh": ("Bắc", "Nữ", False), "Quốc Tuấn": ("Bắc", "Nam", False),
    "Adam": ("Nam", "Nam", False), "Thái Sơn": ("Nam", "Nam", False), "Thục Đoan": ("Nam", "Nữ", False),
    "Minh Triết": ("Nam", "Nam", False), "Mỹ Duyên": ("Nam", "Nữ", False), "Đức Trí": ("Nam", "Nam", False),
    "Kim Thanh": ("Nam", "Nữ", False),
}

EDGE_RETRY_WAITS = [float(x) for x in os.getenv("EDGE_RETRY_WAITS", "5,15,30,60").split(",")]
_LOCK = threading.Lock()
_PIPER: dict = {}


# ---------------------------------------------------------------- danh mục
_EDGE_FETCH = {"running": False, "failed_at": 0.0}


def _fetch_edge_list():
    try:
        import edge_tts
        data = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), 20))
        EDGE_LIST.parent.mkdir(parents=True, exist_ok=True)
        EDGE_LIST.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        _EDGE_FETCH["failed_at"] = time.time()
    finally:
        _EDGE_FETCH["running"] = False


def edge_multilingual() -> list[dict]:
    """Giọng 'Multilingual' của Microsoft đọc được tiếng Việt (giọng nước ngoài, có thể hơi lơ lớ).
    Danh sách thật lấy từ Microsoft CHẠY NỀN (không bắt web chờ), nhớ 7 ngày; mất mạng thì 10 phút sau mới thử lại."""
    fresh = EDGE_LIST.exists() and time.time() - EDGE_LIST.stat().st_mtime < 7 * 86400
    if not fresh and not _EDGE_FETCH["running"] and time.time() - _EDGE_FETCH["failed_at"] > 600:
        _EDGE_FETCH["running"] = True
        threading.Thread(target=_fetch_edge_list, daemon=True).start()
    try:
        data = json.loads(EDGE_LIST.read_text(encoding="utf-8")) if EDGE_LIST.exists() else []
    except Exception:  # noqa: BLE001
        data = []
    out = []
    for v in data:
        name = v.get("ShortName", "")
        if "Multilingual" in name and name not in EDGE_VI:
            g = "Nữ" if v.get("Gender") == "Female" else "Nam"
            who = re.sub(r"Multilingual.*", "", name.split("-")[-1])
            out.append({"id": f"edge:{name}", "name": f"{who} (đa ngôn ngữ)",
                        "desc": f"{g}, giọng {v.get('Locale', '')} đọc tiếng Việt — có thể hơi lơ lớ"})
    return sorted(out, key=lambda x: x["name"])


def catalog(addons: dict | None = None) -> list[dict]:
    """Toàn bộ giọng, chia nhóm. addons: {"seedvc": bool, "vieneu": bool, "eleven": bool} (do server truyền vào)."""
    addons = addons or {}
    vn_ok = bool(addons.get("vieneu")) or vieneu_available()
    groups = [
        {"group": "VieNeu (chạy trên máy, không cần mạng, không bị chặn)", "voices": [
            {"id": f"vieneu:{k}", "name": k + (" ⭐" if star else ""),
             "desc": f"{g + ', ' if g else ''}giọng {m}",
             "ok": vn_ok, "need": "Cần bật VieNeu: menu 5 trong DouyinDub.bat"}
            for k, (m, g, star) in sorted(VIENEU.items(), key=lambda kv: not kv[1][2])]},
        {"group": "Microsoft (miễn phí, cần mạng)", "voices": [
            {"id": f"edge:{k}", "name": n, "desc": d} for k, (n, d, _) in EDGE_VI.items()]},
        {"group": "Biến thể giọng Microsoft (chỉnh cao độ, tốc độ)", "voices": [
            {"id": f"preset:{k}", "name": n, "desc": d} for k, (n, d, *_) in PRESETS.items()]},
        {"group": "Google (miễn phí, cần mạng)", "voices": [
            {"id": "google", "name": "Chị Google", "desc": "Giọng Google Dịch quen thuộc"}]},
        {"group": "Offline (chạy trên máy, không cần mạng)", "voices": [
            {"id": f"piper:{k}", "name": n, "desc": d + ("" if piper_model(k).exists() else " · tải ~60MB lần đầu")}
            for k, (n, d) in PIPER.items()]},
    ]
    clone = [{"id": "vc", "name": "Giống giọng nhân vật gốc", "desc": "Seed-VC, chạy trên GPU — nghe thử là giọng gốc của nhân vật",
              "ok": bool(addons.get("seedvc")), "need": "Cần cài Seed-VC trong Thành phần"},
             {"id": "clone", "name": "Nhân bản giọng (VieNeu)", "desc": "Clone giọng từng người, chạy trên máy",
              "ok": bool(addons.get("vieneu")), "need": "Cần cài VieNeu trong Thành phần"},
             {"id": "eleven", "name": "ElevenLabs (trả phí)", "desc": "Tự nhiên nhất, tính tiền theo ký tự",
              "ok": bool(addons.get("eleven")), "need": "Cần API key trong Cài đặt"}]
    groups.insert(0, {"group": "Giống người gốc", "voices": clone})
    multi = edge_multilingual()
    if multi:
        groups.append({"group": "Microsoft đa ngôn ngữ (giọng nước ngoài đọc tiếng Việt)", "voices": multi})
    for g in groups:
        for v in g["voices"]:
            v.setdefault("ok", True)
    return groups


def known(voice: str) -> bool:
    """Mã giọng hợp lệ để đọc trực tiếp (không cần gọi mạng)."""
    kind, _, name = voice.partition(":")
    return (voice == "google" or (kind == "preset" and name in PRESETS) or (kind == "piper" and name in PIPER)
            or (kind == "vieneu" and name in VIENEU)
            or (kind == "edge" and re.fullmatch(r"[a-z]{2,3}-[A-Z]{2,4}-\w+Neural", name) is not None))


# ---------------------------------------------------------------- đọc
def _ff(args: list):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True)


def _shape(src: Path, out: Path, rate_pct: float, pitch_st: float):
    """Chỉnh tốc độ (giữ cao độ) + cao độ (giữ tốc độ) cho giọng không tự chỉnh được (Google, Piper)."""
    f = []
    if abs(pitch_st) > 0.05:
        f.append(f"rubberband=pitch={2 ** (pitch_st / 12):.4f}")
    if abs(rate_pct) > 0.5:
        f.append(f"atempo={max(0.5, min(2.0, 1 + rate_pct / 100)):.3f}")
    _ff(["-i", src, "-af", ",".join(f) or "anull", "-f", "wav", out])


class _EdgeGate:
    """Cổng chung cho MỌI lượt gọi Edge TTS trong tiến trình (các luồng đọc song song, nghe thử giọng).
    Microsoft cắt kết nối (ConnectionClosedBeforeAudio, mã 1006) khi bị gọi dồn liên tục. Nếu mỗi luồng tự
    chờ rồi thử lại riêng thì các luồng khác vẫn gọi tiếp → càng bị chặn. Ở đây:
      • các lượt gọi cách nhau ≥ EDGE_MIN_GAP giây;
      • bị từ chối → CẢ tiến trình tạm dừng, và giảm số lượt gọi cùng lúc (tối thiểu 1);
      • gọi ổn liền EDGE_RECOVER lượt → tăng dần lại, tối đa EDGE_MAX_PARALLEL."""

    def __init__(self):
        self.lock = threading.Lock()
        self.max = max(1, int(os.getenv("EDGE_MAX_PARALLEL") or "3"))
        self.limit = self.max
        self.active = 0
        self.gap = float(os.getenv("EDGE_MIN_GAP") or "0.3")
        self.recover = max(1, int(os.getenv("EDGE_RECOVER") or "20"))
        self.next_start = 0.0
        self.pause_until = 0.0
        self.ok_streak = 0

    async def acquire(self):
        while True:
            with self.lock:
                now = time.monotonic()
                if self.active < self.limit and now >= max(self.next_start, self.pause_until):
                    self.active += 1
                    self.next_start = now + self.gap
                    return
                wait = max(self.next_start, self.pause_until) - now
            await asyncio.sleep(min(max(wait, 0.05), 1.0))

    def release(self, ok: bool, pause: float = 0.0) -> str:
        with self.lock:
            self.active -= 1
            if ok:
                self.ok_streak += 1
                if self.limit < self.max and self.ok_streak >= self.recover:
                    self.limit += 1
                    self.ok_streak = 0
                    return f"Edge TTS ổn định lại → đọc {self.limit} câu cùng lúc"
                return ""
            self.ok_streak = 0
            self.pause_until = max(self.pause_until, time.monotonic() + pause)
            if self.limit > 1:
                self.limit -= 1
                return f"giảm xuống {self.limit} câu cùng lúc"
            return ""


EDGE_GATE = _EdgeGate()


def _edge_reason(e: Exception) -> str:
    code = getattr(e, "close_code", None)
    name = type(e).__name__
    if name == "ConnectionClosedBeforeAudio":
        return f"Microsoft cắt kết nối trước khi gửi âm thanh{f', mã {code}' if code else ''} — đang bị giới hạn tần suất"
    if name == "IncompleteAudio":
        return "Microsoft cắt kết nối giữa chừng, âm thanh bị thiếu"
    return f"{name}: {str(e)[:120]}"


async def edge_one(text: str, voice: str, out: Path, rate_pct: float = 0, pitch_hz: float = 0):
    """Đọc 1 câu bằng Edge TTS qua cổng chung, tự thử lại khi bị Microsoft giới hạn tần suất.
    Chỉ ghi `out` khi đọc trọn vẹn (âm thanh thiếu không bao giờ lọt vào video)."""
    import edge_tts
    kw = {"rate": f"{int(round(rate_pct)):+d}%", "pitch": f"{int(round(pitch_hz)):+d}Hz"}
    tmp = Path(str(out) + ".part")
    for attempt in range(len(EDGE_RETRY_WAITS) + 1):
        await EDGE_GATE.acquire()
        try:
            try:   # thư viện tự thử lại nhanh 1 lần; chờ lâu hơn do cổng chung lo (đồng bộ mọi luồng)
                c = edge_tts.Communicate(text, voice, max_retries=1, retry_delay=2.0, **kw)
            except TypeError:                                   # edge-tts cũ chưa có max_retries
                c = edge_tts.Communicate(text, voice, **kw)
            await c.save(str(tmp))
        except Exception as e:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            last = attempt == len(EDGE_RETRY_WAITS)
            w = 0.0 if last else EDGE_RETRY_WAITS[attempt] * random.uniform(0.8, 1.2)
            note = EDGE_GATE.release(False, w)
            if last:
                raise
            print(f"  ! Edge TTS: {_edge_reason(e)} → tạm dừng mọi câu {w:.0f}s rồi thử lại "
                  f"(lần {attempt + 1}/{len(EDGE_RETRY_WAITS)}){'; ' + note if note else ''}", flush=True)
            continue
        os.replace(tmp, out)
        note = EDGE_GATE.release(True)
        if note:
            print(f"  {note}", flush=True)
        return


# ---------------------------------------------------------------- VieNeu-TTS (chạy trên máy)
_VN = {"engine": None, "error": None}
_VN_LOAD = threading.Lock()
_VN_RUN = threading.Lock()          # 1 câu / lần trên model (GPU/ONNX không an toàn khi nhiều luồng gọi cùng lúc)


def vieneu_available() -> bool:
    import importlib.util
    return importlib.util.find_spec("vieneu") is not None


def vieneu_engine():
    """Nạp VieNeu v3 Turbo 1 lần. VIENEU_BACKEND=auto: GPU (PyTorch) nếu có, lỗi thì tự lùi về CPU (ONNX).
    Lỗi nạp được nhớ lại → các câu sau không thử nạp lại mỗi lần."""
    if _VN["engine"] is not None:
        return _VN["engine"]
    if _VN["error"]:
        raise RuntimeError(_VN["error"])
    with _VN_LOAD:
        if _VN["engine"] is not None:
            return _VN["engine"]
        from vieneu import Vieneu
        backend = (os.getenv("VIENEU_BACKEND") or "auto").lower()
        tries = [backend] if backend != "auto" else ["auto", "onnx"]
        last = None
        for b in tries:
            try:
                t0 = time.time()
                eng = Vieneu(backend=b)
                eng.infer("Xin chào.", voice="Hải Đăng")            # chạy thử: GPU lỗi thường chỉ lộ ở câu đầu
                print(f"  VieNeu sẵn sàng ({getattr(eng, 'backend', b)}, {time.time() - t0:.0f}s)", flush=True)
                _VN["engine"] = eng
                return eng
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {str(e)[:200]}"
                if b != tries[-1]:
                    print(f"  ! VieNeu trên GPU lỗi ({last}) → chạy trên CPU", flush=True)
        _VN["error"] = f"Không nạp được VieNeu ({last})"
        raise RuntimeError(_VN["error"])


def vieneu_tts(text: str, voice: str, out: Path):
    """Đọc 1 câu bằng giọng có sẵn của VieNeu → file WAV 48 kHz."""
    import soundfile as sf
    eng = vieneu_engine()
    with _VN_RUN:
        audio = eng.infer(text, voice=voice)
    sf.write(str(out), audio, getattr(eng, "sample_rate", 48000), format="WAV")


def _google(text: str, out: Path):
    """Giọng 'chị Google' — gọi như trang Google Dịch (cách của thư viện gTTS), tối đa 100 ký tự / lượt."""
    import requests
    parts, cur = [], ""
    for w in re.split(r"(?<=[,.!?;:…])\s+|\s+", text.strip()):
        if cur and len(cur) + 1 + len(w) > 100:
            parts.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        parts.append(cur)
    url = "https://translate.google.com/_/TranslateWebserverUi/data/batchexecute"
    head = {"Referer": "http://translate.google.com/", "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"}
    chunks = []
    for p in parts:
        rpc = [[["jQ1olc", json.dumps([p, "vi", None, "null"], separators=(",", ":")), None, "generic"]]]
        body = "f.req=" + urllib.parse.quote(json.dumps(rpc, separators=(",", ":"))) + "&"
        for attempt in range(4):
            try:
                r = requests.post(url, data=body.encode(), headers=head, timeout=20)
                r.raise_for_status()
                m = re.search(r'jQ1olc","\[\\"(.*?)\\"]', r.text)
                if not m:
                    raise RuntimeError("Google không trả âm thanh")
                chunks.append(base64.b64decode(m.group(1)))
                break
            except Exception:  # noqa: BLE001
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
    # mỗi đoạn là 1 file mp3 riêng → giải mã từng đoạn rồi nối (nối thẳng byte mp3 làm hỏng khung đầu)
    files = []
    try:
        for n, c in enumerate(chunks):
            f = out.with_name(f"{out.name}.{n}.mp3")
            f.write_bytes(c)
            files.append(f)
        lst = out.with_name(out.name + ".txt")
        lst.write_text("".join(f"file '{f.name}'\n" for f in files), encoding="utf-8")
        files.append(lst)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst.name,
                        "-ar", "24000", "-ac", "1", "-f", "wav", out.name], check=True, cwd=out.parent)
    finally:
        for f in files:
            f.unlink(missing_ok=True)


def piper_model(name: str) -> Path:
    return MODELS / f"{name}.onnx"


def _piper(name: str, text: str, out: Path, rate_pct: float):
    import wave
    m = piper_model(name)
    if not m.exists():
        MODELS.mkdir(parents=True, exist_ok=True)
        print(f"  Tải giọng offline {name} (lần đầu)…", flush=True)
        subprocess.run([sys.executable, "-m", "piper.download_voices", name, "--data-dir", str(MODELS)], check=True)
    from piper import PiperVoice, SynthesisConfig
    with _LOCK:
        if name not in _PIPER:
            _PIPER[name] = PiperVoice.load(str(m))
    with wave.open(str(out), "wb") as w:
        _PIPER[name].synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=1 / (1 + rate_pct / 100)))


def synth(voice: str, text: str, out: Path, rate_pct: float = 0, pitch_st: float = 0):
    """Đọc text bằng giọng `voice` → out (mp3 hoặc wav, ffmpeg đọc được cả hai).
    rate_pct / pitch_st: chỉnh thêm theo ngữ điệu câu gốc (cộng dồn với biến thể của giọng)."""
    out = Path(out)
    if voice.startswith("preset:"):
        _, _, base, st, rate = PRESETS[voice.split(":", 1)[1]]
        voice, pitch_st, rate_pct = f"edge:{base}", pitch_st + st, rate_pct + rate
    if voice.startswith("edge:"):
        name = voice.split(":", 1)[1]
        base_hz = EDGE_VI.get(name, ("", "", 160.0))[2]
        asyncio.run(edge_one(text, name, out, rate_pct, base_hz * (2 ** (pitch_st / 12) - 1)))
    elif voice == "google":
        raw = out.with_name(out.name + ".g.mp3")
        try:
            _google(text, raw)
            _shape(raw, out, rate_pct, pitch_st)
        finally:
            raw.unlink(missing_ok=True)
    elif voice.startswith("vieneu:"):
        raw = out.with_name(out.name + ".v.wav")
        try:
            vieneu_tts(text, voice.split(":", 1)[1], raw)
            _shape(raw, out, rate_pct, pitch_st)
        finally:
            raw.unlink(missing_ok=True)
    elif voice.startswith("piper:"):
        raw = out.with_name(out.name + ".p.wav")
        try:
            _piper(voice.split(":", 1)[1], text, raw, rate_pct)
            _shape(raw, out, 0, pitch_st)
        finally:
            raw.unlink(missing_ok=True)
    else:
        raise ValueError(f"Giọng không đọc trực tiếp được: {voice}")


def preview(voice: str, text: str | None = None) -> Path:
    """File nghe thử (nhớ lại theo giọng + câu, khỏi đọc lại)."""
    text = (text or SAMPLE_TEXT).strip()[:300]
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    out = PREVIEW_DIR / (hashlib.md5(f"{voice}|{text}".encode()).hexdigest()[:16] + ".mp3")
    if not out.exists():
        tmp = out.with_suffix(".tmp")
        synth(voice, text, tmp)
        _ff(["-i", tmp, "-ac", "1", "-b:a", "96k", "-f", "mp3", out])
        tmp.unlink(missing_ok=True)
    return out
