# Prepares the bot on this computer: private Python environment, libraries, .env file.
# Safe to run again, for example after copying the folder to another computer.

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
$versionCheck = 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'

function Test-Python([string]$Command, [string[]]$Arguments) {
    # Windows PowerShell turns a program's error output into exceptions under 'Stop'.
    $ErrorActionPreference = 'Continue'
    try { & $Command @Arguments -c $versionCheck 2>&1 | Out-Null } catch { return $false }
    return $LASTEXITCODE -eq 0
}

# An environment copied from another computer points to a Python that isn't here.
if (-not ((Test-Path $venvPython) -and (Test-Python $venvPython @()))) {
    if (Test-Python 'py' @('-3')) { $python = 'py'; $pythonArgs = @('-3') }
    elseif (Test-Python 'python' @()) { $python = 'python'; $pythonArgs = @() }
    else { throw 'Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/ for all users, then open a new PowerShell window.' }

    Write-Host 'Creating the Python environment...'
    & $python @pythonArgs -m venv --clear $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}

Write-Host 'Installing libraries...'
& $venvPython -m pip install --disable-pip-version-check --quiet -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the libraries. Check the internet connection.' }

$envFile = Join-Path $root '.env'
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $root '.env.example') $envFile
    Write-Host 'Created .env. Open it in Notepad and paste in your bot token.'
}
Write-Host 'Setup finished.'
