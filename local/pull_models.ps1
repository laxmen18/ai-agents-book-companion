# Pull the book's models onto D: once the Ollama server is up.
$ErrorActionPreference = "Continue"
Start-Transcript -Path "$PSScriptRoot\results\pull_log.txt" -Append
$env:OLLAMA_MODELS = "D:\ollama\models"; $env:OLLAMA_NUM_PARALLEL = "8"; $env:HF_HOME = "D:\hf"
$exe = "D:\Ollama\ollama.exe"
if (-not (Test-Path $exe)) { $exe = (Get-ChildItem "$env:LOCALAPPDATA\Programs\Ollama" -Filter ollama.exe -Recurse | Select-Object -First 1).FullName }

function Up { try { (Invoke-RestMethod "http://localhost:11434/api/version" -TimeoutSec 3).version } catch { $null } }

if (-not (Up)) {
    Write-Host "Ollama server not answering; starting it directly"
    Get-Process "ollama*" -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep 2
    Start-Process $exe -ArgumentList "serve" -WindowStyle Minimized
}
for ($i = 0; $i -lt 60 -and -not (Up); $i++) { Start-Sleep 2 }
$v = Up
if (-not $v) { Write-Host "SERVER DID NOT START"; Stop-Transcript; Read-Host "Press Enter"; exit 1 }
Write-Host "Ollama $v is up"

foreach ($m in @("llama3.2:3b", "llama3.2:1b", "qwen3:1.7b", "llama3.2:3b-instruct-fp16",
                 "llama3.2:3b-instruct-q8_0", "llama3.2:3b-instruct-q4_K_M", "llama3.2:3b-instruct-q3_K_M")) {
    Write-Host "-- pull $m"
    & $exe pull $m 2>&1 | Select-Object -Last 2
}
& $exe list
"{0:N1} GB on D:" -f ((Get-ChildItem "D:\ollama\models" -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1GB)
Write-Host "PULL DONE"
Stop-Transcript
Read-Host "Models pulled. Press Enter to close"
