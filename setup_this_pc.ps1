param(
    [string]$Python = "python",
    [switch]$RunWizard
)

$ErrorActionPreference = "Stop"
$localRoot = Join-Path $env:LOCALAPPDATA "SharedProjects\local_ai_mail_digest"
$venvRoot = Join-Path $localRoot ".venv"
$envPath = Join-Path $localRoot ".env"
$null = New-Item -ItemType Directory -Force -Path $localRoot

if (-not (Test-Path -LiteralPath $venvRoot)) {
    & $Python -m venv $venvRoot
}

$pythonExe = Join-Path $venvRoot "Scripts\python.exe"
& $pythonExe -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")

if (-not (Test-Path -LiteralPath $envPath)) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot ".env.example") -Destination $envPath
}

$env:LOCAL_AI_MAIL_DIGEST_ENV = $envPath
$env:LOCAL_AI_MAIL_DIGEST_DATA_ROOT = Join-Path $localRoot "data"

if ($RunWizard) {
    & $pythonExe (Join-Path $PSScriptRoot "setup_wizard.py")
}

Write-Host "本机运行环境已就绪：$venvRoot"
Write-Host "本机配置：$envPath"
