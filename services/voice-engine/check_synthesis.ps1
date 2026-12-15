$ErrorActionPreference = "Stop"
@(
    & "$PSScriptRoot/synthetic_speech.ps1" -Text "We open at nine."
    & "$PSScriptRoot/synthetic_speech.ps1" -Text "We open at eleven."
) | .\.venv\Scripts\python.exe "$PSScriptRoot/check_synthesis.py" -v
if ($LASTEXITCODE -ne 0) { throw "Synthesis checks failed" }
