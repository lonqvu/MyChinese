"""Điều khiển Douyin Dub qua Telegram: gửi link / video, chọn bước, xem tiến độ, nhận thành phẩm.

Chỉ nhận lệnh từ đúng TELEGRAM_CHAT_ID (người đã bấm Start lúc kết nối) — bot chạy được lệnh trên máy bạn,
nên người lạ nhắn vào sẽ bị từ chối.

Lệnh:
  (gửi link)            → tạo dự án, chọn: làm tất cả / dịch xong thì dừng / làm tới bước…
  (gửi video ≤ 20MB)    → như trên (giới hạn tải file của Telegram Bot API)
  /ds                   → 10 dự án gần nhất
  /xem [số]             → tình trạng 1 dự án + nút thao tác
  /tiep [số]            → chạy tiếp từ bước còn dở
  Thêm chữ chatgpt vào cuối link / lệnh chạy (/tiep, /lamlai, /buoc, /kieu) để dùng ChatGPT làm AI chính
  cho lần đó; không ghi thì dùng AI mặc định trong Cài đặt. Vd: /tiep 2 chatgpt, /buoc 2 dich chatgpt
  /lamlai [số]          → làm lại giọng + video sau khi sửa lời (không dịch lại)
  /buoc [số] dich doc xuat …   → chạy đúng các bước chỉ định
  /sua [số] <câu> <lời mới>    → sửa 1 câu tiếng Việt
  /dung [số]            → dừng
  /video [số]           → gửi lại video thành phẩm
[số] là số thứ tự trong /ds; bỏ trống = dự án gần nhất.
"""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
from pathlib import Path

import requests

from douyin_dub import notify
from douyin_dub import profiles
from douyin_dub import publish
from douyin_dub.ai import prompts

# tên bước dễ gõ trên điện thoại → tên bước của pipeline
STEP_ALIAS = {
    "lay": "ingest", "tai": "ingest", "ingest": "ingest",
    "tach": "separate", "separate": "separate",
    "phude": "hardsub", "hardsub": "hardsub",
    "nghe": "asr", "asr": "asr",
    "ngudieu": "prosody", "prosody": "prosody",
    "giong": "voices", "voices": "voices",
    "thuatngu": "terms", "terms": "terms",
    "dich": "translate", "translate": "translate",
    "doc": "tts", "tts": "tts",
    "dongbo": "sync", "sync": "sync",
    "srt": "subtitle", "subtitle": "subtitle",
    "tron": "mix", "mix": "mix",
    "xuat": "render", "render": "render",
    "tieude": "package", "package": "package",
}
STEPS = ["ingest", "separate", "hardsub", "asr", "prosody", "voices", "terms", "translate",
         "tts", "sync", "subtitle", "mix", "render", "package"]
STEP_VI = {"ingest": "Lấy video", "separate": "Tách giọng", "hardsub": "Dò phụ đề Trung", "asr": "Nghe lời thoại",
           "prosody": "Đo ngữ điệu", "voices": "Giọng mẫu", "terms": "Bảng tên riêng", "translate": "Dịch",
           "tts": "Đọc tiếng Việt", "sync": "Kiểm tra đồng bộ", "subtitle": "Phụ đề", "mix": "Trộn âm",
           "render": "Xuất video", "package": "Tiêu đề, mô tả"}
STEP_SHORT = {v: k for k, v in STEP_ALIAS.items() if k != v}           # ingest → lay, ...
REVIEW_VI = {"pending": "🟡 chờ duyệt", "approved": "🟢 đã duyệt", "rejected": "⚫️ đã bỏ"}
STATUS_VI = {"queued": "⏳ chờ chạy", "running": "▶️ đang chạy", "done": "✅ xong", "failed": "❌ lỗi",
             "stopped": "⏸ đã dừng", "idle": "⚪️ chưa chạy"}
URL_RE = re.compile(r"https?://\S+")
MAX_DOWNLOAD = 20 * 1024 * 1024

S = None                      # douyin_dub.web.bot_api (gắn lúc start)
_listed: list[str] = []       # job id theo thứ tự lần /ds gần nhất
_keys: dict[str, str] = {}    # khoá ngắn cho nút bấm (callback_data tối đa 64 byte) → job id
_pick: dict[str, set] = {}    # job id → các bước đang chọn trên bàn phím


# ------------------------------------------------------------------ gửi tin
def _cfg():
    if S is None:                            # bot chưa khởi động (chạy test / dòng lệnh)
        return "", "", None, {}
    e = S.env_values()
    return e.get("TELEGRAM_BOT_TOKEN", ""), e.get("TELEGRAM_CHAT_ID", ""), (e.get("TELEGRAM_PROXY") or None), e


def api(method, files=None, http_timeout=30, **params):
    token, _, proxy, _ = _cfg()
    for k, v in list(params.items()):
        if isinstance(v, (dict, list)):
            params[k] = json.dumps(v, ensure_ascii=False)
    return notify.call(token, method, proxy, files=files, http_timeout=http_timeout, **params)


def say(text, kb=None, chat=None):
    _, chat_id, _, _ = _cfg()
    p = dict(chat_id=chat or chat_id, text=text[:4000], parse_mode="HTML", disable_web_page_preview="true")
    if kb:
        p["reply_markup"] = {"inline_keyboard": kb}
    try:
        return api("sendMessage", **p)
    except notify.TelegramError as e:
        print(f"[telegram] {e}")


def esc(s):
    return notify._esc(s)


def key(job_id: str) -> str:
    for k, v in _keys.items():
        if v == job_id:
            return k
    k = f"j{len(_keys) + 1}"
    _keys[k] = job_id
    return k


def btn(text, data):
    return {"text": text, "callback_data": data}


# ------------------------------------------------------------------ tìm dự án
def jobs_sorted() -> list[dict]:
    if not S.JOBS.exists():
        return []
    js = [S.job_summary(d) for d in S.JOBS.iterdir() if d.is_dir() and (d / "state.json").exists()]
    return sorted(js, key=lambda j: j["created"], reverse=True)


def pick_job(arg: str | None) -> Path | None:
    """'2' → dự án thứ 2 trong /ds; id đầy đủ; trống → dự án mới nhất."""
    if arg and arg.isdigit() and _listed and 1 <= int(arg) <= len(_listed):
        return S.JOBS / _listed[int(arg) - 1]
    if arg and (S.JOBS / arg).is_dir():
        return S.JOBS / arg
    if arg and arg.isdigit():
        js = jobs_sorted()
        return S.JOBS / js[int(arg) - 1]["id"] if 1 <= int(arg) <= len(js) else None
    js = jobs_sorted()
    return S.JOBS / js[0]["id"] if js and not arg else None


