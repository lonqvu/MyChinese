# Douyin Dub - tai cong cu can co truoc khi cai thu vien: uv (trinh cai Python) va ffmpeg.
# Tat ca nam trong thu muc app\tools, khong dung o C. Lam lai bao nhieu lan cung duoc: co roi thi bo qua.
# Python va thu vien do setup\manager.py cai (theo file khoa trong setup\lock).
# File nay CHI dung ky tu ASCII de PowerShell doc dung o moi may.
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

$cache = Join-Path $root "cache"
$tmp = Join-Path $cache "tmp"
$tools = Join-Path $root "tools"
New-Item -ItemType Directory -Force -Path $cache, $tmp, $tools | Out-Null
$env:TEMP = $tmp; $env:TMP = $tmp      # TEMP mac dinh nam o o C

function Say($msg, $color = "Cyan") { Write-Host $msg -ForegroundColor $color }
function Get-File($url, $out) {
    $ProgressPreference = "SilentlyContinue"      # tat thanh tien do: Invoke-WebRequest nhanh hon nhieu
    for ($i = 1; $i -le 3; $i++) {
        try { Invoke-WebRequest -Uri $url -OutFile $out -UseBasicParsing; return }
        catch { if ($i -eq 3) { throw }; Say "  Loi mang, thu lai ($i/3)..." "Yellow"; Start-Sleep -Seconds 5 }
    }
}

Say "Kiem tra cong cu trong $tools"

# ---------------------------------------------------------------- uv
if (-not ((Test-Path "$tools\uv\uv.exe") -or (Test-Path "$tools\uv\bin\uv.exe"))) {
    Say "  Tai uv ..." "DarkGray"
    $env:UV_INSTALL_DIR = "$tools\uv"; $env:UV_NO_MODIFY_PATH = "1"
    powershell -ExecutionPolicy Bypass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex" | Out-Host
    if (-not ((Test-Path "$tools\uv\uv.exe") -or (Test-Path "$tools\uv\bin\uv.exe"))) {
        Write-Host "Khong tai duoc uv. Kiem tra mang (hoac bat VPN) roi chay lai." -ForegroundColor Red
        exit 1
    }
}
Say "  uv     OK" "DarkGray"

# ---------------------------------------------------------------- ffmpeg (ban day du, co libass de burn phu de)
if (-not (Test-Path "$tools\ffmpeg\bin\ffmpeg.exe")) {
    Say "  Tai ffmpeg (~100MB) ..." "DarkGray"
    $zip = Join-Path $tmp "ffmpeg.zip"; $x = Join-Path $tmp "ffmpeg_x"
    try {
        try { Get-File "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" $zip }
        catch { Get-File "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" $zip }
        if (Test-Path $x) { Remove-Item $x -Recurse -Force }
        Expand-Archive -LiteralPath $zip -DestinationPath $x -Force
        $inner = Get-ChildItem -LiteralPath $x -Directory | Select-Object -First 1
        if (Test-Path "$tools\ffmpeg") { Remove-Item "$tools\ffmpeg" -Recurse -Force }
        Move-Item -LiteralPath $inner.FullName -Destination "$tools\ffmpeg"
    } catch {
        Write-Host ("Khong tai duoc ffmpeg: " + $_.Exception.Message) -ForegroundColor Red
        exit 1
    } finally {
        Remove-Item $zip, $x -Recurse -Force -ErrorAction SilentlyContinue
    }
}
Say "  ffmpeg OK" "DarkGray"

if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Say "  Canh bao: khong thay driver NVIDIA (nvidia-smi). Van chay duoc nhung bang CPU, rat cham." "Yellow"
}

# ---------------------------------------------------------------- icon ngoai Desktop (1 lan)
$lnkPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "Douyin Dub.lnk"
if (-not (Test-Path -LiteralPath $lnkPath)) {
    try {
        $ws = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut($lnkPath)
        $lnk.TargetPath = Join-Path $root "DouyinDub.bat"
        $lnk.WorkingDirectory = $root
        $lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,115"
        $lnk.Save()
        Say "  Da tao icon 'Douyin Dub' ngoai Desktop" "Green"
    } catch { }
}
exit 0
