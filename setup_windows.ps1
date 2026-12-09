# Douyin Dub - cai dat tren Windows (NVIDIA GPU). Khong can cai Python truoc, uv tu tai Python 3.11.
# File nay CHI dung ky tu ASCII de PowerShell doc dung o moi may.
# Thuong khong can goi truc tiep: DouyinDub.bat tu goi o lan chay dau.
# Tuy chon:  -WithSeedVC   (cai them Seed-VC, ~5GB)
#            -Cuda cu126   (driver NVIDIA cu)
#            -SkipModels   (khong tai san model)
#            -ToolsOnly    (chi cai ffmpeg + uv vao thu muc tools roi dung)
param(
    [string]$Cuda = "cu128",
    [switch]$WithSeedVC,
    [switch]$SkipModels,
    [switch]$ToolsOnly
)
Set-Location -LiteralPath $PSScriptRoot

# Moi thu (Python, thu vien, model) nam trong thu muc app\cache, khong dung o C
$cache = Join-Path $PSScriptRoot "cache"
$env:UV_CACHE_DIR          = Join-Path $cache "uv"
$env:UV_PYTHON_INSTALL_DIR = Join-Path $cache "python"
$env:HF_HOME               = Join-Path $cache "huggingface"
$env:MODELSCOPE_CACHE      = Join-Path $cache "modelscope"
$env:TORCH_HOME            = Join-Path $cache "torch"
$env:XDG_CACHE_HOME        = Join-Path $cache "misc"
$env:PIP_CACHE_DIR         = Join-Path $cache "pip"
$env:UV_PYTHON_PREFERENCE  = "only-managed"
$env:OLLAMA_MODELS         = Join-Path $cache "ollama"
New-Item -ItemType Directory -Force -Path $cache | Out-Null
# File tam cung nam trong app (TEMP mac dinh o o C -> day o C khi tai model)
$tmp = Join-Path $cache "tmp"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$env:TEMP = $tmp; $env:TMP = $tmp
# ffmpeg, uv, Ollama ban rieng cua app
$tools = Join-Path $PSScriptRoot "tools"
New-Item -ItemType Directory -Force -Path $tools | Out-Null

function Say($msg, $color = "Cyan") { Write-Host $msg -ForegroundColor $color }
function Fail($msg) { Write-Host ""; Write-Host $msg -ForegroundColor Red; exit 1 }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User") + ";" +
                "$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
function Prepend-Tools {
    $env:Path = "$tools\ffmpeg\bin;$tools\uv;$tools\uv\bin;$tools\ollama;" + $env:Path
}
function Get-File($url, $out) {
    $ProgressPreference = "SilentlyContinue"      # tat thanh tien do: Invoke-WebRequest nhanh hon nhieu
    Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing
}
function Install-Uv {
    if ((Test-Path "$tools\uv\uv.exe") -or (Test-Path "$tools\uv\bin\uv.exe")) { return }
    Say "  Tai uv vao $tools\uv ..." "DarkGray"
    $env:UV_INSTALL_DIR = "$tools\uv"; $env:UV_NO_MODIFY_PATH = "1"
    powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Host
}
function Install-Ffmpeg {
    if (Test-Path "$tools\ffmpeg\bin\ffmpeg.exe") { return }
    Say "  Tai ffmpeg vao $tools\ffmpeg (~100MB) ..." "DarkGray"
    $zip = Join-Path $tmp "ffmpeg.zip"; $x = Join-Path $tmp "ffmpeg_x"
    try { Get-File "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" $zip }
    catch { Get-File "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" $zip }
    if (Test-Path $x) { Remove-Item $x -Recurse -Force }
    Expand-Archive -LiteralPath $zip -DestinationPath $x -Force
    $inner = Get-ChildItem -LiteralPath $x -Directory | Select-Object -First 1
    if (Test-Path "$tools\ffmpeg") { Remove-Item "$tools\ffmpeg" -Recurse -Force }
    Move-Item -LiteralPath $inner.FullName -Destination "$tools\ffmpeg"
    Remove-Item $zip, $x -Recurse -Force -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------- 1. cong cu (cai vao thu muc tools, khong vao o C)
Say "[1/4] Kiem tra cong cu (uv, ffmpeg) trong $tools"
Refresh-Path
Install-Uv
Install-Ffmpeg
Prepend-Tools
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { Fail "Khong tai duoc uv. Kiem tra mang roi chay lai." }
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Fail "Khong tai duoc ffmpeg. Kiem tra mang roi chay lai." }
Say ("  uv:     " + (Get-Command uv).Source) "DarkGray"
Say ("  ffmpeg: " + (Get-Command ffmpeg).Source) "DarkGray"
if ($ToolsOnly) { exit 0 }
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Say "  Canh bao: khong thay driver NVIDIA (nvidia-smi). Van cai duoc nhung se chay CPU, rat cham." "Yellow"
}

