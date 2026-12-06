<#
  Install Blockwarden on Windows, without Docker.

  Open PowerShell as Administrator in this folder and run:
      powershell -ExecutionPolicy Bypass -File .\install.ps1

  It sets up two background tasks that start with Windows and run as YOUR account (not as SYSTEM):
      Blockwarden Helper   starts, stops and watches the Minecraft servers (it runs Java itself)
      Blockwarden          the web panel, on http://localhost:8787
  Run it again to update. Settings, users, servers and backups are kept.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [int]$Port = 0
)
$ErrorActionPreference = "Stop"

function Say($text) { Write-Host "  $text" }
function Title($text) { Write-Host ""; Write-Host $text -ForegroundColor Cyan }
function Stop-With($text) { Write-Host ""; Write-Host "Stopped: $text" -ForegroundColor Red; exit 1 }
function Ask($question, $default) {
    $answer = Read-Host "  $question [$default]"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $default } else { return $answer.Trim() }
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Stop-With "Run PowerShell as Administrator (right-click PowerShell, Run as administrator), then run this again."
}
$Src = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$User = "$env:USERDOMAIN\$env:USERNAME"

# ---------- Python ----------
Title "Blockwarden for Windows"
$py = $null
foreach ($cand in @("py -3", "python")) {
    try {
        $parts = $cand.Split(" ")
        $exe = $parts[0]; $extra = @($parts | Select-Object -Skip 1)
        $ver = & $exe @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $ver -and ([version]$ver -ge [version]"3.11")) {
            $py = (& $exe @extra -c "import sys; print(sys.executable)").Trim(); break
        }
    } catch { }
}
if (-not $py) {
    Say "Python 3.11 or newer is needed."
    if ((Ask "Install Python 3.12 now with winget? (y/n)" "y") -eq "y") {
        winget install --id Python.Python.3.12 --exact --accept-package-agreements --accept-source-agreements --scope machine
        Stop-With "Python was installed. Close this window, open a new Administrator PowerShell, and run the installer again."
    }
    Stop-With "Install Python from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run this again."
}
Say "Using Python at $py"

# ---------- answers (kept from last time) ----------
$defaultDir = if ($InstallDir) { $InstallDir } else { "C:\Blockwarden" }
$InstallDir = Ask "Folder for Blockwarden, its settings and your servers" $defaultDir
$EnvFile = Join-Path $InstallDir "blockwarden.env.json"
$saved = @{}
if (Test-Path $EnvFile) { (Get-Content $EnvFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $saved[$_.Name] = $_.Value } }
$WebPort = if ($Port) { $Port } elseif ($saved.PORT) { [int]$saved.PORT } else { 8787 }
$WebPort = [int](Ask "Port for Blockwarden's web page" $WebPort)
$Servers = Ask "Folder for your servers" ($(if ($saved.SERVERS_DIR) { $saved.SERVERS_DIR } else { Join-Path $InstallDir "servers" }))
$Backups = Ask "Folder for world backups (another disk is safest)" ($(if ($saved.BACKUP_DIR) { $saved.BACKUP_DIR } else { Join-Path $InstallDir "backups" }))
$PortRange = Ask "Game ports new servers may use" ($(if ($saved.PORT_RANGE) { $saved.PORT_RANGE } else { "25565-25600" }))
if ($PortRange -notmatch '^\d{4,5}-\d{4,5}$') { Stop-With "Write the ports like 25565-25600." }
$HelperPort = if ($saved.LISTEN_PORT) { [int]$saved.LISTEN_PORT } else { 8786 }
$Token = if ($saved.AGENT_TOKEN) { $saved.AGENT_TOKEN } else { -join ((1..48) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) }) }

# ---------- files ----------
Title "Installing to $InstallDir"
foreach ($d in @($InstallDir, (Join-Path $InstallDir "config"), (Join-Path $InstallDir "empty"), $Servers, $Backups)) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}
foreach ($d in @("app", "static", "helper")) { $p = Join-Path $InstallDir $d; if (Test-Path $p) { Remove-Item -Recurse -Force $p } }
Copy-Item -Recurse (Join-Path $Src "portal\app") (Join-Path $InstallDir "app")
Copy-Item -Recurse (Join-Path $Src "portal\static") (Join-Path $InstallDir "static")
New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir "helper") | Out-Null
Copy-Item (Join-Path $Src "helper\helper.py") (Join-Path $InstallDir "helper\helper.py")
$Venv = Join-Path $InstallDir "venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) { & $py -m venv $Venv }
$VPy = Join-Path $Venv "Scripts\python.exe"
& $VPy -m pip install -q --upgrade pip
& $VPy -m pip install -q -r (Join-Path $Src "portal\requirements.txt")
if ($LASTEXITCODE -ne 0) { Stop-With "Installing Python packages failed (see above)." }
Say "Installed."

