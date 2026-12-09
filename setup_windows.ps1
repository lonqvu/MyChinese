# Douyin Dub - cai dat tren Windows (NVIDIA GPU). Khong can cai Python truoc, uv tu tai Python 3.11.
# File nay CHI dung ky tu ASCII de PowerShell doc dung o moi may.
# Thuong khong can goi truc tiep: DouyinDub.bat tu goi o lan chay dau.
# Tuy chon:  -WithSeedVC   (cai them Seed-VC, ~5GB)
#            -Cuda cu126   (driver NVIDIA cu)
#            -SkipModels   (khong tai san model)
param(
    [string]$Cuda = "cu128",
    [switch]$WithSeedVC,
    [switch]$SkipModels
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
New-Item -ItemType Directory -Force -Path $cache | Out-Null

function Say($msg, $color = "Cyan") { Write-Host $msg -ForegroundColor $color }
function Fail($msg) { Write-Host ""; Write-Host $msg -ForegroundColor Red; exit 1 }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User") + ";" +
                "$env:USERPROFILE\.local\bin;$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
function Ensure($cmd, $wingetId) {
    if (Get-Command $cmd -ErrorAction SilentlyContinue) { return }
    Say "  Dang cai $cmd ..." "DarkGray"
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        winget install -e --id $wingetId --silent --accept-source-agreements --accept-package-agreements | Out-Host
    }
    Refresh-Path
}

# ---------------------------------------------------------------- 1. cong cu he thong
Say "[1/4] Kiem tra cong cu (uv, ffmpeg)"
Refresh-Path
Ensure uv "astral-sh.uv"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say "  Cai uv bang trinh cai chinh thuc ..." "DarkGray"
    powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Host
    Refresh-Path
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { Fail "Khong cai duoc uv. Khoi dong lai may roi chay lai DouyinDub.bat." }
Ensure ffmpeg "Gyan.FFmpeg"
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Fail "Chua co ffmpeg. Mo PowerShell chay:  winget install Gyan.FFmpeg   roi chay lai DouyinDub.bat"
}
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
