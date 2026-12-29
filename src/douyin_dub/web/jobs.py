"""API dự án: tạo, chạy lại, dừng, xoá; lời thoại, bảng nhân vật, người nói; tải file; theo dõi tiến độ."""
import asyncio
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from douyin_dub import addons as ins
from douyin_dub.sources import douyin
from douyin_dub.web.common import COOKIES_FILE, env_values, ffprobe_duration, job_dir, JOBS, read_json, slug, write_json
from douyin_dub.web.tasks import (active_task, job_summary, _kill, NAME_TAG, run_pipeline, save_job_state,
    start_thread, Task, TASKS)


router = APIRouter()


def vieneu_default() -> bool:
    """Giọng mặc định là giọng có sẵn của VieNeu: đã bật VieNeu (menu 5) và không ép dùng Edge (TTS_BASE=edge)."""
    return ins.vieneu_installed() and (env_values().get("TTS_BASE") or "auto").lower() != "edge"


def pick_tts(o: dict) -> str:
    """Giọng mặc định (bạn chưa tự chọn): giọng có sẵn của VieNeu nếu đã bật — engine "edge" = giọng thường, đọc bằng
    VieNeu (xem base_tts). Chưa bật VieNeu mà có Seed-VC → tự nâng lên vc (tắt bằng TTS_AUTO_VC=0).
    Chọn vc mà chưa cài Seed-VC → lùi về giọng thường để video vẫn chạy được."""
    tts = o.get("tts") or "edge"
    has_vc = ins.seedvc_installed()
    if tts == "edge" and has_vc and not o.get("tts_manual") and not vieneu_default() \
            and env_values().get("TTS_AUTO_VC", "1") != "0":
        return "vc"
    if tts == "vc" and not has_vc:
        return "edge"
    return tts


def voice_label(o: dict) -> str:
    """Giọng sẽ thật sự dùng, để báo cho người dùng (Telegram, web)."""
    voice = o.get("voice") or ""
    if voice.startswith("vieneu:"):
        return f"VieNeu {voice.split(':', 1)[1]}"
    if voice.startswith(("edge:", "preset:")):
        return f"Microsoft {voice.split(':', 1)[1]}"
    if voice and voice not in ("vc", "clone", "eleven"):
        return voice
    tts = voice or pick_tts(o)
    return {"vc": "giống nhân vật gốc (Seed-VC)", "clone": "VieNeu bắt chước giọng gốc",
            "eleven": "ElevenLabs", "piper": "Piper (offline)"}.get(
        tts, "VieNeu (nam/nữ luân phiên theo người nói)" if vieneu_default()
        else "Microsoft Edge — bật VieNeu ở menu 5 để dùng VieNeu")


def build_args(src: str, d: Path, o: dict, extra: list[str] = ()) -> list[str]:
    voice = o.get("voice") or ""
    if voice in ("vc", "clone", "eleven"):        # chọn trong thư viện giọng nhưng là 1 cách đọc riêng
        o = dict(o, tts=voice, tts_manual=True)
        voice = ""
    elif voice:
        o = dict(o, tts="edge", tts_manual=True)  # giọng thư viện: không tự nâng lên Seed-VC
    args = [src, "--out", str(d), "--tts", pick_tts(o), *(["--voice", voice] if voice else []),
            "--orig-voice-vol", str(0.0 if o.get("mode") == "dub" else o.get("orig_vol", 0.12))]
    if o.get("ai") == "chatgpt":
        args += ["--ai", "chatgpt"]
    if o.get("single_speaker"):                  # 1 người nói: bỏ phân tích nhân vật, 1 giọng cho cả video
        args.append("--single-speaker")
    if o.get("video_kind") == "meme":             # video meme / toàn chữ: lời từ chữ trên hình, in đè đúng chỗ
        args.append("--meme")
    elif o.get("text_from") in ("speech", "screen"):   # lấy lời từ giọng nói / chữ trên video (mặc định tự chọn)
        args += ["--text-from", o["text_from"]]
    if o.get("mode") == "subs":                  # chỉ phụ đề: không lồng tiếng, luôn in phụ đề
        args.append("--subs-only")
    if o.get("burn_subs", True) or o.get("mode") == "subs":
        args.append("--burn-subs")
    if not o.get("review", True):
        args.append("--no-review")
    if not o.get("sync", True):
        args.append("--no-sync")
    if o.get("cookies"):
        args += ["--cookies-from-browser", o["cookies"]]
    if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size:
        args += ["--cookies", str(COOKIES_FILE)]
    if (d / "glossary.json").exists():
        args += ["--glossary", str(d / "glossary.json")]
    return args + list(extra)