# ---------------------------------------------------------------- 2. Python + thu vien
Say ""
Say "[2/4] Tao moi truong Python 3.11 (.venv)"
$venvOk = $false
if (Test-Path -LiteralPath ".venv\Scripts\python.exe") {
    & ".venv\Scripts\python.exe" -c "import sys" 2>$null
    $venvOk = ($LASTEXITCODE -eq 0)     # hong khi thu muc app bi chuyen di cho khac
}
if (-not $venvOk) {
    if (Test-Path -LiteralPath ".venv") { Remove-Item -LiteralPath ".venv" -Recurse -Force }
    uv venv .venv --python 3.11 | Out-Host
    if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) { Fail "Khong tao duoc .venv" }
}
$py = (Resolve-Path -LiteralPath ".venv\Scripts\python.exe").Path

Say ""
Say "[3/4] Cai PyTorch GPU ($Cuda) va thu vien (lan dau tai khoang 3GB)"
uv pip install --python "$py" torch torchaudio --index-url "https://download.pytorch.org/whl/$Cuda" | Out-Host
if ($LASTEXITCODE -ne 0) { Fail "Cai torch loi. Thu lai voi driver cu:  install.bat -Cuda cu126" }
uv pip install --python "$py" -r requirements.txt | Out-Host
if ($LASTEXITCODE -ne 0) { Fail "Cai thu vien loi (xem dong loi phia tren)." }

# ---------------------------------------------------------------- 3. Seed-VC (tuy chon)
if ($WithSeedVC) {
    Say ""
    Say "[+] Cai Seed-VC (moi truong rieng vi no can torch 2.4.0)"
    & "$py" -c "import installer, sys; [print(l) for l in installer.install_seedvc()]"
    if ($LASTEXITCODE -ne 0) { Say "  Cai Seed-VC loi. Cac phan khac van dung duoc." "Yellow" }
}

# ---------------------------------------------------------------- 4. cau hinh + model
if (-not (Test-Path -LiteralPath ".env")) { Copy-Item -LiteralPath ".env.example" -Destination ".env" }
Say ""
if (-not $SkipModels) {
    Say "[4/4] Tai san model (lan dau vai phut)"
    & "$py" download_models.py
} else {
    Say "[4/4] Bo qua tai model (se tu tai khi dich video dau tien, hoac bam Tai o muc Thanh phan)" "DarkGray"
}

# ---------------------------------------------------------------- 5. icon ngoai Desktop
try {
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Douyin Dub.lnk"))
    $lnk.TargetPath = Join-Path $PSScriptRoot "DouyinDub.bat"
    $lnk.WorkingDirectory = $PSScriptRoot
    $lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,115"
    $lnk.Save()
    Say ""
    Say "Da tao icon 'Douyin Dub' ngoai Desktop." "Green"
} catch {
    Say "  (Khong tao duoc icon Desktop. Mo bang DouyinDub.bat)" "DarkGray"
}

Say ""
Say "CAI XONG. Giao dien se mo tren trinh duyet. Vao muc Cai dat de dien API key." "Green"
exit 0
