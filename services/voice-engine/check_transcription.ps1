$ErrorActionPreference = "Stop"
& "$PSScriptRoot/synthetic_speech.ps1" |
    .\.venv\Scripts\python.exe "$PSScriptRoot/check_transcription.py" -v
if ($LASTEXITCODE -ne 0) { throw "Transcription checks failed" }
