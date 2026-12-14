# Run from the repository root. Synthesize PCM in memory without using a microphone.
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
$buffer = New-Object System.IO.MemoryStream
try {
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    $speaker.SetOutputToAudioStream($buffer, $format)
    $speaker.Speak("When do you open on Sunday?")
    [Convert]::ToBase64String($buffer.ToArray()) |
        .\.venv\Scripts\python.exe "$PSScriptRoot/check_transcription.py" -v
    if ($LASTEXITCODE -ne 0) { throw "Transcription checks failed" }
} finally {
    $speaker.Dispose()
    $buffer.Dispose()
}