@router.get("/api/jobs")
def list_jobs():
    jobs = [job_summary(d) for d in JOBS.iterdir() if d.is_dir() and (d / "state.json").exists()]
    return sorted(jobs, key=lambda j: j["created"], reverse=True)


@router.post("/api/jobs")
async def create_job(file: UploadFile | None = File(None), url: str = Form(""), options: str = Form("{}")):
    o = json.loads(options or "{}")
    if not file and not url.strip():
        raise HTTPException(400, "Chọn file video hoặc dán link")
    if not file:                                   # dán cả đoạn chia sẻ Douyin ("复制打开抖音… https://v.douyin.com/…") → lấy link
        url = douyin.find_url(url)
    name = Path(file.filename).stem if file else re.sub(r"^https?://(www\.)?", "", url.strip())[:60]
    d = new_job_dir(name)
    job_id = d.name
    if file:
        src = d / ("source" + (Path(file.filename).suffix or ".mp4"))
        with open(src, "wb") as f:
            while chunk := await file.read(1 << 20):
                f.write(chunk)
        src_str = str(src)
    else:
        src_str = url.strip()
    task = start_new_job(d, name, src_str, o, is_file=bool(file))
    return {"id": job_id, "task": task.id}


def new_job_dir(name: str) -> Path:
    d = JOBS / f"{slug(name)}-{uuid.uuid4().hex[:4]}"
    d.mkdir(parents=True)
    return d


def write_ai_style(d: Path, o: dict):
    """Văn phong + ghi chú cho AI của dự án → jobs/<id>/ai_style.json (pipeline đọc khi dựng prompt)."""
    if "style" in o or "notes" in o:
        cur = read_json(d / "ai_style.json", {}) or {}
        cur.update({k: o[k] for k in ("style", "notes") if k in o})
        write_json(d / "ai_style.json", cur)


def start_new_job(d: Path, name: str, src_str: str, o: dict, is_file: bool, extra: list[str] = (),
                  run: bool = True) -> "Task | None":
    write_ai_style(d, o)
    gl = {k.strip(): v.strip() for line in (o.get("glossary") or "").splitlines() if "=" in line
          for k, v in [line.split("=", 1)]}
    if gl:
        write_json(d / "glossary.json", gl)
    write_json(d / "state.json", {"name": name, "created": time.time(), "source": src_str, "options": o,
                                  "status": "queued" if run else "idle",
                                  "duration": ffprobe_duration(Path(src_str)) if is_file else None})
    if not run:
        return None
    task = Task("job", name, d.name)
    start_thread(run_pipeline, task, build_args(src_str, d, o, extra))
    return task


@router.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return job_summary(job_dir(job_id))


@router.post("/api/jobs/{job_id}/run")
def rerun_job(job_id: str, body: dict | None = None):
    """Chạy tiếp / chạy lại. mode: continue (bỏ qua bước đã xong) | rebuild (sau khi sửa lời) | voices."""
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dự án này đang chạy")
    body = body or {}
    if body.get("mode") == "steps":                     # chạy đúng các bước chỉ định (giống /buoc trên Telegram)
        steps = [x for x in body.get("steps", []) if x in NAME_TAG]
        if not steps:
            raise HTTPException(400, "Chưa chọn bước nào")
        task = rerun(d, "custom", body.get("options", {}), extra=["--steps", ",".join(steps), "--force"])
        return {"task": task.id}
    task = rerun(d, body.get("mode", "continue"), body.get("options", {}))
    return {"task": task.id}


