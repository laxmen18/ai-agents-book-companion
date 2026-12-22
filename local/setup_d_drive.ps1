# One-time setup for the book's local measurements: Ollama with its models on D:
$ErrorActionPreference = "Continue"
New-Item -ItemType Directory -Force "$PSScriptRoot\results" | Out-Null
Start-Transcript -Path "$PSScriptRoot\results\setup_log.txt" -Append

function Find-Python {
    foreach ($c in @("python", "py")) {
        $v = & $c --version 2>&1
        if ("$v" -match "Python 3\.(1[0-9])") { return $c }
    }
    $p = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Filter python.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($p) { return $p.FullName }
    return $null
}

Write-Host "== Python"
$py = Find-Python
if (-not $py) {
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    $py = Find-Python
}
Write-Host "python: $py"
"$py" | Out-File -Encoding ascii "$PSScriptRoot\results\python_path.txt"

Write-Host "== Ollama"
function Find-Exe($name) {
    Get-ChildItem "D:\Ollama", "$env:LOCALAPPDATA\Programs\Ollama" -Filter $name -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
}
if (-not (Find-Exe "ollama.exe")) {
    winget install -e --id Ollama.Ollama --location "D:\Ollama" --accept-package-agreements --accept-source-agreements
}

Write-Host "== Settings (models and tokenizer cache on D:)"
New-Item -ItemType Directory -Force "D:\ollama\models", "D:\hf" | Out-Null
setx OLLAMA_MODELS "D:\ollama\models" | Out-Null
setx OLLAMA_NUM_PARALLEL 8 | Out-Null
setx HF_HOME "D:\hf" | Out-Null
$env:OLLAMA_MODELS = "D:\ollama\models"; $env:OLLAMA_NUM_PARALLEL = "8"; $env:HF_HOME = "D:\hf"

Write-Host "== Restart Ollama with the new settings"
Get-Process "ollama*" -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 3
$app = Find-Exe "ollama app.exe"
$exe = (Find-Exe "ollama.exe").FullName
if ($app) { Start-Process $app.FullName } else { Start-Process $exe -ArgumentList "serve" -WindowStyle Minimized }
Start-Sleep 15
Write-Host "ollama: $exe"

Write-Host "== Models (about 15 GB)"
foreach ($m in @("llama3.2:3b", "llama3.2:1b", "qwen3:1.7b", "llama3.2:3b-instruct-fp16",
                 "llama3.2:3b-instruct-q8_0", "llama3.2:3b-instruct-q4_K_M", "llama3.2:3b-instruct-q3_K_M")) {
    Write-Host "-- pull $m"
    & $exe pull $m
}
& $exe list

Write-Host "== Tokenizer packages"
& $py -m pip install --quiet tiktoken transformers

Write-Host "== Space used on D:"
"{0:N1} GB" -f ((Get-ChildItem "D:\ollama\models" -Recurse -File | Measure-Object Length -Sum).Sum / 1GB)
Write-Host "SETUP DONE"
Stop-Transcript
Read-Host "Setup finished. Press Enter to close"
