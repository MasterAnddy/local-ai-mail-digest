@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_scheduled_job.ps1" -Mode startup-catchup