def rerun(d: Path, mode: str = "continue", options: dict | None = None, extra: list[str] = ()) -> "Task":
    """mode: continue | rebuild | voices | restart | custom (dùng `extra`, vd ['--steps', 'tts,sync', '--force'])."""
    st = read_json(d / "state.json", {})
    o = {**st.get("options", {}), **(options or {})}
    save_job_state(d, options=o, error="")
    write_ai_style(d, options or {})
    src = str(d / "input.mp4") if (d / "input.mp4").exists() else st.get("source", "")
    if src == str(d / "input.mp4") and str(st.get("source", "")).startswith(("http://", "https://")):
        from douyin_dub.pipeline.util import video_ok
        if not video_ok(d / "input.mp4"):          # video tải dở / hỏng → tải lại từ link gốc
            (d / "input.mp4").unlink(missing_ok=True)
            src = st["source"]
    extra = {"rebuild": ["--rebuild"], "voices": ["--only", "voices", "--force"],
             "restart": ["--force"]}.get(mode, list(extra))
    task = Task("job", st.get("name", d.name), d.name)
    start_thread(run_pipeline, task, build_args(src, d, o, extra))
    if mode == "rebuild":
        save_job_state(d, edited=0)
    return task


@router.post("/api/jobs/{job_id}/stop")
def stop_job(job_id: str):
    t = active_task(job_id)
    if t:
        t.status = "stopped"
        _kill(t.proc)
        t.ended = time.time()
    return {"ok": True}


@router.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dừng dự án trước khi xoá")
    shutil.rmtree(d)
    return {"ok": True}


@router.get("/api/jobs/{job_id}/log/download")
def job_log_download(job_id: str):
    f = job_dir(job_id) / "run.log"
    if not f.exists():
        raise HTTPException(404, "Chưa có nhật ký")
    return FileResponse(f, filename=f"{job_id}-run.log", media_type="text/plain; charset=utf-8")


@router.get("/api/jobs/{job_id}/log")
def job_log(job_id: str, lines: int = 3000):
    d = job_dir(job_id)
    f = d / "run.log"
    if not f.exists():
        return {"text": ""}
    text = f.read_text(encoding="utf-8", errors="replace").splitlines()
    cmd = re.compile(r"^(\d\d:\d\d:\d\d )?\s*\$ ")              # bỏ dòng lệnh nội bộ cho dễ đọc
    return {"text": "\n".join(l for l in text[-lines:] if not cmd.match(l))}


@router.get("/api/jobs/{job_id}/segments")
def get_segments(job_id: str):
    d = job_dir(job_id)
    segs = read_json(d / "segments.vi.json") or read_json(d / "segments.zh.json") or []
    man = read_json(d / "tts/manifest.json", [])
    by_seg: dict[int, list] = {}
    for m in man:
        by_seg.setdefault(m["id"], []).append(m)
    names = (read_json(d / "speakers.json", {}) or {}).get("names", {})
    out = []
    for s in segs:
        parts = by_seg.get(s["id"], [])
        status = "none"
        if parts:
            sts = [p.get("status") or ("ok" if p.get("fill", 1) >= 0.7 and p.get("overflow", 0) <= 0.2 else "review")
                   for p in parts]
            status = "ok" if all(x == "ok" for x in sts) else "review"
        if s.get("check"):                         # phụ đề không khớp tiếng nói → cần bạn xem
            status = "review"
        out.append({"check": s.get("check", ""), "check_kind": s.get("check_kind", ""),
                    "zh_screen": s.get("zh_screen", ""), "zh_fix": s.get("zh_fix", ""), "restored": bool(s.get("restored")),
                    "ocr": s.get("ocr", ""),
                    "id": s["id"], "start": s["start"], "end": s["end"], "spk": s.get("spk", 0),
                    "speaker": names.get(str(s.get("spk", 0)), ""), "zh": s["zh"], "vi": s.get("vi", ""),
                    "draft": s.get("vi_draft", ""), "sync": status,
                    "parts": [{"start": p["start"], "target": p.get("target"), "speech": p.get("speech"),
                               "fill": p.get("fill"), "overflow": p.get("overflow"), "wav": p.get("wav"),
                               "status": p.get("status")} for p in parts]})
    return out


