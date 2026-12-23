"""Gọi AI: ChatGPT (Codex CLI), Claude Code, Claude / GPT API, Ollama — tự chuyển dự phòng khi hết hạn mức.
Kèm đọc JSON trong câu trả lời của AI."""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from douyin_dub import paths


def claude_cli() -> str | None:
    """Đường dẫn lệnh `claude` (Claude Code) nếu đã cài."""
    found = shutil.which("claude")
    if found:
        return found
    for cand in [Path.home() / ".local/bin/claude.exe", Path.home() / ".local/bin/claude"]:
        if cand.exists():
            return str(cand)
    return None


_CC_LEAN = {"ok": True}       # bản Claude Code cũ không hiểu các tuỳ chọn gọn nhẹ → tự tắt, gọi kiểu cũ


_CC_DIR = None


def _llm_claude_code(prompt: str, model: str | None = None) -> str:
    """Dịch bằng gói Claude Pro/Max qua Claude Code (`claude -p`), không cần API key.
    Tính vào hạn mức của gói (giới hạn theo 5 giờ và theo tuần).
    Gọi kiểu gọn nhẹ: không cấp công cụ (chỉ cần trả lời chữ), bỏ qua MCP, không lưu phiên, chạy trong
    thư mục trống (khỏi đọc CLAUDE.md / code của app) → khởi động nhanh hơn mỗi lần gọi."""
    global _CC_DIR
    if _CC_DIR is None:
        _CC_DIR = paths.ROOT / "cache" / "claude_empty"
        _CC_DIR.mkdir(parents=True, exist_ok=True)
    exe = claude_cli()
    if not exe:
        raise RuntimeError("Chưa cài Claude Code. Cài ở mục Thành phần rồi đăng nhập bằng tài khoản Claude.")
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)                      # có các biến này thì Claude Code dùng API (tính tiền) thay vì gói Pro
    cmd = [exe, "-p", "--output-format", "text"]
    model = model or os.getenv("LLM_MODEL")
    if model:
        cmd += ["--model", model]
    lean = ["--tools", "", "--strict-mcp-config", "--no-session-persistence"]

    def go(extra):
        return subprocess.run(cmd + extra, input=prompt, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=env, timeout=900, cwd=_CC_DIR)
    r = go(lean if _CC_LEAN["ok"] else [])
    if _CC_LEAN["ok"] and r.returncode != 0 and re.search(r"unknown option|unknown argument|unrecognized",
                                                          (r.stderr or "") + (r.stdout or ""), re.I):
        _CC_LEAN["ok"] = False
        print("  · Claude Code bản cũ: không dùng được chế độ gọn nhẹ → gọi kiểu thường", flush=True)
        r = go([])
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        msg = "\n".join(x for x in (r.stderr or "", out) if x).strip()[-800:]
        if re.search(r"/login|not logged in|invalid api key|please run", msg, re.I):
            raise RuntimeError(f"Claude Code chưa đăng nhập. Mở PowerShell, gõ: claude  rồi /login. Chi tiết: {msg}")
        if _claude_limit_error(msg):
            raise RuntimeError("Đã hết hạn mức Claude Code (có thể là giới hạn tuần).")
        raise RuntimeError(f"Claude Code lỗi: {msg}")
    return out


def codex_cli() -> str | None:
    """Lệnh `codex` (Codex CLI của OpenAI, đăng nhập bằng tài khoản ChatGPT — gói Go cũng dùng được)."""
    found = shutil.which("codex") or shutil.which("codex.cmd")
    if found:
        return found
    for cand in [Path(os.environ.get("APPDATA", "")) / "npm/codex.cmd", Path.home() / ".local/bin/codex"]:
        if cand.exists():
            return str(cand)
    return None


