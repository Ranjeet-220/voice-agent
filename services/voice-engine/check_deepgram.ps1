param([switch]$Live)

$ErrorActionPreference = "Stop"
if (-not $Live) { throw "Pass -Live only after approval for one billable synthetic Deepgram check." }
$python = Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe"
$clip = & "$PSScriptRoot\synthetic_speech.ps1" -Text "When do you open on Sunday?"
$prompt = [string]::IsNullOrWhiteSpace($env:DEEPGRAM_API_KEY)
try {
    if ($prompt) {
        $env:DEEPGRAM_API_KEY = Read-Host "Replacement Deepgram key for this check only" -MaskInput
    }
    if ([string]::IsNullOrWhiteSpace($env:DEEPGRAM_API_KEY)) { throw "Missing Deepgram key" }
    $clip | & $python "$PSScriptRoot\check_deepgram.py" --live
    if ($LASTEXITCODE -ne 0) { throw "Recognition check failed. No automatic retry." }
} finally {
    if ($prompt) { Remove-Item Env:DEEPGRAM_API_KEY -ErrorAction SilentlyContinue }
}
