param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("p1-watch", "morning", "evening", "startup-catchup")]
    [string]$Mode
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSCommandPath
$localRoot = Join-Path $env:LOCALAPPDATA "SharedProjects\local_ai_mail_digest"
$envPath = Join-Path $localRoot ".env"
$dataRoot = Join-Path $localRoot "data"
$pythonExe = Join-Path $localRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonExe)) {
    $pythonExe = Join-Path $projectRoot ".venv\Scripts\python.exe"
}
$mainPy = Join-Path $projectRoot "main.py"
$logDir = Join-Path $localRoot "logs"
$null = New-Item -ItemType Directory -Force -Path $logDir
$logFile = Join-Path $logDir ("scheduled-{0}.log" -f $Mode)

if (-not (Test-Path $pythonExe)) {
    throw "未找到虚拟环境 Python: $pythonExe"
}

$pythonArgs = switch ($Mode) {
    "p1-watch"        { "`"$mainPy`" --verbose scan --limit 20" }
    "morning"         { "`"$mainPy`" --verbose scheduled-digest --kind morning" }
    "evening"         { "`"$mainPy`" --verbose scheduled-digest --kind evening" }
    "startup-catchup" { "`"$mainPy`" --verbose startup-catchup" }
}

$startedAt = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path $logFile -Value "[$startedAt] START $Mode" -Encoding utf8

$previousPythonIoEncoding = $env:PYTHONIOENCODING
$previousPythonUnbuffered = $env:PYTHONUNBUFFERED
$previousLogFile = $env:MAIL_DIGEST_LOG_FILE
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUNBUFFERED = "1"
$env:MAIL_DIGEST_LOG_FILE = $logFile
$env:LOCAL_AI_MAIL_DIGEST_ENV = $envPath
$env:LOCAL_AI_MAIL_DIGEST_DATA_ROOT = $dataRoot

Push-Location $projectRoot
try {
    $process = Start-Process `
        -FilePath $pythonExe `
        -ArgumentList $pythonArgs `
        -WorkingDirectory $projectRoot `
        -WindowStyle Hidden `
        -Wait `
        -PassThru

    $exitCode = $process.ExitCode
    if ($exitCode -ne 0) {
        throw "Python exited with code $exitCode"
    }
    $endedAt = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $logFile -Value "[$endedAt] END $Mode exit=$exitCode" -Encoding utf8
    exit $exitCode
}
catch {
    $endedAt = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $logFile -Value "[$endedAt] ERROR $Mode $_" -Encoding utf8
    throw
}
finally {
    if ($null -ne $previousPythonIoEncoding) {
        $env:PYTHONIOENCODING = $previousPythonIoEncoding
    }
    else {
        Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    }
    if ($null -ne $previousPythonUnbuffered) {
        $env:PYTHONUNBUFFERED = $previousPythonUnbuffered
    }
    else {
        Remove-Item Env:PYTHONUNBUFFERED -ErrorAction SilentlyContinue
    }
    if ($null -ne $previousLogFile) {
        $env:MAIL_DIGEST_LOG_FILE = $previousLogFile
    }
    else {
        Remove-Item Env:MAIL_DIGEST_LOG_FILE -ErrorAction SilentlyContinue
    }
    Pop-Location
}