@router.put("/api/jobs/{job_id}/segments")
def save_segments(job_id: str, edits: dict):
    """edits = {"<id>": "câu tiếng Việt mới", ...}"""
    d = job_dir(job_id)
    f = d / "segments.vi.json"
    segs = read_json(f, [])
    by_id = {str(s["id"]): s for s in segs}
    n = 0
    for k, vi in edits.items():
        s = by_id.get(str(k))
        vi = (vi or "").strip()
        if s and vi and vi != s.get("vi"):
            s["vi"] = vi
            if s.get("check_kind") == "restored":         # câu thêm lại: bạn đã gõ bản dịch → hết Cần xem
                s.pop("check", None)
                s.pop("check_kind", None)
            n += 1
    write_json(f, segs)
    st = read_json(d / "state.json", {})
    save_job_state(d, edited=st.get("edited", 0) + n)
    return {"saved": n}


RESTORED_NOTE = ("Câu thêm lại từ mục Chữ đã bỏ, chưa có bản dịch: gõ bản dịch, hoặc bấm Làm lại video để AI dịch")


@router.get("/api/jobs/{job_id}/dropped")
def get_dropped(job_id: str):
    """Chữ các lớp lọc đã bỏ (logo, biển hiệu, chữ lặp…), chưa thêm lại. k = vị trí trong dropped.json."""
    items = read_json(job_dir(job_id) / "dropped.json", []) or []
    return [{"k": k, **it} for k, it in enumerate(items) if not it.get("restored")]


@router.post("/api/jobs/{job_id}/dropped/{k}/restore")
def restore_dropped(job_id: str, k: int):
    """Đưa 1 dòng đã bỏ trở lại lời thoại (cả bản Trung và bản dịch, nếu đã dịch). Chưa có bản dịch: bạn gõ, hoặc
    lần Làm lại video tới AI dịch câu đó (pipeline: translate.fill_restored)."""
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dự án đang chạy, đợi xong rồi thêm lại")
    items = read_json(d / "dropped.json", []) or []
    if not 0 <= k < len(items) or items[k].get("restored"):
        raise HTTPException(404, "Không có dòng này")
    it = items[k]
    files = [f for f in (d / "segments.zh.json", d / "segments.vi.json") if f.exists()]
    if not files:
        raise HTTPException(409, "Dự án chưa có lời thoại")
    new_id = max((int(s["id"]) for f in files for s in (read_json(f, []) or [])), default=-1) + 1
    for f in files:
        segs = read_json(f, []) or []
        near = min(segs, key=lambda s: abs(s["start"] - it["start"]), default=None)
        seg = {"id": new_id, "start": it["start"], "end": it["end"], "spk": near.get("spk", 0) if near else 0,
               "zh": it["zh"], "from_screen": True, "restored": True,
               **({"band": True} if it.get("band") else {}),
               "clauses": [{"start": it["start"], "end": it["end"], "speech_end": it["end"], "zh": it["zh"]}]}
        if near and near.get("vspk") is not None:
            seg["vspk"] = near["vspk"]
        if f.name == "segments.vi.json":
            seg.update({"vi": "", "vi_parts": [], "vi_draft": "", "check": RESTORED_NOTE, "check_kind": "restored"})
        segs.append(seg)
        segs.sort(key=lambda s: (s["start"], s["end"]))
        write_json(f, segs)
    it["restored"] = True
    write_json(d / "dropped.json", items)
    return {"id": new_id}


