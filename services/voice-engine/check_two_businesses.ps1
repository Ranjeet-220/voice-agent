if (Test-Path Env:DATABASE_URL) {
    throw 'This local demo requires DATABASE_URL to be unset. Use a fresh shell to keep the real database safe.'
}
$ErrorActionPreference = "Stop"

$root = Resolve-Path "$PSScriptRoot\..\.."
$livekit = Join-Path $root ".venv\server\livekit-server.exe"
if (-not (Test-Path $livekit)) { $livekit = "livekit-server" }
$py = Join-Path $root ".venv\Scripts\python.exe"
$nextBin = Join-Path $root "apps\web\node_modules\next\dist\bin\next"
$tempDb = Join-Path $env:TEMP ("two-biz-" + [guid]::NewGuid().ToString("N") + ".sqlite3")

$codeA = "biz-a-" + [guid]::NewGuid().ToString("N")
$codeB = "biz-b-" + [guid]::NewGuid().ToString("N")
$env:WORKSPACE_ACCESS_CODES = (@{ "business-a" = $codeA; "business-b" = $codeB } | ConvertTo-Json -Compress)
$env:ASSISTANT_DB = $tempDb
$env:VOICE_MODE = "hours"
$env:LIVEKIT_API_KEY = "twobiz"
$env:LIVEKIT_API_SECRET = ([guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N"))
$env:LIVEKIT_KEYS = "twobiz: " + $env:LIVEKIT_API_SECRET
$env:VOICE_WEB_URL = "http://127.0.0.1:41329"
$env:TWO_BIZ_CODE_A = $codeA
$env:TWO_BIZ_CODE_B = $codeB

$seedScript = @'
import sys
from pathlib import Path
sys.path.insert(0, str(Path("services/api").resolve()))
from sessions import record_live_session
record_live_session("business-a", reason="hangup", outcome="answered", duration_ms=12500, assistant_version=1)
'@
$seedScript | & $py -
if ($LASTEXITCODE -ne 0) { throw "Failed to seed live baseline record" }

$clip1Path = Join-Path $env:TEMP ("twobiz-clip1-" + [guid]::NewGuid().ToString("N") + ".b64")
$clip2Path = Join-Path $env:TEMP ("twobiz-clip2-" + [guid]::NewGuid().ToString("N") + ".b64")
(& "$PSScriptRoot\synthetic_speech.ps1" -Text "When do you open Saturday?").Trim() | Set-Content -Path $clip1Path -NoNewline
(& "$PSScriptRoot\synthetic_speech.ps1" -Text "Actually, what about Sunday?").Trim() | Set-Content -Path $clip2Path -NoNewline
$env:SPEECH_CLIP_1_PATH = $clip1Path
$env:SPEECH_CLIP_2_PATH = $clip2Path

$lkProc = $null
$voiceProc = $null
$webProc = $null

try {
    $lkProc = Start-Process $livekit -ArgumentList "--bind 127.0.0.1 --node-ip 127.0.0.1" -WindowStyle Hidden -PassThru
    Start-Sleep -Seconds 1
    if ($lkProc.HasExited) { throw "Local LiveKit server failed to start" }

    $voiceProc = Start-Process $py -ArgumentList "`"$PSScriptRoot\local_voice_demo.py`"" -WindowStyle Hidden -PassThru
    $deadline = (Get-Date).AddSeconds(30)
    $apiReady = $false
    while ((Get-Date) -lt $deadline) {
        if ($voiceProc.HasExited) { throw "local_voice_demo.py exited early" }
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200) { $apiReady = $true; break }
        } catch {
            Start-Sleep -Milliseconds 400
        }
    }
    if (-not $apiReady) { throw "local_voice_demo.py API did not become ready" }

    $webProc = Start-Process node -ArgumentList "`"$nextBin`" start -p 41329 -H 127.0.0.1" -WorkingDirectory (Join-Path $root "apps\web") -WindowStyle Hidden -PassThru
    $webDeadline = (Get-Date).AddSeconds(30)
    $webReady = $false
    while ((Get-Date) -lt $webDeadline) {
        if ($webProc.HasExited) { throw "Next.js server exited early" }
        try {
            $resp = Invoke-WebRequest -Uri "$($env:VOICE_WEB_URL)/api/health" -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -in 200, 204) { $webReady = $true; break }
        } catch {
            Start-Sleep -Milliseconds 300
        }
    }
    if (-not $webReady) { throw "Next.js server did not become ready" }

    Push-Location $root
    try {
        node "$PSScriptRoot\check_two_businesses.mjs"
        if ($LASTEXITCODE -ne 0) { throw "Two-business browser voice check failed with $LASTEXITCODE" }
    } finally {
        Pop-Location
    }
} finally {
    if ($webProc -and !$webProc.HasExited) { & taskkill /T /F /PID $webProc.Id 2>$null | Out-Null }
    if ($voiceProc -and !$voiceProc.HasExited) { & taskkill /T /F /PID $voiceProc.Id 2>$null | Out-Null }
    if ($lkProc -and !$lkProc.HasExited) { & taskkill /T /F /PID $lkProc.Id 2>$null | Out-Null }
    Remove-Item $tempDb, $clip1Path, $clip2Path -ErrorAction SilentlyContinue
    Remove-Item Env:WORKSPACE_ACCESS_CODES, Env:ASSISTANT_DB, Env:VOICE_MODE, Env:LIVEKIT_API_KEY, Env:LIVEKIT_API_SECRET, Env:LIVEKIT_KEYS, Env:VOICE_WEB_URL, Env:TWO_BIZ_CODE_A, Env:TWO_BIZ_CODE_B, Env:SPEECH_CLIP_1_PATH, Env:SPEECH_CLIP_2_PATH -ErrorAction SilentlyContinue
}
exit 0