def _llm_codex(prompt: str) -> str:
    """Gọi ChatGPT qua Codex CLI (`codex exec`), không cần API key. Chỉ đọc, không cho sửa file."""
    exe = codex_cli()
    if not exe:
        raise RuntimeError("Chưa cài Codex CLI (mục Thành phần) — cần để dùng ChatGPT Go.")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out_f = Path(tmp) / "out.txt"
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--color", "never",
               "-o", str(out_f), "-"]
        if os.getenv("CODEX_MODEL"):
            cmd[2:2] = ["-m", os.environ["CODEX_MODEL"]]
        limit = int(os.getenv("CODEX_TIMEOUT") or "900")
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=limit, cwd=tmp)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"ChatGPT (Codex) không trả lời sau {max(limit // 60, 1)} phút") from None
        out = out_f.read_text(encoding="utf-8").strip() if out_f.exists() else ""
    if r.returncode != 0 or not out:
        msg = (r.stderr or r.stdout or "").strip()[-400:]
        if re.search(r"login|not logged|unauthori[sz]ed|401", msg, re.I):
            raise RuntimeError(f"Codex chưa đăng nhập ChatGPT. Mở PowerShell gõ: codex login. Chi tiết: {msg}")
        if re.search(r"usage limit|rate limit|limit reached|\b429\b|you['’]?ve hit", msg, re.I):
            raise RuntimeError("Hết hạn mức ChatGPT/Codex lúc này.")
        raise RuntimeError(f"Codex lỗi: {msg}")
    return out


