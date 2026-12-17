param([switch]$UpdateKey)
if (Test-Path Env:DATABASE_URL) {
    throw 'This local demo requires DATABASE_URL to be unset. Use a fresh shell to keep the real database safe.'
}
$ErrorActionPreference='Stop'
Set-Location (Resolve-Path (Join-Path $PSScriptRoot "..\.."))
$Host.UI.RawUI.WindowTitle='Voice Agent | Hindi + English'
$gemini=$env:GEMINI_API_KEY
$keyPath=Join-Path $env:LOCALAPPDATA 'VoiceAgent\deepgram.dpapi'
$web=$lk=$worker=$null
$env:GEMINI_API_KEY=$null
$env:DEEPGRAM_API_KEY=$null
$env:LIVEKIT_API_KEY='localhours'
$env:LIVEKIT_API_SECRET=[guid]::NewGuid().ToString('N')+[guid]::NewGuid().ToString('N')
$env:LIVEKIT_KEYS='localhours: '+$env:LIVEKIT_API_SECRET
$env:ASSISTANT_DB=Join-Path $env:TEMP ('demo-hours-'+[guid]::NewGuid().ToString('N')+'.sqlite3')
$env:VOICE_MODE='hours'
$env:VOICE_BUSINESS_TIMEZONE='local'
$env:WORKSPACE_ACCESS_CODES=$null
$py=(Resolve-Path '.\.venv\Scripts\python.exe').Path
try {
 foreach($port in 7880,8000,3001){if($port -in [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port){throw "Port $port is busy"}}
 Write-Host 'Deepgram + Gemini | Live demo. Deepgram bills for listening and speaking. Gemini charges may apply.'
 Write-Host 'Your Deepgram key is saved encrypted for this Windows user. Use -UpdateKey to change it.'
 if (!$UpdateKey -and (Test-Path -LiteralPath $keyPath)) {
  $secure=ConvertTo-SecureString -String (Get-Content -LiteralPath $keyPath -Raw).Trim() -ErrorAction Stop
 } else {
  do {
   $secure=Read-Host 'Enter your current Deepgram key once' -AsSecureString
   $valid=([System.Net.NetworkCredential]::new('', $secure).Password -cmatch '^[!-~]{16,256}$')
   if(!$valid){Write-Host 'Paste only the key without spaces or quotes.'}
  } until ($valid)
  [void][IO.Directory]::CreateDirectory((Split-Path $keyPath))
  [IO.File]::WriteAllText($keyPath, (ConvertFrom-SecureString $secure))
  $secure.Dispose()
  $secure=ConvertTo-SecureString -String ([IO.File]::ReadAllText($keyPath))
  Write-Host 'Saved. Next launch will reuse this key.'
 }
 $web=Start-Process node -ArgumentList 'node_modules/next/dist/bin/next start -p 3001 -H 127.0.0.1' -WorkingDirectory (Resolve-Path apps/web).Path -WindowStyle Hidden -PassThru
 $lk=Start-Process .\.venv\server\livekit-server.exe -ArgumentList '--bind 127.0.0.1 --node-ip 127.0.0.1' -WindowStyle Hidden -PassThru
 $env:DEMO_ACCESS_CODE=[guid]::NewGuid().ToString('N')
 Write-Host 'Live demo. Speech goes to Deepgram and some questions go to Gemini. Charges may apply.'
 Write-Host 'Use synthetic questions only. Never enter a provider key in the browser.'
 $env:DEEPGRAM_API_KEY=[System.Net.NetworkCredential]::new('', $secure).Password
 $secure.Dispose()
 if(!$env:DEEPGRAM_API_KEY){throw 'No key entered'}
 $env:GEMINI_API_KEY=$gemini
 if(!$gemini){$env:GEMINI_API_KEY=Read-Host 'Gemini key' -MaskInput}
 Write-Host 'Starting voice worker...'
 $worker=Start-Process $py -ArgumentList 'services/voice-engine/local_voice_demo.py --deepgram-stt --gemini-hours --bilingual' -WindowStyle Hidden -PassThru
 $env:DEEPGRAM_API_KEY=$null
 $env:GEMINI_API_KEY=$null
 $gemini=$null
 $ready=$false
 foreach($i in 1..80){
  if($worker.HasExited -or $web.HasExited -or $lk.HasExited){throw 'A demo service exited early.'}
  try { $ready=(Invoke-WebRequest http://127.0.0.1:3001/api/health -TimeoutSec 2).StatusCode -in 200,204 }catch{}
  if($ready){break}
  Start-Sleep -Milliseconds 750
 }
 if(!$ready){throw 'Demo startup timed out'}
 $days=@{saturday=$null;sunday=@{opens='11:00';closes='16:00'}}
 foreach($day in 'monday','tuesday','wednesday','thursday','friday'){$days[$day]=@{opens='09:00';closes='17:00'}}
 $schedule=Invoke-RestMethod -Method Put -Uri http://127.0.0.1:8000/hours -Headers @{Authorization="Bearer $env:DEMO_ACCESS_CODE"} -ContentType 'application/json' -Body (@{days=$days}|ConvertTo-Json -Depth 4)
 Write-Host 'Ready. Choose Demo workspace at http://127.0.0.1:3001'
 Write-Host "Local access code  $env:DEMO_ACCESS_CODE" -ForegroundColor Green
 Write-Host 'Mon-Fri 9-5, Saturday closed, Sunday 11-4. Hindi and English spoken replies.'
 Start-Process 'http://127.0.0.1:3001'
 Read-Host 'Keep this window open. Press Enter to stop the demo' | Out-Null
} finally {
 $env:DEEPGRAM_API_KEY=$null
 $env:GEMINI_API_KEY=$null
 $gemini=$null
 foreach($proc in $worker,$web,$lk){if($proc -and !$proc.HasExited){$proc.Kill($true)}}
}