def meme_job(d: Path) -> bool:
    src = read_json(d / "text_source.json", {}) or {}
    if src.get("dialogue"):                    # chọn meme nhưng là phim có phụ đề → vẫn có xưng hô theo nhân vật
        return False
    return bool(src.get("meme")
                or (read_json(d / "state.json", {}).get("options") or {}).get("video_kind") == "meme")


@router.get("/api/jobs/{job_id}/sheet")
def get_sheet(job_id: str):
    """Bộ quy ước dịch: nhân vật, xưng hô từng cặp, ai nói câu nào (khi máy không phân biệt được giọng)."""
    d = job_dir(job_id)
    sh = read_json(d / "sheet.json", {}) or {}
    segs = read_json(d / "segments.vi.json") or read_json(d / "segments.zh.json") or []
    roles = sh.get("lines") or {}
    lines = [{"id": s["id"], "start": s["start"], "zh": s["zh"], "vi": s.get("vi", ""), "spk": s.get("spk", 0),
              **({"vspk": s["vspk"]} if "vspk" in s else {}),
              **(roles.get(str(s["id"])) or {})} for s in segs if not s.get("overlay_text")]
    unknown = len(lines) >= 3 and not meme_job(d)
    return {"exists": (d / "sheet.json").exists(), "summary": sh.get("summary", ""), "tone": sh.get("tone", ""),
            "characters": sh.get("characters") or [], "speakers": sh.get("speakers") or [],
            "address": sh.get("address") or [], "lines": lines, "roles": bool(roles), "unknown": unknown}


@router.put("/api/jobs/{job_id}/sheet")
def save_sheet(job_id: str, body: dict):
    """Lưu bộ quy ước đã sửa. redo_roles = để AI đoán lại ai nói câu nào ở lần dịch tới."""
    d = job_dir(job_id)
    if active_task(job_id):
        raise HTTPException(409, "Dự án này đang chạy")
    f = d / "sheet.json"
    sh = read_json(f, {}) or {}
    if body.get("redo_roles"):
        for k in ("characters", "lines", "roles_tried"):
            sh.pop(k, None)
        sh["address"] = []
    else:
        if "characters" in body:
            sh["characters"] = [{"name": str(c.get("name", "")).strip(), "who": str(c.get("who", "")).strip()}
                                for c in body["characters"] if str(c.get("name", "")).strip()]
        if "lines" in body:
            sh["lines"] = {str(k): {"who": str(v.get("who", "")).strip(), "to": str(v.get("to") or "khán giả").strip()}
                           for k, v in body["lines"].items() if v and str(v.get("who", "")).strip()}
        if "address" in body:
            sh["address"] = [{"from": a.get("from"), "to": a.get("to"), "self": str(a.get("self", "")).strip(),
                              "other": str(a.get("other", "")).strip()} for a in body["address"]]
        have = {(str(a.get("from")), str(a.get("to"))) for a in sh.get("address", [])}
        for v in (sh.get("lines") or {}).values():          # cặp mới (đổi người nói) chưa có xưng hô → thêm dòng trống
            if (v["who"], v["to"]) not in have:
                sh.setdefault("address", []).append({"from": v["who"], "to": v["to"], "self": "", "other": ""})
                have.add((v["who"], v["to"]))
    write_json(f, sh)
    return {"ok": True}


