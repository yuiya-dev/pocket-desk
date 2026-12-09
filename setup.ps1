# Pocket Desk install. Run once; after that it starts by itself every time you log into Windows.
#   powershell -ExecutionPolicy Bypass -File setup.ps1             install / repair, then open the setup page
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -Uninstall  stop Pocket Desk and remove auto-start
# Needs Python 3.12+ (python.org) and Tailscale (tailscale.com) on this PC.
param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
$TaskName = 'Pocket Desk'
$Py = Join-Path $Here '.venv\Scripts\python.exe'
$PyW = Join-Path $Here '.venv\Scripts\pythonw.exe'
$App = Join-Path $Here 'pocket_desk.py'
$Config = Join-Path $Here 'config.json'

function Stop-PocketDesk {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -like "*$App*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if (-not (Test-Path $Config)) { Copy-Item (Join-Path $Here 'config.example.json') $Config }
$port = (Get-Content $Config -Raw | ConvertFrom-Json).port
if (-not $port) { $port = 8765 }

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Stop-PocketDesk
    Write-Host "Pocket Desk stopped and auto-start removed."
    return
}

# 1. Python libraries in a private folder (.venv)
if (-not (Test-Path $Py)) {
    # The "py" launcher comes with python.org installs even when python.exe isn't on PATH.
    $sys = Get-Command py -ErrorAction SilentlyContinue; $pyArgs = @('-3')
    if (-not $sys) { $sys = Get-Command python -ErrorAction SilentlyContinue; $pyArgs = @() }
    if (-not $sys) { throw "Python not found. Install Python 3.12 or newer from python.org, then run setup.ps1 again." }
    & $sys.Source @pyArgs -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)"
    if ($LASTEXITCODE -ne 0) { throw "Pocket Desk needs Python 3.12 or newer; found $(& $sys.Source @pyArgs --version 2>&1)." }
    & $sys.Source @pyArgs -m venv (Join-Path $Here '.venv')
}
& $Py -m pip install --quiet --disable-pip-version-check -r (Join-Path $Here 'requirements.txt')

# 2. Start at logon (runs as you, hidden, restarts if it crashes)
$action = New-ScheduledTaskAction -Execute $PyW -Argument "`"$App`"" -WorkingDirectory $Here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Pocket Desk remote control (Tailscale only)' -Force | Out-Null

# 3. (Re)start it. The phone address is this PC's Tailscale address + port (http://100.x.x.x:8765):
#    Pocket Desk listens on that address and on this PC only, and Tailscale's own
#    "Tailscale-In" firewall rule lets your phone through.
Stop-PocketDesk
Start-ScheduledTask -TaskName $TaskName
$ip = $null
if (Get-Command tailscale -ErrorAction SilentlyContinue) { $ip = (tailscale ip -4 2>$null | Select-Object -First 1) }
if ($ip) { Write-Host "Pocket Desk is running. Phone address: http://${ip}:$port" }
else { Write-Host "Pocket Desk is running, waiting for Tailscale. Install / connect Tailscale on this PC; the setup page shows the phone address once it's up." }
# Without a password Pocket Desk opens the setup page itself; otherwise open it here.
if ((Get-Content $Config -Raw | ConvertFrom-Json).password) { Start-Process "http://127.0.0.1:$port/" }