def parse_steps(words: list[str]) -> list[str] | None:
    out = []
    for w in words:
        w = w.lower().strip(",")
        if not w:
            continue
        if w in ("all", "tatca", "het"):
            return STEPS[:]
        if "-" in w:                           # dich-xuat = từ dịch tới xuất
            a, b = (STEP_ALIAS.get(x) for x in w.split("-", 1))
            if not a or not b:
                return None
            out += STEPS[STEPS.index(a):STEPS.index(b) + 1]
        elif w in STEP_ALIAS:
            out.append(STEP_ALIAS[w])
        else:
            return None
    return [s for s in STEPS if s in out]


# ------------------------------------------------------------------ hiển thị
def job_card(d: Path) -> tuple[str, list]:
    j = S.job_summary(d)
    st = j["status"]
    lines = [f"<b>{esc(j['name'])}</b>"]
    if j.get("source_url"):
        lines.append(f"🔗 {esc(j['source_url'])}")
    fr = j.get("framing")
    if fr and fr.get("busy"):
        lines.append("⏳ " + {"cho_drive": "Chờ Google Drive (chưa thấy thư mục đăng)",
                             "chep": "Đang chép vào thư mục đăng"}.get(fr.get("phase"), f"Đang ghép khung {fr.get('pct') or 0}%"))
    elif fr and fr.get("ok") is False:
        lines.append(f"⚠ Ghép khung lỗi: {esc((fr.get('error') or '')[:150])}")
    if j.get("publish_dir"):
        name = Path(j["publish_video"] or j["publish_dir"]).name
        lines.append(f"📁 Đã lưu: <code>{esc(name)}</code>"
                     + (f' — <a href="{esc(j["publish_web"])}">mở Google Drive</a>' if j.get("publish_web") else ""))
    lines.append(STATUS_VI.get(st, st))
    t = j.get("task")
    if t and st == "running":
        pct = int(t.get("percent") or 0)
        bar = "▓" * (pct // 10) + "░" * (10 - pct // 10)
        eta = f", còn ~{max(1, round(t['eta'] / 60))} phút" if t.get("eta") else ""
        lines[-1] += f" — {esc(t.get('step_label') or '')}\n{bar} {pct}% ({t['elapsed'] // 60}:{t['elapsed'] % 60:02d}{eta})"
        if t.get("detail"):
            lines.append(f"<i>{esc(t['detail'][:120])}</i>")
    paused = S.read_json(d / "state.json", {}).get("paused_at")
    if st == "stopped" and paused:
        lines[-1] += f" sau bước {esc(S.STEP_LABEL.get(paused, paused))}"
    if j.get("sync"):
        s = j["sync"]
        lines.append(f"Đồng bộ {s['ok']}/{s['parts']}" + (f", {s['review']} vế nên xem lại" if s["review"] else ""))
    if st == "failed" and j.get("error"):
        lines.append(esc(j["error"]))
    if j.get("review") and st == "done":
        lines.append(REVIEW_VI.get(j["review"], j["review"]))
    k = key(d.name)
    if st in ("running", "queued"):
        kb = [[btn("⏹ Dừng", f"stop:{k}"), btn("🔄 Cập nhật", f"view:{k}")]]
    else:
        kb = [[btn("▶️ Chạy tiếp", f"cont:{k}"), btn("🧩 Chọn bước", f"pick:{k}")],
              [btn("🔁 Làm lại giọng + video", f"rebuild:{k}")]]
        if j["has_output"]:
            kb.append([btn("🎬 Gửi video", f"video:{k}"), btn("📝 Xem bản dịch", f"text:{k}")])
            if j.get("review") == "pending":
                kb.insert(0, [btn("✅ Duyệt đăng", f"approve:{k}"), btn("🗑 Bỏ", f"reject:{k}")])
        elif (d / "segments.vi.json").exists():
            kb.append([btn("📝 Xem bản dịch", f"text:{k}")])
    return "\n".join(lines), kb


def pick_keyboard(d: Path) -> list:
    k, sel = key(d.name), _pick.setdefault(d.name, set())
    rows, row = [], []
    for s in STEPS:
        row.append(btn(("✅ " if s in sel else "▫️ ") + STEP_VI[s], f"t:{k}:{STEPS.index(s)}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([btn("Từ Dịch → hết", f"preset:{k}:translate"), btn("Từ Đọc → hết", f"preset:{k}:tts")])
    rows.append([btn(f"▶️ Chạy {len(sel)} bước", f"go:{k}"), btn("✖️ Huỷ", f"view:{k}")])
    return rows


def translation_text(d: Path, limit=3600) -> str:
    segs = S.read_json(d / "segments.vi.json", []) or []
    out, n = [], 0
    for i, s in enumerate(segs, 1):
        line = f"<b>{i}.</b> {esc(s.get('vi', ''))}\n<i>{esc(s['zh'])}</i>"
        if n + len(line) > limit:
            out.append(f"… còn {len(segs) - i + 1} câu, xem đủ trên giao diện web.")
            break
        out.append(line)
        n += len(line)
    return "\n".join(out) or "Chưa có bản dịch."


# ------------------------------------------------------------------ thao tác
OUTPUT = {"ingest": "input.mp4", "separate": "audio/vocals.wav", "asr": "segments.zh.json",
          "translate": "segments.vi.json", "tts": "tts/manifest.json", "subtitle": "vi.srt", "mix": "audio/final.wav"}
NEEDS = {"separate": ["ingest"], "hardsub": ["ingest"], "asr": ["separate"], "prosody": ["asr"], "voices": ["asr"],
         "terms": ["asr"], "translate": ["asr"], "tts": ["translate"], "sync": ["tts"], "subtitle": ["translate"],
         "mix": ["tts"], "render": ["mix", "subtitle"], "package": ["translate"]}


def missing_before(d: Path, steps: list[str]) -> list[str]:
    """Các bước phải làm trước mà chưa có kết quả và cũng không nằm trong danh sách đang chọn."""
    out = []
    for st in steps:
        for need in NEEDS.get(st, []):
            if need not in steps and not (d / OUTPUT[need]).exists() and need not in out:
                out.append(need)
    return out


def start_steps(d: Path, steps: list[str], announce: bool = True, ai: str | None = None):
    if S.active_task(d.name):
        return say("Dự án này đang chạy. Dừng trước rồi chọn lại.")
    miss = missing_before(d, steps)
    if miss:
        first = STEPS[min(STEPS.index(m) for m in miss)]
        return say(f"Chưa chạy được: cần bước <b>{', '.join(STEP_VI[m] for m in miss)}</b> trước.\n"
                   f"Gõ <code>/buoc {STEP_SHORT[first]}-{STEP_SHORT[steps[-1]]}</code> hoặc /tiep để chạy tiếp từ chỗ dở.")
    _pick.pop(d.name, None)
    S.rerun(d, "custom", options={"ai": ai} if ai is not None else None,
            extra=["--steps", ",".join(steps), "--force"])
    if announce:
        say(f"▶️ Chạy {len(steps)} bước: {', '.join(STEP_VI[s] for s in steps)}", [[btn("🔄 Xem tiến độ", f"view:{key(d.name)}")]])


MODE_WORDS = [                         # chữ gõ kèm link / sau /kieu → kiểu âm thanh
    ("dub", r"lồng\s*tiếng|long\s*tieng|\bdub\b"),
    ("subs", r"(?:chỉ\s*)?phụ\s*đề|(?:chi\s*)?phu\s*de|\bsubs?\b"),
    ("narrate", r"thuyết\s*minh(?!\s*phim)|thuyet\s*minh(?!\s*phim)|\bnarrate\b"),
]
TEXT_WORDS = [                         # nguồn lời
    ("screen", r"(?:lời\s*)?(?:từ\s*|tu\s*)?\bchữ(?!\w)(?:\s*trên\s*video)?|(?:tu\s*)?\bchu\s*tren\s*video"),
    ("speech", r"(?:lời\s*)?(?:từ\s*)?giọng\s*nói|giong\s*noi"),
]
MEME_WORD = r"\bmeme\b|\bmim\b|toàn\s*chữ|toan\s*chu"   # video meme / toàn chữ
VOICE_WORDS = [                        # chọn cách đọc cho riêng link này (mặc định: giọng có sẵn VieNeu)
    ("vc", r"giọng\s*gốc|giong\s*goc|seed-?vc"),
    ("clone", r"\bclone\b|nhân\s*bản\s*giọng|nhan\s*ban\s*giong"),
]
MODE_VI = {"dub": "lồng tiếng", "subs": "chỉ phụ đề", "narrate": "thuyết minh"}


def reset_defaults(o: dict) -> dict:
    """Tuỳ chọn dùng lại từ dự án trước, trừ những thứ chỉ áp cho 1 video: giọng (về mặc định VieNeu),
    nguồn lời, ghi chú, AI, thuật ngữ."""
    if o.pop("video_kind", None) == "meme":       # video trước là meme → kiểu âm thanh của meme không áp cho video sau
        o.pop("mode", None)
    if o.pop("profile", None):                   # video trước theo hồ sơ → video sau (không ghi hồ sơ) về mặc định
        for k in ("mode", "style", "burn_subs", "single_speaker", "orig_vol"):
            o.pop(k, None)
    for k in ("glossary", "ai", "text_from", "voice", "tts", "tts_manual"):
        o.pop(k, None)
    o["notes"] = ""
    return o


def options_text(o: dict) -> str:
    mode = {"dub": "lồng tiếng", "subs": "chỉ phụ đề"}.get(o.get("mode"), "thuyết minh")
    if o.get("video_kind") == "meme":
        mode = "video meme, " + mode
    else:
        mode += {"screen": ", lời lấy từ chữ trên video", "speech": ", lời lấy từ giọng nói"}.get(o.get("text_from"), "")
    if o.get("profile"):
        mode = f"hồ sơ <b>{esc(o['profile'])}</b> — " + mode
    sty = prompts.styles().get(o.get("style") or "tu_nhien", {}).get("name", "Tự nhiên")
    voice = "" if o.get("mode") == "subs" else f", giọng <b>{esc(S.voice_label(o))}</b>"
    return (f"Tuỳ chọn: {mode}{voice}{', in phụ đề' if o.get('burn_subs', True) else ''}, văn phong <b>{esc(sty)}</b>"
            + (", AI ChatGPT" if o.get("ai") == "chatgpt" else "") + ".")


def kind_from_text(text: str) -> tuple[dict, str]:
    """'link lồng tiếng, hài genz' → ({'mode': 'dub'}, 'hài genz'). Bỏ các chữ chỉ kiểu khỏi ghi chú."""
    o, rest = {}, text
    for val, pat in MODE_WORDS:
        m = re.search(pat, rest, re.I)
        if m and "mode" not in o:
            o["mode"] = val
            rest = rest[:m.start()] + " " + rest[m.end():]
    m = re.search(MEME_WORD, rest, re.I)
    if m:
        o["video_kind"] = "meme"
        o["text_from"] = "screen"
        o.setdefault("mode", "subs")             # meme: mặc định giữ nhạc gốc, chỉ in chữ Việt
        rest = rest[:m.start()] + " " + rest[m.end():]
    for val, pat in TEXT_WORDS:
        m = re.search(pat, rest, re.I)
        if m and "text_from" not in o:
            o["text_from"] = val
            rest = rest[:m.start()] + " " + rest[m.end():]
    for val, pat in VOICE_WORDS:
        m = re.search(pat, rest, re.I)
        if m and "tts" not in o:
            o.update(tts=val, tts_manual=True)
            rest = rest[:m.start()] + " " + rest[m.end():]
    if o.get("mode") == "subs":
        o["burn_subs"] = True
    return o, re.sub(r"\s{2,}", " ", rest).strip(" ,.;-|")


def change_kind(d: Path, text: str, ai: str | None = None):
    """/kieu [dự án] lồng tiếng|thuyết minh|phụ đề → đổi kiểu âm thanh, chỉ làm lại phần cần (không dịch lại)."""
    kind, _ = kind_from_text(text)
    new = kind.get("mode")
    if not new:
        return say("Cú pháp: <code>/kieu [dự án] longtieng</code> — kiểu: <b>longtieng</b>, <b>thuyetminh</b>, <b>phude</b>")
    if S.active_task(d.name):
        return say("Dự án này đang chạy. Đợi xong hoặc /dung trước.")
    if not (d / "segments.vi.json").exists():
        return say("Dự án chưa dịch xong — đổi kiểu bằng cách gửi lại link kèm chữ "
                   f"<code>{MODE_VI[new]}</code>, hoặc /tiep rồi đổi sau.")
    st = S.read_json(d / "state.json", {}) or {}
    old = (st.get("options") or {}).get("mode") or "narrate"
    if new == old and (d / "output.mp4").exists():
        return say(f"Dự án này đã là {MODE_VI[new]} rồi.")
    if new == "subs":
        steps = ["subtitle", "render"]                     # giữ tiếng gốc, chỉ in phụ đề
    elif old != "subs" and (d / "manifest.json").exists():
        steps = ["mix", "render"]                          # thuyết minh ↔ lồng tiếng: chỉ khác trộn tiếng gốc
    else:
        steps = ["voices", "tts", "sync", "subtitle", "mix", "render"]   # từ chỉ phụ đề → phải đọc tiếng Việt
    opts = {"mode": new, **({"burn_subs": True} if new == "subs" else {}), **({"ai": ai} if ai is not None else {})}
    S.rerun(d, "custom", opts, extra=["--steps", ",".join(steps), "--force"])
    say(f"🔁 Đổi sang <b>{MODE_VI[new]}</b>: {esc(S.job_summary(d)['name'])}\n"
        f"Làm lại {len(steps)} bước: {', '.join(STEP_VI[x] for x in steps)} (không dịch lại).",
        [[btn("🔄 Xem tiến độ", f"view:{key(d.name)}")]])


def share_notes(before: str, after: str) -> str:
    """Bỏ phần chữ tự sinh khi bấm Chia sẻ trên Douyin ("9.71 复制打开抖音，看看【…】… https://v.douyin.com/… :4pm z@t.rr FuF:/"),
    chỉ giữ chữ bạn tự gõ thêm."""
    if re.search(r"复制打开抖音|打开抖音|复制此链接|抖音搜索", before + after):
        before = ""
        m = re.search(r"\S+:/", after)                   # mã chia sẻ kết thúc bằng "xxx:/"
        after = after[m.end():] if m else (after if re.search(r"[a-zA-ZÀ-ỹ]{3,}\s+[a-zA-ZÀ-ỹ]{2,}", after) else "")
    return (before + " " + after).strip()


def extract_ai(text: str) -> tuple[str | None, str]:
    """Recognize an explicit ChatGPT marker in a Telegram link or caption."""
    if re.search(r"(?<!\w)chatgpt(?!\w)", text, re.I):
        return "chatgpt", re.sub(r"(?<!\w)chatgpt(?!\w)", " ", text, flags=re.I).strip(" ,.;-|\n")
    return None, text


def style_from_text(text: str) -> tuple[str | None, str]:
    """'link + văn phong hài genz, nhân vật chính tên Tiểu Quất' → ('hai_genz', 'nhân vật chính tên Tiểu Quất')."""
    low = text.lower()
    for k, v in prompts.styles().items():
        for cand in {v["name"].lower(), v["name"].split(",")[0].strip().lower(), k.replace("_", " ")}:
            if cand in low:
                rest = re.sub(r"(?i)(văn phong|giọng|style)?\s*:?\s*" + re.escape(cand), "", text, count=1)
                return k, rest.strip(" ,.;-|")
    return None, text.strip()


def new_job_from(src: str, name: str, is_file: bool, extra_text: str = ""):
    last = jobs_sorted()
    o = reset_defaults(dict(last[0]["options"]) if last else {})   # dùng lại kiểu âm thanh, phụ đề, văn phong…
    ai, extra_text = extract_ai(extra_text)
    prof, extra_text = profiles.from_text(extra_text)
    if prof:                                     # "link @TikTok A" → làm theo hồ sơ, chữ khác gõ kèm vẫn được áp thêm
        o = profiles.apply(prof)
    if ai:
        o["ai"] = ai
    if extra_text:
        kind, extra_text = kind_from_text(extra_text)
        o.update(kind)
    if extra_text:
        style, notes = style_from_text(extra_text)
        if style:
            o["style"] = style
        o["notes"] = " ".join(x for x in ((o.get("notes") or "") if prof else "", notes) if x)   # ghi chú hồ sơ + chữ gõ thêm
    d = S.new_job_dir(name)
    S.start_new_job(d, name, src, o, is_file=is_file, run=False)
    k = key(d.name)
    say(f"Đã nhận: <b>{esc(name)}</b>\n{options_text(o)}"
        + (f"\nGhi chú cho AI: <i>{esc(o['notes'])}</i>" if o.get("notes") else "") + "\nLàm thế nào?",
        [[btn("▶️ Làm tất cả", f"all:{k}")],
         [btn("📝 Dịch xong thì dừng để xem", f"until:{k}:translate")],
         [btn("🧩 Làm tới bước…", f"untilpick:{k}")]])


def download_tg_file(file_id: str, dest: Path):
    token, _, proxy, _ = _cfg()
    info = api("getFile", file_id=file_id)
    url = f"https://api.telegram.org/file/bot{token}/{info['file_path']}"
    with requests.get(url, stream=True, timeout=600, proxies=notify._proxies(proxy)) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)


def send_output(d: Path):
    out = d / "output.mp4"
    if not out.exists():
        return say("Dự án này chưa có video thành phẩm.")
    token, chat, proxy, e = _cfg()
    say("Đang gửi video…" if out.stat().st_size <= notify.MAX_VIDEO else "Video quá 50MB, đang làm bản xem trước ngắn…")
    vid, note = notify.video_for_telegram(out, e)
    if not vid:
        return say(note + f" Lấy trên máy: {esc(out)}")
    notify.send_video(token, chat, vid, f"🎬 {esc(S.job_summary(d)['name'])}" + (f"\n{note}" if note else ""), proxy)


def paused(d: Path, task):
    """Gọi khi 1 lần chạy từng phần xong (vd dừng sau bản dịch)."""
    k = key(d.name)
    head = f"⏸ <b>{esc(S.job_summary(d)['name'])}</b> xong tới bước {esc(S.STEP_LABEL.get(task.step, task.step))}."
    kb = [[btn("▶️ Làm tiếp", f"cont:{k}"), btn("🧩 Chọn bước", f"pick:{k}")]]
    if task.step == "4" and (d / "segments.vi.json").exists():
        say(head + "\nBản dịch bên dưới. Sửa câu nào thì gõ: <code>/sua 3 lời mới</code>\n\n" + translation_text(d), kb)
    else:
        say(head, kb)


# ------------------------------------------------------------------ duyệt trước khi đăng
def package_text(d: Path) -> str:
    pkg = S.read_json(d / "package.json", {}) or {}
    name = S.read_json(d / "state.json", {}).get("name", d.name)
    title = pkg.get("title") or name
    out = [f"<b>Tiêu đề trên khung:</b> {esc(title)}"]
    if pkg.get("seo_title"):
        out.append(f"<b>Tiêu đề đăng (SEO):</b> {esc(pkg['seo_title'])}")
    others = [t for t in pkg.get("titles", []) if t != title]
    for i, t in enumerate(pkg.get("titles", []), 1):
        if t in others:
            out.append(f"  {i}. {esc(t)}")
    out.append(f"\n<b>Mô tả:</b> {esc(pkg.get('description') or '(chưa có)')}")
    if pkg.get("hashtags"):
        out.append(esc(" ".join(pkg["hashtags"])))
    if pkg.get("keywords"):
        out.append(f"<b>Từ khoá:</b> {esc(', '.join(pkg['keywords']))}")
    return "\n".join(out)


def approval_kb(d: Path) -> list:
    k = key(d.name)
    pkg = S.read_json(d / "package.json", {}) or {}
    rows = [[btn("✅ Duyệt đăng", f"approve:{k}"), btn("🗑 Bỏ", f"reject:{k}")]]
    titles = pkg.get("titles", [])
    if len(titles) > 1:
        rows.append([btn(f"Dùng tiêu đề {i}", f"pickt:{k}:{i - 1}") for i in range(1, len(titles) + 1)])
    rows.append([btn("🔄 AI viết lại tiêu đề", f"regen:{k}"), btn("🔁 Làm lại giọng + video", f"rebuild:{k}")])
    return rows


def ask_approval(d: Path, task) -> bool:
    """Gửi video + tiêu đề/mô tả + nút duyệt. Trả False nếu bot chưa bật (server sẽ gửi thông báo thường)."""
    token, chat, proxy, e = _cfg()
    if not token or not chat or e.get("TELEGRAM_ENABLED", "1") == "0":
        return False
    j = S.job_summary(d)
    head = f"🟡 <b>Chờ duyệt:</b> {esc(j['name'])}"
    prof = (S.read_json(d / "state.json", {}).get("options") or {}).get("profile")
    if prof:
        head += f"\n📌 Đăng lên: <b>{esc(prof)}</b>"
    if j.get("sync"):
        sy = j["sync"]
        head += f"\nĐồng bộ {sy['ok']}/{sy['parts']}" + (f", {sy['review']} vế nên xem lại" if sy["review"] else "")
    body = head + "\n\n" + package_text(d) + "\n\nXem video rồi bấm Duyệt thì mới được đăng."
    out = d / "output.mp4"
    try:
        vid, note = notify.video_for_telegram(out, e) if e.get("TELEGRAM_SEND_VIDEO", "1") == "1" else (None, "")
        if note:
            body = head + "\n" + note + "\n\n" + package_text(d) + "\n\nXem video rồi bấm Duyệt thì mới được đăng."
        if vid:
            with open(vid, "rb") as fh:
                api("sendVideo", files={"video": (vid.name, fh, "video/mp4")}, http_timeout=600, chat_id=chat,
                    caption=body[:1000], parse_mode="HTML", supports_streaming="true",
                    reply_markup={"inline_keyboard": approval_kb(d)})
            if len(body) > 1000:
                say(package_text(d))
        else:
            say(body, approval_kb(d))
        return True
    except Exception as err:  # noqa: BLE001
        print(f"[telegram] {err}")
        return False


def set_title(d: Path, title: str = None, desc: str = None):
    f = d / "package.json"
    pkg = S.read_json(f, {}) or {}
    if title:
        pkg["title"] = title.strip()
        pkg.pop("seo_title", None)               # tự sửa tiêu đề → dùng đúng tiêu đề đó để đăng
    if desc:
        pkg["description"] = desc.strip()
    S.write_json(f, pkg)


def approve(d: Path):
    if S.read_json(d / "state.json", {}).get("review") == "approved":
        return say("Video này đã duyệt rồi.")
    S.save_job_state(d, review="approved", approved_at=time.time())
    try:
        where = publish.publish(d, S.env_values())
        say(f"🟢 Đã duyệt: <b>{esc(S.job_summary(d)['name'])}</b>\n{esc(where)}")
    except Exception as err:  # noqa: BLE001
        say(f"Đã duyệt nhưng đăng lỗi: {esc(err)}")


# ------------------------------------------------------------------ xử lý tin nhắn
HELP = """<b>Douyin Dub</b> — điều khiển qua Telegram
• Gửi <b>link</b> Douyin/Bilibili/YouTube hoặc <b>video</b> (≤20MB) để tạo dự án mới.
  Gõ thêm chữ sau link: <b>lồng tiếng</b> / <b>thuyết minh</b> / <b>phụ đề</b> = kiểu âm thanh,
  <b>meme</b> = video meme / toàn chữ (dịch chữ trên hình, in đè đúng chỗ, giữ nhạc gốc);
  <b>chữ</b> = lấy lời từ chữ trên video; <b>giọng gốc</b> = giống nhân vật gốc (Seed-VC),
  <b>clone</b> = VieNeu bắt chước giọng gốc (mặc định: giọng có sẵn VieNeu); tên văn phong thì tự chọn;
  còn lại là ghi chú cho AI
  (vd: <code>link lồng tiếng, hài hước genz, nhân vật chính tên Tiểu Quất</code>)
  Không ghi kiểu thì dùng lại kiểu của dự án gần nhất.
• /ds — 10 dự án gần nhất
• /xem 2 — tình trạng dự án số 2 (bỏ số = mới nhất)
• /tiep 2 — chạy tiếp phần còn dở
  Thêm <code>chatgpt</code> sau link hoặc lệnh chạy (/tiep /lamlai /buoc /kieu) = ép dùng ChatGPT lần đó (mặc định đã là ChatGPT, trừ khi bạn đổi ở Cài đặt)
• /lamlai 2 — làm lại giọng + video sau khi sửa lời
• /buoc 2 dich doc dongbo xuat — chạy đúng các bước này
  (hoặc khoảng: <code>/buoc 2 doc-xuat</code>; <code>/buoc 2 all</code> = tất cả)
• /sua 2 5 lời mới cho câu 5
• /cho — video đang chờ duyệt · /duyet 2 — duyệt đăng
• /tieude 2 tiêu đề mới · /mota 2 mô tả mới
• /kieu 2 longtieng — đổi kiểu (longtieng / thuyetminh / phude), không dịch lại
• /dung 2 · /video 2
• <b>Hồ sơ</b>: /hoso — danh sách; gửi <code>link @tên-hồ-sơ</code> = làm theo hồ sơ đó
• <b>Theo dõi kênh</b>: /theodoi link-kênh [@hồ-sơ] — có video mới là tự làm · /kenh — danh sách · /kiemtra · /botheodoi 1
Tên bước: lay, tach, phude, nghe, ngudieu, giong, thuatngu, dich, doc, dongbo, srt, tron, xuat, tieude
Video làm xong sẽ <b>chờ bạn duyệt</b>, chưa duyệt thì không đăng."""


def on_message(m: dict):
    text = (m.get("text") or m.get("caption") or "").strip()
    vid = m.get("video") or (m.get("document") if str(m.get("document", {}).get("mime_type", "")).startswith("video") else None)
    if vid:
        if vid.get("file_size", 0) > MAX_DOWNLOAD:
            return say("Video lớn hơn 20MB: Telegram không cho bot tải về. Gửi link, hoặc thả video vào giao diện web.")
        name = Path(vid.get("file_name") or "telegram").stem or "telegram"
        ai, caption = extract_ai(text)
        if caption and not caption.startswith("/"):
            name = caption[:60]
        d = S.new_job_dir(name)
        src = d / "source.mp4"
        say("Đang tải video về máy…")
        download_tg_file(vid["file_id"], src)
        _start_from_existing_dir(d, name, str(src), ai=ai)
        return
    url = URL_RE.search(text)
    if url and not text.startswith("/") and re.search(r"douyin\.com/user/", url.group(0)):
        meme = ["meme"] if re.search(r"\bmeme\b|toàn\s*chữ|toan\s*chu", text, re.I) else []
        return watch_cmd("/theodoi", [url.group(0), *meme])   # link trang cá nhân → theo dõi kênh, không phải 1 video
    if url and not text.startswith("/"):
        name = re.sub(r"^https?://(www\.)?", "", url.group(0))[:60]
        rest = share_notes(text[:url.start()], text[url.end():])
        return new_job_from(url.group(0), name, is_file=False, extra_text=rest)
    if not text.startswith("/"):
        return say("Gửi link hoặc video để dịch, gõ /help để xem lệnh.")
    cmd, *args = text.split()
    cmd = cmd.split("@")[0].lower()
    if cmd in ("/start", "/help"):
        return say(HELP)
    if cmd == "/hoso":
        ps = profiles.load()
        if not ps:
            return say("Chưa có hồ sơ nào. Tạo trên web: chọn tuỳ chọn khi dịch video → <b>Lưu thành hồ sơ</b>.")
        return say("📌 Hồ sơ cấu hình:\n" + "\n".join(f"• <b>{esc(p['name'])}</b> — {esc(profiles.summary(p))}" for p in ps)
                   + "\n\nDùng: gửi link kèm tên hồ sơ, vd <code>link @" + esc(ps[0]["name"]) + "</code>; "
                   "theo dõi kênh: <code>/theodoi link-kênh @" + esc(ps[0]["name"]) + "</code>")
    if cmd == "/cho":
        js = [j for j in jobs_sorted() if j.get("review") == "pending"]
        if not js:
            return say("Không có video nào chờ duyệt.")
        _listed[:] = [j["id"] for j in js]
        return say("Chờ duyệt:\n" + "\n".join(f"{i}. {esc(j['name'][:50])}" for i, j in enumerate(js, 1))
                   + "\n\n/xem số để mở, /duyet số để duyệt")
    if cmd == "/ds":
        js = jobs_sorted()[:10]
        _listed[:] = [j["id"] for j in js]
        if not js:
            return say("Chưa có dự án nào. Gửi link hoặc video để bắt đầu.")
        return say("\n".join(f"{i}. {STATUS_VI.get(j['status'], j['status'])} {esc(j['name'][:50])}"
                             for i, j in enumerate(js, 1)) + "\n\n/xem số để xem chi tiết")
    if cmd in ("/theodoi", "/kenh", "/botheodoi", "/kiemtra"):
        return watch_cmd(cmd, args)
    # các lệnh còn lại cần 1 dự án; số đầu tiên (nếu có) là số thứ tự dự án
    arg = args[0] if args and (args[0].isdigit() or (S.JOBS / args[0]).is_dir()) else None
    if arg:
        args = args[1:]
    ai = None
    if cmd in ("/tiep", "/lamlai", "/buoc", "/kieu"):
        # Chọn AI theo từng lệnh chạy: có chữ chatgpt → ChatGPT, không có → AI mặc định ("" xoá lựa chọn cũ).
        # Lệnh sửa chữ (/sua, /tieude, /mota) giữ nguyên chữ "chatgpt" nằm trong lời người dùng.
        ai = "chatgpt" if any(x.lower() == "chatgpt" for x in args) else ""
        args = [x for x in args if x.lower() != "chatgpt"]
    d = pick_job(arg)
    if not d or not d.exists():
        return say("Không tìm thấy dự án. Gõ /ds để xem danh sách.")
    if cmd == "/xem":
        return say(*job_card(d))
    if cmd == "/duyet":
        return approve(d)
    if cmd in ("/tieude", "/mota"):
        if not args:
            return say(f"Cú pháp: <code>{cmd} [dự án] nội dung mới</code>")
        set_title(d, **({"title": " ".join(args)} if cmd == "/tieude" else {"desc": " ".join(args)}))
        return say("Đã sửa.\n\n" + package_text(d), approval_kb(d))
    if cmd == "/tiep":
        return _run(d, "continue", ai=ai)
    if cmd == "/lamlai":
        return _run(d, "rebuild", ai=ai)
    if cmd == "/dung":
        S.stop_job(d.name)
        return say("⏹ Đã dừng.")
    if cmd == "/video":
        return send_output(d)
    if cmd == "/kieu":
        return change_kind(d, " ".join(args), ai=ai)
    if cmd == "/buoc":
        if not args:
            return say("Chọn bước:", pick_keyboard(d))
        steps = parse_steps(args)
        if not steps:
            return say("Không hiểu tên bước. Gõ /help để xem tên các bước.")
        return start_steps(d, steps, ai=ai)
    if cmd == "/sua":
        if len(args) < 2 or not args[0].isdigit():
            return say("Cú pháp: <code>/sua [dự án] số_câu lời mới</code>, vd <code>/sua 5 Xin chào mọi người</code>")
        segs = S.read_json(d / "segments.vi.json", []) or []
        i = int(args[0])
        if not 1 <= i <= len(segs):
            return say(f"Dự án này có {len(segs)} câu.")
        S.save_segments(d.name, {str(segs[i - 1]["id"]): " ".join(args[1:])})
        return say(f"Đã sửa câu {i}. Sửa xong hết thì bấm:", [[btn("🔁 Làm lại giọng + video", f"rebuild:{key(d.name)}")]])
    say("Không có lệnh này. Gõ /help.")


def _ago(t: float) -> str:
    if not t:
        return "chưa"
    m = int((time.time() - t) // 60)
    return f"{m} phút trước" if m < 90 else f"{m // 60} giờ trước" if m < 48 * 60 else f"{m // 1440} ngày trước"


def watch_cmd(cmd: str, args: list[str]):
    """Theo dõi kênh Douyin: /theodoi link · /kenh · /botheodoi số · /kiemtra"""
    from douyin_dub.sources import watcher
    if cmd == "/theodoi":
        if not args:
            return say("Cú pháp: <code>/theodoi link-trang-cá-nhân-kênh</code> (thêm chữ <code>meme</code> nếu là kênh meme / toàn chữ)\n"
                       "Trên Douyin: mở kênh → ⋯ / Chia sẻ → Sao chép liên kết, rồi dán vào đây.")
        prof, text = profiles.from_text(" ".join(args))
        try:
            ch = watcher.add(text)
        except ValueError as e:
            return say(f"❌ {esc(e)}")
        if prof:
            watcher.set_profile(ch["sec_uid"], prof["name"])
            ch["profile"] = prof["name"]
        S.watch_check_now()
        kind = f" (hồ sơ <b>{esc(ch['profile'])}</b>)" if ch.get("profile") else \
            " (kiểu <b>video meme</b>)" if ch.get("kind") == "meme" else ""
        return say(f"📡 Đã thêm kênh{kind}. App đang mở trang kênh để ghi nhớ các video hiện có (chừng 1 phút); "
                   f"từ giờ cứ {watcher.hours():g} tiếng kiểm tra 1 lần, có video mới là tự làm.\n"
                   f"<code>{esc(ch['sec_uid'][:24])}…</code>")
    chs = watcher.load()["channels"]
    if cmd == "/botheodoi":
        if not args:
            return say("Cú pháp: <code>/botheodoi số</code> (số trong /kenh)")
        hit = watcher.remove(args[0])
        return say(f"Đã bỏ theo dõi <b>{esc(hit.get('name') or hit['sec_uid'][:16])}</b>." if hit else "Không có kênh số này. Gõ /kenh.")
    if cmd == "/kiemtra":
        if not chs:
            return say("Chưa theo dõi kênh nào. Gõ /theodoi link-kênh.")
        if watcher.checking():
            return say("Đang kiểm tra rồi, đợi chút.")
        S.watch_check_now()
        return say(f"🔎 Đang kiểm tra {len(chs)} kênh… có video mới sẽ báo ở đây.")
    if not chs:
        return say("Chưa theo dõi kênh nào. Gõ <code>/theodoi link-kênh</code> để thêm.")
    rows = []
    for i, c in enumerate(chs, 1):
        st = f"⚠️ {esc(c['last_error'][:120])}" if c.get("last_error") else \
            f"kiểm tra {_ago(c.get('last_check'))}" + (f", video mới gần nhất {_ago(c['last_new'])}" if c.get("last_new") else "")
        meme = f" [{esc(c['profile'])}]" if c.get("profile") else " [meme]" if c.get("kind") == "meme" else ""
        rows.append(f"{i}. <b>{esc(c.get('name') or c['sec_uid'][:16])}</b>{meme} — {st}")
    return say(f"📡 Đang theo dõi ({watcher.hours():g} tiếng/lần):\n" + "\n".join(rows)
               + "\n\n/kiemtra — kiểm tra ngay · /botheodoi số — bỏ theo dõi")


def _start_from_existing_dir(d: Path, name: str, src: str, ai: str | None = None):
    last = [j for j in jobs_sorted() if j["id"] != d.name]
    o = reset_defaults(dict(last[0]["options"]) if last else {})
    if ai:
        o["ai"] = ai
    S.start_new_job(d, name, src, o, is_file=True, run=False)
    k = key(d.name)
    say(f"Đã nhận video: <b>{esc(name)}</b>\n{options_text(o)}\nLàm thế nào?",
        [[btn("▶️ Làm tất cả", f"all:{k}")],
         [btn("📝 Dịch xong thì dừng để xem", f"until:{k}:translate")],
         [btn("🧩 Làm tới bước…", f"untilpick:{k}")]])


def _run(d: Path, mode: str, ai: str | None = None):
    if S.active_task(d.name):
        return say("Dự án này đang chạy rồi.")
    S.rerun(d, mode, options={"ai": ai} if ai is not None else None)
    say({"continue": "▶️ Chạy tiếp", "rebuild": "🔁 Đang làm lại giọng + video"}[mode] + f": {esc(S.job_summary(d)['name'])}",
        [[btn("🔄 Xem tiến độ", f"view:{key(d.name)}")]])


def on_callback(q: dict):
    data = q.get("data", "")
    try:
        api("answerCallbackQuery", callback_query_id=q["id"])
    except notify.TelegramError:
        pass
    parts = data.split(":")
    job_id = _keys.get(parts[1]) if len(parts) > 1 else None
    if not job_id or not (S.JOBS / job_id).is_dir():
        return say("Nút này đã cũ (app vừa khởi động lại). Gõ /ds để mở lại dự án.")
    d, act = S.JOBS / job_id, parts[0]
    msg = q.get("message", {})

    def edit(text, kb=None):
        p = dict(chat_id=msg["chat"]["id"], message_id=msg["message_id"], text=text[:4000], parse_mode="HTML")
        if kb is not None:
            p["reply_markup"] = {"inline_keyboard": kb}
        try:
            api("editMessageText", **p)
        except notify.TelegramError as e:
            if "not modified" not in str(e):
                say(text, kb)

    if act == "all":
        st = S.read_json(d / "state.json", {})
        if S.active_task(job_id):
            return
        S.rerun(d, "continue")
        return edit(f"▶️ Làm tất cả: <b>{esc(st.get('name', job_id))}</b>. Xong mình nhắn.", [[btn("🔄 Xem tiến độ", f"view:{parts[1]}")]])
    if act == "until":
        S.rerun(d, "custom", extra=["--until", parts[2]])
        return edit(f"▶️ Làm tới bước {STEP_VI[parts[2]]} rồi dừng.", [[btn("🔄 Xem tiến độ", f"view:{parts[1]}")]])
    if act == "untilpick":
        rows = [[btn(STEP_VI[s], f"until:{parts[1]}:{s}") for s in STEPS[i:i + 2]] for i in range(0, len(STEPS), 2)]
        return edit("Làm từ đầu tới bước nào?", rows)
    if act == "view":
        return edit(*job_card(d))
    if act == "stop":
        S.stop_job(job_id)
        return edit("⏹ Đã dừng.", job_card(d)[1])
    if act == "cont":
        return _run(d, "continue")
    if act == "rebuild":
        return _run(d, "rebuild")
    if act == "video":
        return send_output(d)
    if act == "approve":
        return approve(d)
    if act == "reject":
        S.save_job_state(d, review="rejected")
        return say(f"⚫️ Đã bỏ: {esc(S.job_summary(d)['name'])}. Không đăng.")
    if act == "pickt":
        pkg = S.read_json(d / "package.json", {}) or {}
        set_title(d, title=pkg.get("titles", [""])[int(parts[2])])
        return say("Đã đổi.\n\n" + package_text(d), approval_kb(d))
    if act == "regen":
        return start_steps(d, ["package"])
    if act == "text":
        return say(translation_text(d))
    if act == "pick":
        _pick[job_id] = set()
        return edit("Chọn các bước cần chạy (chạy lại kể cả bước đã xong):", pick_keyboard(d))
    if act == "t":
        sel = _pick.setdefault(job_id, set())
        s = STEPS[int(parts[2])]
        sel.symmetric_difference_update({s})
        return edit("Chọn các bước cần chạy (chạy lại kể cả bước đã xong):", pick_keyboard(d))
    if act == "preset":
        _pick[job_id] = set(STEPS[STEPS.index(parts[2]):])
        return edit("Chọn các bước cần chạy (chạy lại kể cả bước đã xong):", pick_keyboard(d))
    if act == "go":
        sel = _pick.get(job_id) or set()
        if not sel:
            return say("Chưa chọn bước nào.")
        steps = [s for s in STEPS if s in sel]
        if missing_before(d, steps):
            return start_steps(d, steps)
        edit(f"▶️ Chạy: {', '.join(STEP_VI[s] for s in steps)}", [[btn("🔄 Xem tiến độ", f"view:{parts[1]}")]])
        return start_steps(d, steps, announce=False)


# ------------------------------------------------------------------ vòng lặp nhận tin
def _loop():
    offset, warned, announced = None, set(), None
    while True:
        token, chat, proxy, e = _cfg()
        if not token or not chat or e.get("TELEGRAM_COMMANDS", "1") == "0":
            time.sleep(10)                      # chưa kết nối (lúc kết nối, trang Cài đặt cần tự đọc getUpdates)
            continue
        if announced != token:
            try:
                api("setMyCommands", commands=[
                    {"command": "cho", "description": "Video chờ duyệt"},
                    {"command": "ds", "description": "Danh sách dự án"},
                    {"command": "xem", "description": "Xem tình trạng dự án"},
                    {"command": "tiep", "description": "Chạy tiếp"},
                    {"command": "buoc", "description": "Chạy các bước chỉ định"},
                    {"command": "lamlai", "description": "Làm lại giọng + video"},
                    {"command": "video", "description": "Gửi video thành phẩm"},
                    {"command": "kieu", "description": "Đổi lồng tiếng / thuyết minh / phụ đề"},
                    {"command": "dung", "description": "Dừng"},
                    {"command": "kenh", "description": "Kênh Douyin đang theo dõi"},
                    {"command": "hoso", "description": "Hồ sơ cấu hình (mỗi kênh đăng 1 bộ tuỳ chọn)"},
                    {"command": "theodoi", "description": "Theo dõi kênh Douyin (dán link kênh)"},
                    {"command": "kiemtra", "description": "Kiểm tra kênh có video mới ngay"},
                    {"command": "help", "description": "Hướng dẫn"}])
                announced = token
            except notify.TelegramError as err:
                print(f"[telegram] {err}")
                time.sleep(30)
                continue
        try:
            params = {"timeout": 50, "allowed_updates": ["message", "callback_query"]}
            if offset:
                params["offset"] = offset
            ups = api("getUpdates", http_timeout=70, **params)
        except notify.TelegramError as err:
            print(f"[telegram] {err}")
            time.sleep(30)
            continue
        except Exception as err:  # noqa: BLE001
            print(f"[telegram] {type(err).__name__}: {err}")
            time.sleep(15)
            continue
        for u in ups:
            offset = u["update_id"] + 1
            m = u.get("message") or (u.get("callback_query") or {}).get("message") or {}
            from_chat = str(m.get("chat", {}).get("id", ""))
            if from_chat != str(chat):
                if from_chat and from_chat not in warned:   # người lạ: từ chối, chỉ báo 1 lần
                    warned.add(from_chat)
                    say("Bot này là của riêng một người, không nhận lệnh từ bạn.", chat=from_chat)
                continue
            try:
                if "callback_query" in u:
                    on_callback(u["callback_query"])
                else:
                    on_message(u["message"])
            except Exception as err:  # noqa: BLE001
                traceback.print_exc()
                say(f"Lỗi khi xử lý lệnh: {esc(type(err).__name__)}: {esc(str(err)[:300])}")


def start(server_api):
    """Bật bot (luồng nền). server_api: douyin_dub.web.bot_api — các hàm máy chủ mà bot dùng."""
    global S
    S = server_api
    threading.Thread(target=_loop, daemon=True, name="telegram-bot").start()