@router.get("/api/jobs/{job_id}/speakers")
def get_speakers(job_id: str):
    d = job_dir(job_id)
    sp = read_json(d / "speakers.json", {"merge": {}, "voice": {}, "names": {}})
    idx = read_json(d / "voices/index.json", {})
    segs = [s for s in read_json(d / "segments.zh.json", []) if not s.get("overlay_text")]   # chữ trên hình: không ai nói
    counts: dict[int, int] = {}
    for s in segs:
        counts[s.get("spk", 0)] = counts.get(s.get("spk", 0), 0) + 1
    first = {}
    for s in read_json(d / "segments.vi.json", []):
        if s.get("vi") and s.get("spk", 0) not in first:
            first[s.get("spk", 0)] = s["vi"]
    return [{"spk": k, "name": sp.get("names", {}).get(str(k), ""), "lines": counts[k],
             "merged_into": sp.get("merge", {}).get(str(k)), "voice": sp.get("tts", {}).get(str(k), ""),
             "line": first.get(k, ""),
             "sample": (d / f"voices/spk{k}.wav").exists(), "seconds": (idx.get(str(k)) or {}).get("seconds")}
            for k in sorted(counts)]


@router.put("/api/jobs/{job_id}/speakers")
def save_speakers(job_id: str, body: dict):
    d = job_dir(job_id)
    sp = read_json(d / "speakers.json", {"merge": {}, "voice": {}, "names": {}})
    sp["names"] = {str(k): v for k, v in (body.get("names") or {}).items() if v}
    sp["merge"] = {str(k): int(v) for k, v in (body.get("merge") or {}).items() if v is not None and str(v) != str(k)}
    if "voices" in body:                          # giọng riêng từng người ("" = theo giọng chung của video)
        sp["tts"] = {str(k): v for k, v in (body.get("voices") or {}).items() if v}
    write_json(d / "speakers.json", sp)
    return {"ok": True}


ALLOWED = re.compile(r"^(input\.mp4|output\.mp4|thumb\.jpg|voices/spk\d+\.wav|tts/[\w\-]+\.wav)$")


@router.api_route("/api/jobs/{job_id}/file/{path:path}", methods=["GET", "HEAD"])
def job_file(job_id: str, path: str):
    d = job_dir(job_id)
    if not ALLOWED.match(path) or not (d / path).exists():
        raise HTTPException(404)
    return FileResponse(d / path)


@router.get("/api/jobs/{job_id}/download")
def download(job_id: str):
    d = job_dir(job_id)
    if not (d / "output.mp4").exists():
        raise HTTPException(404, "Chưa có video kết quả")
    name = read_json(d / "state.json", {}).get("name", job_id)
    return FileResponse(d / "output.mp4", filename=f"{slug(name)}-tieng-viet.mp4")


# ================================================================== tiến độ trực tiếp (SSE)
@router.get("/api/tasks/{task_id}")
def task_state(task_id: str):
    t = TASKS.get(task_id)
    if not t:
        raise HTTPException(404)
    return t.state()


@router.get("/api/tasks/{task_id}/events")
async def task_events(task_id: str, since: int = 0):
    t = TASKS.get(task_id)
    if not t:
        raise HTTPException(404)

    async def gen():
        i, last = since, None
        while True:
            st = t.state()
            new = t.lines[i:]
            if new:
                i = len(t.lines)
                yield f"event: log\ndata: {json.dumps(new, ensure_ascii=False)}\n\n"
            key = (st["status"], st["step"], len(st["done_steps"]), st["detail"], st["idle"] // 60, int(st["percent"]))
            if key != last:
                last = key
                yield f"event: state\ndata: {json.dumps(st, ensure_ascii=False)}\n\n"
            if st["status"] in ("done", "failed", "stopped") and i >= len(t.lines):
                yield "event: end\ndata: {}\n\n"
                return
            await asyncio.sleep(0.4)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.post("/api/tasks/{task_id}/stop")
def stop_task(task_id: str):
    t = TASKS.get(task_id)
    if t:
        t.status = "stopped"
        _kill(t.proc)
    return {"ok": True}
