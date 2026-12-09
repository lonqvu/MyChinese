# Don o C: xoa file tam, go ffmpeg + uv + Ollama cai tren o C, cai lai ban rieng vao thu muc app\tools.
# KHONG dong vao: Claude Code, Node.js, Codex (giu nguyen tren o C).
# Chay: chuot phai DonDepOC.bat > Run, hoac:  powershell -ExecutionPolicy Bypass -File don_dep_o_C.ps1
# File nay CHI dung ky tu ASCII.
Set-Location -LiteralPath $PSScriptRoot
$ErrorActionPreference = "Continue"
$log = Join-Path $PSScriptRoot "cache\don_dep_o_C.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
Start-Transcript -Path $log -Force | Out-Null
trap {
    Write-Host ""
    Write-Host ("LOI: " + $_.Exception.Message) -ForegroundColor Red
    Write-Host ("Dong: " + $_.InvocationInfo.ScriptLineNumber + "  " + $_.InvocationInfo.Line.Trim()) -ForegroundColor Red
    Write-Host "Log day du: $log" -ForegroundColor Yellow
    Stop-Transcript | Out-Null
    exit 1
}
$tools = Join-Path $PSScriptRoot "tools"
$cache = Join-Path $PSScriptRoot "cache"
New-Item -ItemType Directory -Force -Path $tools, (Join-Path $cache "tmp"), (Join-Path $cache "ollama") | Out-Null

function Say($m, $c = "Cyan") { Write-Host $m -ForegroundColor $c }
function FreeC { [math]::Round((Get-PSDrive C).Free / 1GB, 2) }
function SizeGB($p) {
    if (-not (Test-Path -LiteralPath $p)) { return 0 }
    $s = (Get-ChildItem -LiteralPath $p -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
    return [math]::Round($s / 1GB, 2)
}
function Ask($q) { $a = Read-Host "$q (y/n)"; return ($a -match "^[yYcC]") }

$before = FreeC
Say "O C: dang trong $before GB"
Say ""
Say "Hay TAT app Douyin Dub (dong cua so den) truoc khi tiep tuc." "Yellow"
if (-not (Ask "Da tat app, tiep tuc?")) { Stop-Transcript | Out-Null; exit 0 }

# ---------------------------------------------------------------- 1. file tam
Say ""
Say "[1/5] Xoa file tam trong $env:TEMP"
$t = SizeGB $env:TEMP
Remove-Item "$env:TEMP\*" -Recurse -Force -ErrorAction SilentlyContinue
Say "  Da xoa ~$t GB (file dang duoc dung thi bo qua)" "DarkGray"

# ---------------------------------------------------------------- 2. cai ban rieng ffmpeg + uv vao tools TRUOC khi go ban o C
Say ""
Say "[2/5] Cai ffmpeg + uv vao $tools"
powershell -ExecutionPolicy Bypass -NoProfile -File (Join-Path $PSScriptRoot "setup_windows.ps1") -ToolsOnly
if (-not (Test-Path "$tools\ffmpeg\bin\ffmpeg.exe")) { throw "Khong tai duoc ffmpeg vao $tools (ban tren o C van giu nguyen)" }
if (-not ((Test-Path "$tools\uv\uv.exe") -or (Test-Path "$tools\uv\bin\uv.exe"))) { throw "Khong tai duoc uv vao $tools (ban tren o C van giu nguyen)" }

# ---------------------------------------------------------------- 3. go ffmpeg + uv tren o C
Say ""
Say "[3/5] Go ffmpeg + uv cai tren o C"
if (Get-Command winget -ErrorAction SilentlyContinue) {
    foreach ($id in @("Gyan.FFmpeg", "astral-sh.uv")) {
        winget list -e --id $id 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { Say "  winget uninstall $id" "DarkGray"; winget uninstall -e --id $id --silent | Out-Host }
    }
}
foreach ($f in @("uv.exe", "uvx.exe", "uvw.exe")) {          # trinh cai chinh thuc cua uv dat o .local\bin (chi xoa 3 file nay)
    $p = Join-Path $env:USERPROFILE ".local\bin\$f"
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force; Say "  Xoa $p" "DarkGray" }
}
$uvc = Join-Path $env:LOCALAPPDATA "uv\cache"
if (Test-Path -LiteralPath $uvc) { $g = SizeGB $uvc; Remove-Item -LiteralPath $uvc -Recurse -Force -ErrorAction SilentlyContinue; Say "  Xoa cache uv cu tren o C (~$g GB)" "DarkGray" }

# ---------------------------------------------------------------- 4. Ollama
Say ""
Say "[4/5] Ollama"
$olC = Join-Path $env:LOCALAPPDATA "Programs\Ollama"
$olModelsC = Join-Path $env:USERPROFILE ".ollama\models"
if (Test-Path -LiteralPath $olC) {
    Get-Process -Name "ollama app", "ollama" -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Seconds 2
    $un = Get-ChildItem -LiteralPath $olC -Filter "unins*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($un) { Say "  Go Ollama tren o C ..." "DarkGray"; Start-Process -FilePath $un.FullName -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait }
    elseif (Get-Command winget -ErrorAction SilentlyContinue) { winget uninstall -e --id Ollama.Ollama --silent | Out-Host }
    if (Test-Path -LiteralPath $olModelsC) {                  # model tai truoc khi doi thu muc -> chuyen sang D
        $g = SizeGB $olModelsC
        if ($g -gt 0) {
            Say "  Chuyen $g GB model Ollama tu o C sang $cache\ollama ..." "DarkGray"
            robocopy $olModelsC (Join-Path $cache "ollama") /E /MOVE /NFL /NDL /NJH /NJS | Out-Null
        }
    }
    Say "  Cai lai Ollama vao $tools\ollama ..." "DarkGray"
    $setup = Join-Path $cache "tmp\OllamaSetup.exe"
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri "https://ollama.com/download/OllamaSetup.exe" -OutFile $setup -UseBasicParsing
    Start-Process -FilePath $setup -ArgumentList "/DIR=`"$tools\ollama`"", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait
    Remove-Item $setup -Force -ErrorAction SilentlyContinue
    setx OLLAMA_MODELS (Join-Path $cache "ollama") | Out-Null
    if (Test-Path "$tools\ollama\ollama.exe") { Say "  Ollama da nam o $tools\ollama, model o $cache\ollama" "Green" }
    else { Say "  Chua cai lai duoc Ollama. Vao app > Thanh phan > Ollama > Cai." "Yellow" }
} else {
    Say "  Ollama khong cai tren o C, bo qua." "DarkGray"
}

# ---------------------------------------------------------------- 5. cache model cu tren o C (tu cac lan chay truoc khi chuyen sang D)
Say ""
Say "[5/5] Cache model cu tren o C"
$old = @(
    (Join-Path $env:USERPROFILE ".cache\modelscope"),
    (Join-Path $env:USERPROFILE ".cache\huggingface"),
    (Join-Path $env:USERPROFILE ".cache\torch")
)
foreach ($p in $old) {
    $g = SizeGB $p
    if ($g -gt 0.01) {
        if (Ask "  $p chiem $g GB. App da dung ban tren o D. Xoa?") {
            Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue
            Say "  Da xoa" "DarkGray"
        }
    }
}

$after = FreeC
Say ""
Say ("Xong. O C: $before GB -> $after GB trong (+" + [math]::Round($after - $before, 2) + " GB)") "Green"
Say "Claude Code, Node.js, Codex van giu tren o C nhu ban chon." "DarkGray"
Stop-Transcript | Out-Null