# ---------- settings ----------
$settings = [ordered]@{
    CONTROL = "process"; SERVERS_ROOT = $Servers; SERVERS_DIR = $Servers; CONFIG_DIR = (Join-Path $InstallDir "config")
    BACKUP_DIR = $Backups; DATA_DIR = (Join-Path $InstallDir "empty"); PORT = "$WebPort"; PORT_RANGE = $PortRange
    LISTEN_HOST = "127.0.0.1"; LISTEN_PORT = "$HelperPort"; AGENT_URL = "http://127.0.0.1:$HelperPort"; AGENT_TOKEN = $Token
    EVENTS_FILE = (Join-Path $InstallDir "config\helper-events.json"); HELPER_CONTAINER = "Blockwarden Helper"; PORTAL_CONTAINER = "Blockwarden"
    RCON_HOST = "127.0.0.1"
}
$settings | ConvertTo-Json | Set-Content -Encoding UTF8 $EnvFile
# Only you (and administrators) can read it: it holds the helper secret.
icacls $EnvFile /inheritance:r /grant:r "${User}:(R,W)" "*S-1-5-32-544:(F)" "*S-1-5-18:(F)" | Out-Null

# Small start scripts the background tasks run. They load the settings, then start Python.
$runner = @'
param([ValidateSet("helper","web")][string]$What)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$s = Get-Content (Join-Path $here "blockwarden.env.json") -Raw | ConvertFrom-Json
$s.PSObject.Properties | ForEach-Object { [Environment]::SetEnvironmentVariable($_.Name, [string]$_.Value, "Process") }
$py = Join-Path $here "venv\Scripts\python.exe"
Set-Location $here
$log = Join-Path $here "config\$What.log"
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) { Move-Item -Force $log "$log.1" }
if ($What -eq "helper") {
    & $py -I (Join-Path $here "helper\helper.py") *>> $log
} else {
    & $py -m uvicorn app.hub:app --host 0.0.0.0 --port $s.PORT --no-server-header *>> $log
}
'@
Set-Content -Encoding UTF8 (Join-Path $InstallDir "run.ps1") $runner

# ---------- background tasks ----------
Title "Setting up the background tasks"
Say "They run as $User. Windows asks for your password once so they can start before you sign in."
$cred = Get-Credential -UserName $User -Message "Your Windows password, so Blockwarden can start with Windows"
$plain = $cred.GetNetworkCredential().Password
$taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
foreach ($t in @(@{ Name = "Blockwarden Helper"; What = "helper" }, @{ Name = "Blockwarden"; What = "web" })) {
    if (Get-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $t.Name -Confirm:$false
    }
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $InstallDir `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $InstallDir 'run.ps1')`" -What $($t.What)"
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $t.Name -Action $action -Trigger $trigger -Settings $taskSettings `
        -User $User -Password $plain -RunLevel Limited | Out-Null
}
$plain = $null
Start-ScheduledTask -TaskName "Blockwarden Helper"
Start-Sleep -Seconds 2
Start-ScheduledTask -TaskName "Blockwarden"
Say "Started."

# ---------- firewall ----------
if ((Ask "Let other computers on your network reach the web page and game ports? (y/n)" "y") -eq "y") {
    Get-NetFirewallRule -DisplayName "Blockwarden*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName "Blockwarden web page" -Direction Inbound -Protocol TCP -LocalPort $WebPort -Action Allow -Profile Private | Out-Null
    New-NetFirewallRule -DisplayName "Blockwarden game ports" -Direction Inbound -Protocol TCP -LocalPort $PortRange -Action Allow -Profile Private | Out-Null
    Say "Allowed on private networks (home Wi-Fi). Friends outside your home also need these ports forwarded on your router."
}

# ---------- first account ----------
$db = Join-Path $InstallDir "config\portal.db"
if (-not (Test-Path $db)) {
    Title "Your account"
    $name = Ask "Choose a username" "admin"
    $env:CONFIG_DIR = Join-Path $InstallDir "config"
    Push-Location $InstallDir
    & $VPy -m app.cli adduser $name
    Pop-Location
}

Title "Done"
Say "Open http://localhost:$WebPort and add a server."
Say "Logs are in $(Join-Path $InstallDir 'config'). To remove Blockwarden, run uninstall.ps1 in this folder."
