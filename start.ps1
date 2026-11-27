param(
  [switch]$SkipSetup
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$localRoot = Join-Path $env:LOCALAPPDATA "SharedProjects\local_ai_mail_digest"
$venvRoot = Join-Path $localRoot ".venv"
$envPath = Join-Path $localRoot ".env"
$null = New-Item -ItemType Directory -Force -Path $localRoot

if (-not (Test-Path -LiteralPath $venvRoot)) {
  python -m venv $venvRoot
}

$python = Join-Path $venvRoot "Scripts\python.exe"

& $python -m pip install --trusted-host pypi.org --trusted-host files.pythonhosted.org -r requirements.txt

if (-not (Test-Path -LiteralPath $envPath)) {
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot ".env.example") -Destination $envPath
  Write-Host "已创建本机配置：$envPath"
}
$env:LOCAL_AI_MAIL_DIGEST_ENV = $envPath
$env:LOCAL_AI_MAIL_DIGEST_DATA_ROOT = Join-Path $localRoot "data"

if (-not $SkipSetup) {
  & $python setup_wizard.py
}

& $python main.py init-db
& $python main.py web
