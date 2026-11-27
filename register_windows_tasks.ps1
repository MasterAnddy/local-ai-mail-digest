param(
    [string]$TaskPrefix = "LocalAiMailDigest",
    [int]$P1ScanIntervalMinutes = 15
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSCommandPath
$runner = Join-Path $projectRoot "run_scheduled_job.ps1"
$powershellExe = (Get-Command powershell.exe).Source
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

if (-not (Test-Path $runner)) {
    throw "Missing scheduled runner script: $runner"
}

$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew

$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited

function New-MailDigestAction {
    param([string]$Mode)

    return New-ScheduledTaskAction `
        -Execute $powershellExe `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runner`" -Mode $Mode" `
        -WorkingDirectory $projectRoot
}

function Register-MailDigestTask {
    param(
        [string]$Name,
        [Microsoft.Management.Infrastructure.CimInstance[]]$Triggers,
        [string]$Mode,
        [string]$Description
    )

    Register-ScheduledTask `
        -TaskName $Name `
        -Action (New-MailDigestAction -Mode $Mode) `
        -Trigger $Triggers `
        -Settings $settings `
        -Principal $principal `
        -Description $Description `
        -Force | Out-Null
}

$p1RepeatingTrigger = New-ScheduledTaskTrigger `
    -Once `
    -At ((Get-Date).Date) `
    -RepetitionInterval (New-TimeSpan -Minutes $P1ScanIntervalMinutes) `
    -RepetitionDuration (New-TimeSpan -Days 1)

$morningTrigger = New-ScheduledTaskTrigger -Daily -At 8:00AM
$eveningTrigger = New-ScheduledTaskTrigger -Daily -At 7:00PM

Register-MailDigestTask `
    -Name "$TaskPrefix-P1Watch-Interval" `
    -Triggers @($p1RepeatingTrigger) `
    -Mode "p1-watch" `
    -Description "Scan unread mail every $P1ScanIntervalMinutes minutes and push P1 items immediately to Telegram."

Register-MailDigestTask `
    -Name "$TaskPrefix-MorningDigest" `
    -Triggers @($morningTrigger) `
    -Mode "morning" `
    -Description "At 08:00 every day, scan mail and send the previous day's digest."

Register-MailDigestTask `
    -Name "$TaskPrefix-EveningDigest" `
    -Triggers @($eveningTrigger) `
    -Mode "evening" `
    -Description "At 19:00 every day, scan mail and send today's digest."

Write-Host "Registered Windows scheduled tasks:"
Write-Host " - $TaskPrefix-P1Watch-Interval"
Write-Host " - $TaskPrefix-MorningDigest"
Write-Host " - $TaskPrefix-EveningDigest"
