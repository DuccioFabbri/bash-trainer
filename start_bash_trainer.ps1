
# ============================================
# Bash Trainer - Startup script
# Avvia FastAPI e Streamlit in due shell
# ============================================

$ErrorActionPreference = "Stop"

$ProjectRoot = "D:\Documenti\chatgpt\bash-trainer"
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

# Verifica repository e ambiente Python
if (-not (Test-Path $ProjectRoot)) {
    throw "Repository non trovato: $ProjectRoot"
}

if (-not (Test-Path $Python)) {
    throw "Python virtual environment non trovato: $Python"
}

# Verifica Docker
Write-Host "`nVerifica Docker..." -ForegroundColor Cyan

try {
    docker info | Out-Null
}
catch {
    throw "Docker Desktop non risulta disponibile. Avvialo e riprova."
}

# Verifica immagine Ubuntu
$image = docker image inspect ubuntu:24.04 2>$null
if (-not $image) {
    Write-Host "Immagine ubuntu:24.04 assente. Download..." -ForegroundColor Yellow
    docker pull ubuntu:24.04
    if ($LASTEXITCODE -ne 0) {
        throw "Download dell'immagine Ubuntu non riuscito."
    }
}

# Funzione per aprire una nuova finestra PowerShell
function Start-BashTrainerShell {
    param(
        [string]$Title,
        [string]$Command
    )

    $script = @"
Set-Location -LiteralPath '$ProjectRoot'
`$Host.UI.RawUI.WindowTitle = '$Title'
`$env:PYTHONPATH = 'src'
& '$Python' -m $Command
"@

    $encoded = [Convert]::ToBase64String(
        [Text.Encoding]::Unicode.GetBytes($script)
    )

    Start-Process powershell.exe -ArgumentList @(
        "-NoExit",
        "-EncodedCommand",
        $encoded
    )
}

Write-Host "`nAvvio Bash Trainer..." -ForegroundColor Green

# 1. Backend FastAPI
Start-BashTrainerShell `
    -Title "Bash Trainer - FastAPI" `
    -Command "bash_trainer.presentation.terminal_api"

# Breve attesa prima dell'avvio della UI
Start-Sleep -Seconds 2

# 2. Interfaccia Streamlit
Start-BashTrainerShell `
    -Title "Bash Trainer - Streamlit" `
    -Command "bash_trainer.presentation.streamlit"

Write-Host "`nAvvio completato." -ForegroundColor Green
Write-Host "FastAPI:   http://127.0.0.1:8765"
Write-Host "Streamlit: http://127.0.0.1:8501"
