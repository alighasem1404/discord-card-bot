# Keeps the bot running on a Windows server, using a scheduled task.
#   Install or update:  .\scripts\install-task.ps1
#   Remove:             .\scripts\install-task.ps1 -Remove
# Run it from PowerShell opened with "Run as administrator".

param([switch]$Remove)

$ErrorActionPreference = 'Stop'
$taskName = 'Discord Card Bot'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$envFile = Join-Path $root '.env'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = ([Security.Principal.WindowsPrincipal]$identity).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw 'Open PowerShell with "Run as administrator" and try again.' }

$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    Stop-ScheduledTask -TaskName $taskName
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
}
if ($Remove) {
    Write-Host 'The bot is stopped and will no longer start by itself. Its cards were kept.'
    return
}

if (-not (Test-Path $python)) { throw 'Run .\scripts\setup.ps1 first.' }
if (-not ((Test-Path $envFile) -and (Select-String -Path $envFile -Pattern '^\s*DISCORD_TOKEN\s*=\s*\S' -Quiet))) {
    throw 'Put your bot token in the .env file first.'
}

# The bot runs as the low-privilege "Local Service" account, which can't use a
# Python that was installed for a single user.
$basePython = & $python -c 'import sys; print(sys.base_prefix)'
$profiles = Split-Path -Parent $env:PUBLIC
if ($basePython -like "$profiles\*" -or $basePython -like '*\WindowsApps\*') {
    throw "Python is installed for one user only ($basePython). Install it for all users as shown in README.md, delete the .venv folder, and run setup.ps1 again."
}

function Set-Access([string[]]$Arguments) {
    & icacls.exe @Arguments | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not set permissions on $($Arguments[0])" }
}

# Well-known account IDs, because account names are translated on non-English Windows.
$localService = '*S-1-5-19'
$administrators = '*S-1-5-32-544'
$system = '*S-1-5-18'
Set-Access @($root, '/grant', "${localService}:(OI)(CI)RX")
foreach ($name in 'data', 'logs') {
    $folder = Join-Path $root $name
    New-Item -ItemType Directory -Force $folder | Out-Null
    Set-Access @($folder, '/grant', "${localService}:(OI)(CI)M")
}
# The token file is readable only by administrators and the bot.
Set-Access @($envFile, '/inheritance:r', '/grant:r', "${administrators}:F", "${system}:F", "${localService}:R")

$action = New-ScheduledTaskAction -Execute $python -Argument 'main.py' -WorkingDirectory $root
# The second trigger restarts the bot if it stopped. It does nothing while the bot is running.
$triggers = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5))
)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-19' -LogonType ServiceAccount
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers `
    -Settings $settings -Principal $principal | Out-Null
Start-ScheduledTask -TaskName $taskName

Start-Sleep -Seconds 5
$state = (Get-ScheduledTask -TaskName $taskName).State
$log = Join-Path $root 'logs\cardbot.log'
if ($state -ne 'Running') { throw "The bot did not stay running. Check $log" }
Write-Host "The bot is running and will start with Windows. Log file: $log"
