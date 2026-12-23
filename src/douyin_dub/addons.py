"""Thành phần tuỳ chọn, gọi từ mục "Thành phần" của giao diện. Mỗi hàm là generator trả log từng dòng.

Mọi việc cài THƯ VIỆN Python (Seed-VC, VieNeu, yt-dlp, kiểm tra, tải model) đều chuyển cho setup/manager.py,
để chỉ có MỘT nơi cài theo file khoá → không cài chồng làm hỏng nhau.
File này chỉ còn phần không phải thư viện Python: Claude Code, Codex CLI, Ollama.
"""
from douyin_dub import paths  # model + cache nằm trong thư mục app
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = paths.ROOT                       # thư mục gốc của app
MANAGER = HERE / "setup" / "manager.py"
IS_WIN = platform.system() == "Windows"
SEEDVC = HERE / "seed-vc"


def env_with_dotenv() -> dict:
    """Biến môi trường = hệ thống + giá trị MỚI NHẤT trong .env (để đổi key trong giao diện là có hiệu lực ngay)."""
    env = dict(paths.python_env(), PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    try:
        from dotenv import dotenv_values
        env.update({k: v for k, v in dotenv_values(HERE / ".env").items() if v is not None})
    except ImportError:
        pass
    return env


def run_stream(cmd: list, cwd=None):
    """Chạy lệnh, trả từng dòng output."""
    yield "$ " + " ".join(map(str, cmd))[:200]
    try:
        p = subprocess.Popen(list(map(str, cmd)), cwd=cwd or HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             env=env_with_dotenv(), text=True, encoding="utf-8", errors="replace", bufsize=1)
    except FileNotFoundError as e:
        yield f"❌ Không chạy được: {e}"
        return
    for line in p.stdout:
        yield line.rstrip()
    p.wait()
    yield "✅ Xong" if p.returncode == 0 else f"❌ Lỗi (mã {p.returncode})"


def manager(*args):
    """Chạy setup/manager.py (cùng Python đang chạy app) và trả log từng dòng."""
    yield from run_stream([sys.executable, MANAGER, *args])


def _install_state() -> dict:
    try:
        return json.loads((HERE / "cache" / "install.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ kiểm tra / model / yt-dlp
def check_env():
    yield from manager("check")


def download_models(with_seedvc=False):
    yield from manager("models", *(["--seedvc"] if with_seedvc else []))


def update_ytdlp():
    yield from manager("ytdlp")


# ------------------------------------------------------------------ Seed-VC (đổi giọng giống người gốc)
def seedvc_installed() -> bool:
    py = SEEDVC / (".venv/Scripts/python.exe" if IS_WIN else ".venv/bin/python")
    stamp = SEEDVC / ".venv" / "douyin_install.json"
    return py.exists() and (SEEDVC / "inference.py").exists() and stamp.exists()


def install_seedvc():
    """Cài / sửa trọn gói + chạy thử đổi giọng thật (giống mục Seed-VC trong menu DouyinDub.bat)."""
    yield from manager("seedvc")


# ------------------------------------------------------------------ VieNeu (clone giọng tiếng Việt)
def install_vieneu():
    yield from manager("vieneu", "on")


def vieneu_installed() -> bool:
    return bool(_install_state().get("vieneu"))


# ------------------------------------------------------------------ Ollama (dịch miễn phí bằng GPU)
def ollama_url() -> str:
    return env_with_dotenv().get("OLLAMA_URL") or "http://localhost:11434"


def ollama_status() -> tuple[bool, list[str]]:
    import requests
    # 127.0.0.1 thay cho localhost: trên Windows "localhost" thử IPv6 trước, Ollama không chạy thì treo ~2 giây
    url = ollama_url().replace("://localhost", "://127.0.0.1")
    try:
        tags = requests.get(url + "/api/tags", timeout=0.8).json()
        return True, [m["name"] for m in tags.get("models", [])]
    except Exception:
        return False, []


def install_ollama():
    """Windows: cài Ollama vào <app>/tools/ollama (không vào ổ C), model ở <app>/cache/ollama."""
    from douyin_dub import paths
    models_dir = HERE / "cache" / "ollama"
    models_dir.mkdir(parents=True, exist_ok=True)
    if not IS_WIN:
        yield "Tải và cài Ollama tại: https://ollama.com/download  (Linux: curl -fsSL https://ollama.com/install.sh | sh)"
        return
    subprocess.run(["setx", "OLLAMA_MODELS", str(models_dir)], capture_output=True)
    target = paths.TOOLS / "ollama"
    setup = paths.TMP / "OllamaSetup.exe"
    yield "Tải bộ cài Ollama…"
    import requests
    with requests.get("https://ollama.com/download/OllamaSetup.exe", stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(setup, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    yield f"Cài vào {target} (không dùng ổ C)…"
    subprocess.run([str(setup), f"/DIR={target}", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=False)
    setup.unlink(missing_ok=True)
    if (target / "ollama.exe").exists():
        yield f"✅ Ollama ở {target}, model lưu ở {models_dir}."
        yield "Nếu Ollama đang chạy từ trước: thoát hẳn (chuột phải con lạc đà ở khay hệ thống > Quit) rồi mở lại."
    else:
        yield "❌ Chưa cài được. Thử tải tay https://ollama.com/download rồi chạy:  OllamaSetup.exe /DIR=\"" + str(target) + "\""


def pull_ollama_model(model: str):
    import requests
    ok, _ = ollama_status()
    if not ok:
        yield "❌ Ollama chưa chạy. Cài/mở Ollama trước."
        return
    yield f"Tải model {model} (lần đầu vài GB) ..."
    last = ""
    with requests.post(ollama_url() + "/api/pull", json={"model": model, "stream": True}, stream=True, timeout=None) as r:
        for raw in r.iter_lines():
            if not raw:
                continue
            m = json.loads(raw)
            status = m.get("status", "")
            if m.get("total"):                                # chỉ báo khi % tăng thêm 5 để log không quá dài
                status += f" {int(m.get('completed', 0) / m['total'] * 20) * 5}%"
            if status != last:
                yield status
                last = status
            if m.get("error"):
                yield "❌ " + m["error"]
                return
    yield f"✅ Đã có model {model}. Vào tab Cài đặt chọn LLM = ollama, model = {model}."


# ------------------------------------------------------------------ Claude Code (dùng gói Claude Pro thay API key)
def claude_code_path():
    found = shutil.which("claude")
    if found:
        return found
    for cand in [Path.home() / ".local/bin/claude.exe", Path.home() / ".local/bin/claude"]:
        if cand.exists():
            return str(cand)
    return None


def install_claude_code():
    if claude_code_path():
        yield "Claude Code đã có sẵn."
    elif IS_WIN:
        yield from run_stream(["powershell", "-ExecutionPolicy", "Bypass", "-NoProfile", "-Command",
                               "irm https://claude.ai/install.ps1 | iex"])
    else:
        yield from run_stream(["bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"])
    yield ""
    yield "BƯỚC CUỐI (làm 1 lần): mở PowerShell, gõ  claude  rồi Enter,"
    yield "chọn đăng nhập bằng tài khoản Claude (gói Pro), làm theo hướng dẫn trên trình duyệt."
    yield "Đăng nhập xong gõ /exit để thoát, quay lại đây bấm Kiểm tra trong Cài đặt."


NET_BLOCKED = re.compile(r"unable to connect|timed out|ETIMEDOUT|ECONNRE|ENOTFOUND|getaddrinfo|network|supported-countries", re.I)
NOT_LOGGED = re.compile(r"/login|not logged in|log ?in to|invalid api key|please run|oauth|credential", re.I)


def claude_code_ready(timeout: int | None = None) -> tuple[bool, str]:
    """Thử gọi `claude -p` thật. Trả (ok, thông báo). Lỗi lạ thì trả nguyên văn để biết đúng nguyên nhân."""
    exe = claude_code_path()
    if not exe:
        return False, "Chưa cài Claude Code (mục Thành phần)"
    env = env_with_dotenv()                           # lấy cả HTTPS_PROXY trong .env (mạng chặn Anthropic)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)                              # có 2 biến này Claude Code sẽ bỏ qua gói Pro
    try:
        r = subprocess.run([exe, "-p", "--output-format", "text"], input="Reply with exactly: OK",
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                           timeout=timeout or int(os.environ.get("CLAUDE_CHECK_TIMEOUT", "60")))
    except subprocess.TimeoutExpired:
        return False, ("Claude Code không trả lời sau 1 phút. Mở PowerShell gõ  claude  xem nó có đang hỏi gì không "
                       "(đăng nhập, tin tưởng thư mục…), trả lời xong bấm Kiểm tra lại.")
    except Exception as e:
        return False, f"Không chạy được Claude Code ({exe}): {e}"
    out, err = (r.stdout or "").strip(), (r.stderr or "").strip()
    if r.returncode == 0 and out:
        return True, ""
    raw = (err or out or f"mã lỗi {r.returncode}").replace("\n", " ")[-300:]
    if re.search(r"git-?bash", raw, re.I):
        return False, "Claude Code trên Windows cần Git for Windows. Cài: winget install Git.Git, rồi mở lại app."
    if NET_BLOCKED.search(raw):
        return False, ("Máy không kết nối được tới Anthropic (mạng/nhà mạng chặn). Bật VPN (vd Cloudflare WARP 1.1.1.1) "
                       "rồi bấm Kiểm tra lại, hoặc thêm HTTPS_PROXY=http://host:port vào .env. Chi tiết: " + raw)
    if NOT_LOGGED.search(raw):
        return False, f"Claude Code chưa đăng nhập gói Claude. Mở PowerShell gõ claude, gõ /login, chọn tài khoản Claude (Pro). Chi tiết: {raw}"
    return False, f"Claude Code báo lỗi: {raw}"


# ------------------------------------------------------------------ Codex CLI (dùng gói ChatGPT, kể cả Go, thay API key)
def codex_path():
    found = shutil.which("codex") or shutil.which("codex.cmd")
    if found:
        return found
    for cand in [Path(os.environ.get("APPDATA", "")) / "npm/codex.cmd", Path.home() / ".local/bin/codex"]:
        if cand.exists():
            return str(cand)
    return None


def install_codex():
    if codex_path():
        yield "Codex CLI đã có sẵn."
    else:
        npm = shutil.which("npm") or shutil.which("npm.cmd")
        if not npm and IS_WIN:
            yield "Chưa có Node.js → cài Node.js LTS (cần cho Codex CLI)…"
            yield from run_stream(["winget", "install", "-e", "--id", "OpenJS.NodeJS.LTS",
                                   "--accept-source-agreements", "--accept-package-agreements"])
            npm = shutil.which("npm.cmd") or str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs/npm.cmd")
        if not npm:
            yield "❌ Cần Node.js (https://nodejs.org) để cài Codex CLI. Cài xong mở lại app rồi bấm Cài lại."
            return
        yield from run_stream([npm, "install", "-g", "@openai/codex"])
    yield ""
    yield "BƯỚC CUỐI (làm 1 lần): mở PowerShell, gõ  codex login  rồi Enter,"
    yield "chọn Sign in with ChatGPT, đăng nhập tài khoản ChatGPT (gói Go dùng được)."
    yield "Xong quay lại Cài đặt bấm Kiểm tra ở mục AI phụ."


def codex_ready() -> tuple[bool, str]:
    exe = codex_path()
    if not exe:
        return False, "Chưa cài Codex CLI (mục Thành phần)"
    import tempfile
    try:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "o.txt"
            model = env_with_dotenv().get("CODEX_MODEL") or ""
            r = subprocess.run([exe, "exec", *(["-m", model] if model else []), "--skip-git-repo-check",
                                "--sandbox", "read-only", "--color", "never",
                                "-o", str(out), "-"], input="Reply with exactly: OK", capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180, cwd=tmp)
            txt = out.read_text(encoding="utf-8").strip() if out.exists() else ""
    except subprocess.TimeoutExpired:
        return False, "Codex không trả lời sau 3 phút. Mở PowerShell gõ codex xem có hỏi gì không."
    except Exception as e:  # noqa: BLE001
        return False, f"Không chạy được Codex ({exe}): {e}"
    if r.returncode == 0 and txt:
        return True, ""
    raw = ((r.stderr or "") + (r.stdout or "")).replace("\n", " ")[-300:]
    if re.search(r"login|not logged|unauthori[sz]ed|401", raw, re.I):
        return False, f"Codex chưa đăng nhập. Mở PowerShell gõ: codex login. Chi tiết: {raw}"
    return False, f"Codex báo lỗi: {raw}"
