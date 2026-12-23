"""API hệ thống: tình trạng máy (GPU, ổ đĩa, AI đã sẵn sàng chưa), cài thành phần, kết nối Telegram."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from douyin_dub import addons as ins
from douyin_dub import notify
from douyin_dub import paths
from douyin_dub.ai import prompts as ps
from douyin_dub.sources import watcher
from douyin_dub.web.common import COOKIES_FILE, env_values, read_json, save_env
from douyin_dub.web.tasks import run_generator, start_thread, Task, TASKS
from douyin_dub.web.watch import watch_notify, watch_start_job


router = APIRouter()


def addons_state() -> dict:
    return {"seedvc": ins.seedvc_installed(), "vieneu": ins.vieneu_installed(),
            "eleven": bool(env_values().get("ELEVENLABS_API_KEY"))}


# ================================================================== trạng thái máy + thành phần
_GPU = {"checked": 0, "info": None}


def _gpu_probe():
    """nvidia-smi (nhanh, ~0.2s) để hiện tên GPU; rồi kiểm tra torch có dùng được CUDA không
    (chậm vì phải nạp torch → chỉ chạy ngầm, không bao giờ làm chậm trang)."""
    info = None
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            if out:
                name, mem = [x.strip() for x in out[0].rsplit(",", 1)]
                info = {"name": name, "vram": round(float(mem) / 1024, 1), "torch_cuda": None}
        except Exception:  # noqa: BLE001
            pass
    _GPU["info"], _GPU["checked"] = info, time.time()
    code = ("import json,torch\nif torch.cuda.is_available():\n p=torch.cuda.get_device_properties(0)\n"
            " print(json.dumps({'name':p.name,'vram':round(p.total_memory/1024**3,1)}))\nelse:\n print('null')")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120).stdout.strip()
        t = json.loads(out.splitlines()[-1]) if out else None
    except Exception:  # noqa: BLE001
        t = None
    if t:
        _GPU["info"] = {**t, "torch_cuda": True}
    elif info:
        _GPU["info"] = {**info, "torch_cuda": False}     # có card nhưng torch bản CPU → cần cài lại torch CUDA
    _GPU["checked"] = time.time()


def gpu_info():
    return _GPU["info"]


_OLLAMA = {"state": (False, []), "checked": 0}


CC_FILE = paths.ROOT / "cache" / "claude_code_state.json"


def _cc_check():
    """Kiểm tra Claude Code 1 lần (tối đa 60s), lưu kết quả ra file để lần mở app sau hiện ngay."""
    if _CC.get("running"):
        return
    _CC["running"], _CC["started"] = True, time.time()
    try:
        _CC["state"], _CC["checked"] = ins.claude_code_ready(), time.time()
        try:
            CC_FILE.parent.mkdir(exist_ok=True)
            CC_FILE.write_text(json.dumps({"ok": _CC["state"][0], "hint": _CC["state"][1], "at": _CC["checked"]}), encoding="utf-8")
        except OSError:
            pass
    except Exception as err:  # noqa: BLE001
        _CC["state"], _CC["checked"] = (False, f"Không kiểm tra được Claude Code: {err}"), time.time()
    finally:
        _CC["running"] = False


def _cc_loop():
    """Luồng riêng cho Claude Code (không chờ kiểm tra GPU): chạy ngay khi mở app, rồi định kỳ
    (thành công: 30 phút/lần, lỗi: 2 phút/lần)."""
    saved = read_json(CC_FILE, None)
    if saved and time.time() - saved.get("at", 0) < 86400:          # kết quả trong 24h → hiện ngay
        _CC["state"], _CC["checked"] = (bool(saved.get("ok")), saved.get("hint", "")), saved["at"]
    while True:
        try:
            e = env_values()
            if (e.get("LLM_PROVIDER") or "") == "claude_code" and ins.claude_code_path():
                ttl = 1800 if _CC["state"][0] else 120
                if time.time() - _CC["checked"] > ttl or not _CC.get("verified"):
                    _cc_check()
                    _CC["verified"] = True
            if (e.get("LLM_PROVIDER") or "") == "codex" and ins.codex_path():
                # mỗi lần kiểm tra là 1 lượt gọi ChatGPT thật → thưa thôi: ổn thì 6 giờ/lần, lỗi thì 5 phút/lần
                if time.time() - _CX["checked"] > (6 * 3600 if _CX["state"][0] else 300):
                    check_codex()
        except Exception as err:  # noqa: BLE001
            print(f"[claude-check] {err}")
        time.sleep(10)


def _probe_loop():
    """Luồng nền: cập nhật GPU (30 phút/lần), Ollama (20 giây/lần).
    /api/status chỉ đọc kết quả đã lưu nên luôn trả về ngay."""
    last_gpu = 0
    while True:
        now = time.time()
        try:
            if now - last_gpu > 1800:
                last_gpu = now
                _gpu_probe()
            _OLLAMA["state"], _OLLAMA["checked"] = ins.ollama_status(), time.time()
        except Exception as err:  # noqa: BLE001
            print(f"[probe] {err}")
        time.sleep(20)


def _migrate_llm_chatgpt():
    """Chuyển 1 lần: dịch + soát + đồng bộ + tiêu đề đều dùng ChatGPT (Codex CLI, gói ChatGPT, không cần API key).
    Sau lần này, bạn đổi lại trong Cài đặt thì app giữ nguyên lựa chọn của bạn."""
    e = env_values()
    if e.get("LLM_CHATGPT_DEFAULT"):
        return
    old = e.get("LLM_PROVIDER") or "anthropic"
    e.update(LLM_PROVIDER="codex", LLM_LIGHT_PROVIDER="", LLM_CHATGPT_DEFAULT="1")
    save_env(e)
    print(f"Đã chuyển AI dịch / soát sang ChatGPT (Codex) — trước đây: {old}. Đổi lại ở Cài đặt nếu muốn.")


def start_background_checks():
    from douyin_dub import paths
    try:
        _migrate_llm_chatgpt()
    except OSError as err:
        print(f"[llm] không ghi được .env: {err}")
    n = paths.clean_tmp()
    if n:
        print(f"Đã dọn {n} file tạm cũ trong {paths.TMP}")
    threading.Thread(target=_probe_loop, daemon=True, name="probe").start()
    threading.Thread(target=_cc_loop, daemon=True, name="claude-check").start()
    watcher.start_loop(watch_start_job, COOKIES_FILE, watch_notify)


def disks() -> list[dict]:
    """Dung lượng trống của ổ chứa app và ổ C (Windows) — báo sớm trước khi đầy."""
    from douyin_dub import paths
    out, seen = [], set()
    for label, p in [("app", paths.ROOT), ("system", Path(os.environ.get("SystemDrive", "C:") + "\\") if os.name == "nt" else None)]:
        if p is None:
            continue
        try:
            u = shutil.disk_usage(p)
        except OSError:
            continue
        drive = (p.drive or str(p))
        if drive in seen:
            continue
        seen.add(drive)
        out.append({"which": label, "drive": drive, "free_gb": round(u.free / 2**30, 1),
                    "low": u.free < 5 * 2**30})
    return out


_CC = {"checked": 0, "state": (False, "")}


_CX = {"checked": 0, "state": (False, ""), "running": False}    # ChatGPT qua Codex CLI


def check_codex(wait: bool = False):
    """Thử gọi ChatGPT qua Codex 1 lần (có thể mất tới 3 phút) — chạy nền, /api/status chỉ đọc kết quả.
    wait=True (bấm Kiểm tra): đang có lượt kiểm tra khác chạy → chờ lấy kết quả của lượt đó."""
    if _CX["running"]:
        t0 = time.time()
        while wait and _CX["running"] and time.time() - t0 < 200:
            time.sleep(0.5)
        return
    _CX["running"] = True
    try:
        _CX["state"] = ins.codex_ready()
    except Exception as err:  # noqa: BLE001
        _CX["state"] = (False, f"Không kiểm tra được Codex: {err}")
    finally:
        _CX["checked"], _CX["running"] = time.time(), False


def llm_state(e: dict, fresh: bool = False) -> dict:
    prov = e.get("LLM_PROVIDER") or "anthropic"
    if prov == "codex":
        if not ins.codex_path():
            return {"provider": prov, "ready": False, "hint": "Cài Codex CLI ở mục Thành phần, rồi gõ codex login"}
        if fresh:
            check_codex(wait=True)
        if not _CX["checked"]:
            return {"provider": prov, "ready": False, "checking": True, "hint": "Đang kiểm tra ChatGPT (Codex)…"}
        ok, hint = _CX["state"]
        return {"provider": prov, "ready": ok, "hint": hint, "rechecking": _CX["running"]}
    if prov == "claude_code":
        if not ins.claude_code_path():
            return {"provider": prov, "ready": False, "hint": "Cài Claude Code ở mục Thành phần"}
        if fresh:                                    # bấm "Kiểm tra lại" → kiểm tra thật ngay
            _cc_check()
        if not _CC["checked"]:                       # chưa có kết quả nào (lần đầu mở app)
            waited = int(time.time() - _CC.get("started", time.time()))
            return {"provider": prov, "ready": False, "checking": True, "waited": waited,
                    "hint": "Đang kiểm tra Claude Code…"}
        ok, hint = _CC["state"]                      # kết quả gần nhất (luồng nền tự kiểm tra lại)
        return {"provider": prov, "ready": ok, "hint": hint, "rechecking": bool(_CC.get("running"))}
    if prov == "ollama":
        ok, models = ins.ollama_status() if fresh else _OLLAMA["state"]
        want = e.get("OLLAMA_MODEL") or "qwen2.5:14b"
        ready = ok and want in models
        hint = "" if ready else ("Mở ứng dụng Ollama" if not ok else f"Tải model {want} ở mục Thành phần")
        return {"provider": prov, "ready": ready, "hint": hint}
    key = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}.get(prov, "")
    ready = bool(e.get(key))
    return {"provider": prov, "ready": ready, "hint": "" if ready else "Thêm API key trong Cài đặt"}


@router.get("/api/status")
def status():
    e = env_values()
    ok, models = _OLLAMA["state"]
    return {
        "gpu": gpu_info(), "ffmpeg": bool(shutil.which("ffmpeg")), "llm": llm_state(e),
        "eleven": bool(e.get("ELEVENLABS_API_KEY")),
        "addons": {"seedvc": ins.seedvc_installed(), "vieneu": ins.vieneu_installed(),
                   "claude_code": bool(ins.claude_code_path()), "codex": bool(ins.codex_path()),
                   "ollama": ok, "ollama_models": models},
        "running": [t.state() for t in TASKS.values() if t.status in ("queued", "running")],
        "styles": {k: v["name"] for k, v in ps.styles().items()},
        "disks": disks(),
    }


ADDONS = {
    "models": ("Tải sẵn model cơ bản", lambda b: ins.download_models()),
    "seedvc": ("Cài Seed-VC", lambda b: ins.install_seedvc()),
    "vieneu": ("Cài VieNeu", lambda b: ins.install_vieneu()),
    "ollama": ("Cài Ollama", lambda b: ins.install_ollama()),
    "ollama_model": ("Tải model dịch", lambda b: ins.pull_ollama_model(b.get("model") or "qwen2.5:14b")),
    "ytdlp": ("Cập nhật trình tải video", lambda b: ins.update_ytdlp()),
    "claude_code": ("Cài Claude Code", lambda b: ins.install_claude_code()),
    "codex": ("Cài Codex CLI (ChatGPT)", lambda b: ins.install_codex()),
    "check": ("Kiểm tra máy", lambda b: ins.check_env()),
}


@router.post("/api/addons/{name}")
def install_addon(name: str, body: dict | None = None):
    if name not in ADDONS:
        raise HTTPException(404)
    running = [t for t in TASKS.values() if t.kind == "install" and t.title == ADDONS[name][0] and t.status == "running"]
    if running:
        return {"task": running[0].id}
    title, fn = ADDONS[name]
    task = Task("install", title)
    start_thread(run_generator, task, fn(body or {}))
    return {"task": task.id}


@router.post("/api/llm/light-check")
def llm_light_check():
    prov = env_values().get("LLM_LIGHT_PROVIDER", "")
    if prov != "codex":
        return {"ready": True, "hint": "Dùng chung AI chính."}
    ok, hint = ins.codex_ready()
    return {"ready": ok, "hint": hint}


@router.post("/api/llm/check")
def llm_check():
    return llm_state(env_values(), fresh=True)


# ================================================================== Telegram
def _tg(body: dict):
    e = env_values()
    token = (body.get("token") or "").strip() or e.get("TELEGRAM_BOT_TOKEN", "")
    proxy = (body.get("proxy") if body.get("proxy") is not None else e.get("TELEGRAM_PROXY", "")).strip() or None
    return e, token, proxy


@router.post("/api/telegram/connect")
def tg_connect(body: dict):
    """Kiểm tra token, lưu lại, rồi thử tìm chat_id (người dùng phải bấm Start với bot trước)."""
    e, token, proxy = _tg(body)
    try:
        me = notify.get_me(token, proxy)
        e["TELEGRAM_BOT_TOKEN"], e["TELEGRAM_PROXY"] = token, proxy or ""
        chat = notify.find_chat_id(token, proxy)
    except notify.TelegramError as err:
        return {"ok": False, "error": str(err)}
    if chat:
        e["TELEGRAM_CHAT_ID"] = chat["chat_id"]
    save_env(e)
    return {"ok": True, "bot": me.get("username"), "chat": chat or (
        {"chat_id": e["TELEGRAM_CHAT_ID"], "name": ""} if e.get("TELEGRAM_CHAT_ID") else None)}


@router.post("/api/telegram/test")
def tg_test(body: dict = None):
    e, token, proxy = _tg(body or {})
    chat = e.get("TELEGRAM_CHAT_ID", "")
    if not chat:
        return {"ok": False, "error": "Chưa có người nhận. Mở bot trên Telegram, bấm Start rồi bấm Kết nối."}
    try:
        notify.send_message(token, chat, "🔔 Douyin Dub đã kết nối. Bạn sẽ nhận tin ở đây khi video xử lý xong hoặc lỗi.", proxy)
    except notify.TelegramError as err:
        return {"ok": False, "error": str(err)}
    return {"ok": True}
