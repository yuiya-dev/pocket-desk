# Pocket Desk install. Run once; after that it starts by itself every time you log into Windows.
#   powershell -ExecutionPolicy Bypass -File setup.ps1             install / update / repair, then open the setup page
#   powershell -ExecutionPolicy Bypass -File setup.ps1 -Uninstall  stop Pocket Desk and remove auto-start
# Needs Python 3.12+ and Tailscale: if either is missing, it installs them with winget
# (Windows asks you to allow the Tailscale install). Safe to run again; keeps your settings.
param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Here = $PSScriptRoot
$TaskName = 'Pocket Desk'
$Venv = Join-Path $Here '.venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$PyW = Join-Path $Venv 'Scripts\pythonw.exe'
$App = Join-Path $Here 'pocket_desk.py'
$Config = Join-Path $Here 'config.json'

function Stop-PocketDesk {
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
        Where-Object { $_.CommandLine -like "*$App*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Update-Path {
    # Installers that just ran changed PATH in the registry, not in this window.
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Install-WithWinget($Id, $Name) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { return }
    Write-Host "Installing $Name with winget..."
    winget install --exact --id $Id --source winget --silent --disable-interactivity `
        --accept-package-agreements --accept-source-agreements | Out-Host
    Update-Path
}

function Find-Python {
    # Full path of a Python 3.12+, or $null. Each candidate is run for real, which also skips
    # the Microsoft Store "python" placeholder that only prints a hint.
    $ErrorActionPreference = 'Continue'
    $candidates = @(@('py', '-3'), @('python'), @('python3'))
    foreach ($root in 'HKCU:\Software\Python\PythonCore', 'HKLM:\Software\Python\PythonCore') {
        foreach ($key in Get-ChildItem $root -ErrorAction SilentlyContinue) {
            $p = Get-ItemProperty (Join-Path $key.PSPath 'InstallPath') -ErrorAction SilentlyContinue
            if ($p.ExecutablePath) { $candidates += , @($p.ExecutablePath) }
            elseif ($p.'(default)') { $candidates += , @(Join-Path $p.'(default)' 'python.exe') }
        }
    }
    foreach ($c in $candidates) {
        $exe = $c[0]; $rest = @($c | Select-Object -Skip 1)
        try { $out = & $exe @rest -c "import sys; print(sys.executable if sys.version_info >= (3, 12) else '')" 2>$null }
        catch { continue }
        $path = "$($out | Select-Object -Last 1)".Trim()
        if ($LASTEXITCODE -eq 0 -and $path -and (Test-Path $path)) { return $path }
    }
    return $null
}

function Find-Tailscale {
    $cmd = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $exe = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
    if (Test-Path $exe) { return $exe }
    return $null
}

function Get-TailscaleIp($Exe) {
    $ErrorActionPreference = 'Continue'
    try { $ip = & $Exe ip -4 2>$null | Select-Object -First 1 } catch { return $null }
    if ("$ip" -like '100.*') { return "$ip".Trim() }
    return $null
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

# Stop a running copy first: Windows won't let pip replace files it is using.
Stop-PocketDesk

# 1. Python libraries in a private folder (.venv), from any Python 3.12+ on this PC
if (Test-Path $Py) {
    # Rebuild it if the Python it was made from has since been removed.
    $ErrorActionPreference = 'Continue'
    try { & $Py -c "pass" 2>$null } catch { }
    $broken = $LASTEXITCODE -ne 0
    $ErrorActionPreference = 'Stop'
    if ($broken) { Remove-Item -Recurse -Force $Venv }
}
if (-not (Test-Path $Py)) {
    $python = Find-Python
    if (-not $python) { Install-WithWinget 'Python.Python.3.13' 'Python 3.13'; $python = Find-Python }
    if (-not $python) { throw "Python 3.12 or newer is needed. Install it from https://www.python.org/downloads/, then run setup.ps1 again." }
    Write-Host "Using $python"
    & $python -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw "Couldn't create the .venv folder with $python." }
}
& $Py -m pip install --quiet --disable-pip-version-check -r (Join-Path $Here 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw "Installing the Python libraries failed (see above). Check the internet connection and run setup.ps1 again." }

# 2. Tailscale, which carries the phone's connection
$tailscale = Find-Tailscale
if (-not $tailscale) { Install-WithWinget 'Tailscale.Tailscale' 'Tailscale'; $tailscale = Find-Tailscale }

# 3. Start at logon (runs as you, hidden, restarts if it crashes)
$action = New-ScheduledTaskAction -Execute $PyW -Argument "`"$App`"" -WorkingDirectory $Here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Pocket Desk remote control (Tailscale only)' -Force | Out-Null

# 4. Start it. The phone address is this PC's Tailscale address + port (http://100.x.x.x:8765):
#    Pocket Desk listens on that address and on this PC only, and Tailscale's own
#    "Tailscale-In" firewall rule lets your phone through.
Start-ScheduledTask -TaskName $TaskName
$hasPassword = [bool](Get-Content $Config -Raw | ConvertFrom-Json).password
# Without a password Pocket Desk opens the setup page itself; otherwise open it here.
if ($hasPassword) { Start-Process "http://127.0.0.1:$port/" }

$ip = if ($tailscale) { Get-TailscaleIp $tailscale }
if ($tailscale -and -not $ip) {
    # Bring up the Tailscale app so the sign-in is one click away.
    $gui = Join-Path (Split-Path $tailscale) 'tailscale-ipn.exe'
    if (Test-Path $gui) { Start-Process $gui }
}

Write-Host ""
Write-Host "Pocket Desk is installed and running ($Here)."
$todo = @()
if (-not $hasPassword) { $todo += "Choose a password on the setup page that opened (http://127.0.0.1:$port, works only on this PC)." }
if (-not $tailscale) { $todo += "Install Tailscale from https://tailscale.com/download and sign in." }
elseif (-not $ip) { $todo += "Sign in to Tailscale on this PC (the Tailscale icon by the clock)." }
$todo += "On your phone, install Tailscale and sign in with the same account."
$todo += "Then open the phone address shown on the setup page" + $(if ($ip) { " (http://${ip}:$port)" }) + " on your phone."
if ($hasPassword -and $ip) { $todo = @("Phone address: http://${ip}:$port") }
else { Write-Host "Left for you to do:" }
$n = 0; foreach ($t in $todo) { $n++; Write-Host $(if ($todo.Count -gt 1) { "  $n. $t" } else { "  $t" }) }