def _call(provider: str, prompt: str) -> str:
    if provider == "codex":
        return _llm_codex(prompt)
    if provider == "claude_code":
        return _llm_claude_code(prompt)
    if provider == "ollama":
        import requests
        r = requests.post(os.getenv("OLLAMA_URL", "http://localhost:11434") + "/api/chat", timeout=600, json={
            "model": os.getenv("OLLAMA_MODEL", "qwen2.5:14b"), "stream": False,
            "options": {"temperature": 0.3, "num_ctx": 16384},
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["message"]["content"]
    if provider == "openai":
        from openai import OpenAI
        r = OpenAI().chat.completions.create(
            model=os.getenv("LLM_MODEL", "gpt-5.5"),
            messages=[{"role": "user", "content": prompt}])
        return r.choices[0].message.content
    import anthropic
    r = anthropic.Anthropic().messages.create(
        model=os.getenv("LLM_MODEL", "claude-sonnet-5-5"), max_tokens=8000,
        messages=[{"role": "user", "content": prompt}])
    return r.content[0].text


def _claude_limit_error(message: str) -> bool:
    """Nhận diện cả thông báo giới hạn tuần của Claude Code và các biến thể rate limit."""
    return bool(re.search(
        r"usage limit|rate limit|limit reached|weekly.{0,40}limit|limit.{0,40}weekly|"
        r"you['’]?ve hit.{0,40}limit|limit.{0,80}resets?\s+(?:at|in|on)\b|hết hạn mức|giới hạn tuần|"
        r"đã hết.{0,20}hạn mức",
        message, re.I))


def _codex_limit_error(message: str) -> bool:
    return bool(re.search(r"hết hạn mức chatgpt|usage limit|rate limit|limit reached|\b429\b|you['’]?ve hit", message, re.I))


def _codex_after_claude_limit(prompt: str) -> str:
    print("  ! Claude Code hết hạn mức — chuyển yêu cầu này sang Codex/ChatGPT.", flush=True)
    try:
        return _logged_call("codex", prompt)
    except Exception as fallback_error:  # noqa: BLE001
        raise RuntimeError(
            f"Claude Code đã hết hạn mức; chuyển sang ChatGPT/Codex nhưng cũng thất bại: {fallback_error}"
        ) from fallback_error


def llm(prompt: str, kind: str = "main") -> str:
    """kind="main": việc quan trọng (thuật ngữ, dịch, soát, đồng bộ) → LLM_PROVIDER (mặc định codex = ChatGPT).
    kind="light": việc phụ (tiêu đề, mô tả, hashtag, chấm điểm) → LLM_LIGHT_PROVIDER (trống = dùng AI chính),
    kind="fast": việc đơn giản → AI chính nhưng model nhanh (LLM_FAST_MODEL, chỉ áp dụng cho Claude Code).
    lỗi hoặc hết hạn mức thì tự chuyển nhà cung cấp dự phòng nếu có."""
    main = os.getenv("LLM_PROVIDER", "anthropic")
    fast_model = os.getenv("LLM_FAST_MODEL", "")   # vd haiku: viết lại câu cho vừa thời gian nhanh hơn (mặc định tắt)
    if kind == "fast" and main == "claude_code" and fast_model:
        try:
            return _logged_call(main, prompt, model=fast_model)
        except Exception as e:  # noqa: BLE001
            if _claude_limit_error(str(e)):
                return _codex_after_claude_limit(prompt)
            print(f"  ! Model nhanh ({fast_model}) lỗi: {str(e)[:160]} — dùng model thường", flush=True)
    light = os.getenv("LLM_LIGHT_PROVIDER", "")
    if kind == "light" and light and light != main:
        try:
            return _logged_call(light, prompt)
        except Exception as e:  # noqa: BLE001
            print(f"  ! AI phụ ({light}) lỗi: {e} — chuyển sang AI chính ({main})", flush=True)
    try:
        return _logged_call(main, prompt)
    except Exception as e:  # noqa: BLE001
        if main == "claude_code" and _claude_limit_error(str(e)):
            return _codex_after_claude_limit(prompt)
        if main == "codex" and _codex_limit_error(str(e)) and claude_cli() and os.getenv("LLM_FALLBACK", "1") != "0":
            print("  ! ChatGPT hết hạn mức — chuyển yêu cầu này sang Claude Code.", flush=True)
            return _logged_call("claude_code", prompt)
        raise


def _logged_call(provider: str, prompt: str, model: str | None = None) -> str:
    """Ghi nhật ký mỗi lần gọi AI: nhà cung cấp, độ dài, thời gian — để biết bước nào chậm / lỗi vì AI."""
    t0 = time.time()
    try:
        out = _llm_claude_code(prompt, model) if model and provider == "claude_code" else _call(provider, prompt)
    except Exception as e:
        print(f"  · AI {provider}: LỖI sau {time.time() - t0:.0f}s — {type(e).__name__}: {str(e)[:300]}", flush=True)
        raise
    print(f"  · AI {provider}{'/' + model if model else ''}: gửi {len(prompt)} ký tự, nhận {len(out)} ký tự, {time.time() - t0:.0f}s", flush=True)
    return out


def _json_values(text: str) -> list:
    """Mọi giá trị JSON (mảng / object) nằm trong câu trả lời của AI, theo thứ tự.
    AI hay viết thêm lời giải thích, khối ```json, hoặc trả 2 mảng liền nhau → không lấy "từ [ đầu tới ] cuối"
    (gộp cả phần thừa → JSONDecodeError "Extra data") mà đọc từng giá trị trọn vẹn một."""
    dec, out, i = json.JSONDecoder(), [], 0
    while True:
        m = re.compile(r"[\[{]").search(text, i)
        if not m:
            return out
        try:
            val, end = dec.raw_decode(text, m.start())
        except ValueError:
            i = m.start() + 1                     # dấu [ / { nằm trong lời giải thích → dò tiếp
            continue
        out.append(val)
        i = end


def parse_json_array(text: str) -> list:
    """Mảng JSON trong câu trả lời. Nhiều mảng (vd AI trả bản dịch rồi trả thêm bản sửa) → nối lại theo thứ tự,
    mục sau cùng id ghi đè mục trước khi gom. Object bọc mảng ({"items": [...]}) cũng nhận."""
    vals = _json_values(text)
    lists = [v for v in vals if isinstance(v, list)]
    lists += [x for v in vals if isinstance(v, dict) for x in v.values() if isinstance(x, list)] if not lists else []
    rows = [x for lst in lists for x in lst if isinstance(x, dict)]
    if rows or any(isinstance(v, list) for v in vals):
        return rows
    raise ValueError("AI không trả mảng JSON:\n" + text[:500])


def parse_json_object(text: str) -> dict:
    objs = [v for v in _json_values(text) if isinstance(v, dict)]
    if not objs:
        raise ValueError("AI không trả object JSON:\n" + text[:500])
    return max(objs, key=lambda o: len(json.dumps(o, ensure_ascii=False)))   # object chính = object lớn nhất


def ask_json_array(prompt: str, kind: str = "main") -> list:
    """Gọi AI, lấy mảng JSON; trả sai định dạng → hỏi lại 1 lần, nhắc chỉ trả đúng 1 mảng JSON."""
    text = llm(prompt, kind=kind)
    try:
        return parse_json_array(text)
    except ValueError:
        print("  ! AI trả sai định dạng JSON → hỏi lại 1 lần", flush=True)
    return parse_json_array(llm(prompt + "\n\nQUAN TRỌNG: chỉ trả về ĐÚNG 1 mảng JSON hợp lệ, "
                                         "không giải thích, không markdown.", kind=kind))
