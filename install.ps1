# Pocket Desk one-line installer for Windows 10/11. In PowerShell:
#   irm https://raw.githubusercontent.com/yuiya-dev/pocket-desk/main/install.ps1 | iex
# Downloads the latest Pocket Desk into %LOCALAPPDATA%\Pocket Desk and runs its setup.ps1, which
# installs Python and Tailscale if they're missing, makes Pocket Desk start at logon and opens
# its setup page. Run it again to update: your password and settings are kept.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'   # downloads are much faster without the progress bar
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $Repo = 'yuiya-dev/pocket-desk'
    $Dir = Join-Path $env:LOCALAPPDATA 'Pocket Desk'

    $tmp = Join-Path ([IO.Path]::GetTempPath()) "pocket-desk-$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        Write-Host "Downloading Pocket Desk from github.com/$Repo ..."
        $zip = Join-Path $tmp 'pocket-desk.zip'
        Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/main.zip" -OutFile $zip -UseBasicParsing
        Expand-Archive $zip -DestinationPath $tmp
        $src = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
        # Copy over any older version; leaves config.json, .venv and the log alone.
        robocopy $src $Dir /E /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "Couldn't copy Pocket Desk into $Dir." }
    } finally {
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    }

    Write-Host "Installed to $Dir. Setting it up..."
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Dir 'setup.ps1')
    if ($LASTEXITCODE -ne 0) { throw "Pocket Desk setup didn't finish (see the messages above)." }
}
