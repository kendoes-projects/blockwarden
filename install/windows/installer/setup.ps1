<#
  Run by Blockwarden's Windows installer (Blockwarden-Setup.exe) after copying the files, and by its
  uninstaller. Not meant to be run by hand, though it's safe to: running it again repairs the setup.

    setup.ps1 -AppDir <install folder> -DataDir <data folder> -Port 8787 [-AccountFile <file>] [-Firewall]
    setup.ps1 -Uninstall
#>
param(
    [string]$AppDir = $PSScriptRoot,
    [string]$DataDir = "C:\Blockwarden",
    [int]$Port = 8787,
    [string]$PortRange = "25565-25600",
    [string]$AccountFile = "",
    [switch]$Firewall,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"
$Tasks = @("Blockwarden Helper", "Blockwarden")
$LogFile = Join-Path $env:TEMP "blockwarden-setup.log"
function Log($text) { Add-Content -Path $LogFile -Value ("[{0}] {1}" -f (Get-Date -Format s), $text) }

function Remove-Tasks {
    foreach ($name in $Tasks) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Log "removed task $name"
        }
    }
    # The panel's own copies (one per server) end with it; make sure none are left holding files.
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($AppDir, [StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

try {
    if ($Uninstall) {
        Remove-Tasks
        Get-NetFirewallRule -DisplayName "Blockwarden*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        Log "uninstalled (data kept)"
        exit 0
    }

    # The account the tasks run as: whoever is signed in at the screen (the installer itself runs elevated).
    $User = (Get-CimInstance Win32_ComputerSystem).UserName
    if (-not $User) { $User = "$env:USERDOMAIN\$env:USERNAME" }
    Log "setting up for $User in $DataDir"

    $Py = Join-Path $AppDir "python\python.exe"
    $PyW = Join-Path $AppDir "python\pythonw.exe"
    $Config = Join-Path $DataDir "config"
    $Servers = Join-Path $DataDir "servers"
    $Backups = Join-Path $DataDir "backups"
    $Logs = Join-Path $DataDir "logs"
    foreach ($d in @($DataDir, $Config, $Servers, $Backups, $Logs, (Join-Path $DataDir "empty"))) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
    # The user owns their servers and settings.
    icacls $DataDir /grant "${User}:(OI)(CI)M" /T /Q | Out-Null

    $SettingsFile = Join-Path $DataDir "blockwarden.json"
    $saved = @{}
    if (Test-Path $SettingsFile) { (Get-Content $SettingsFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $saved[$_.Name] = $_.Value } }
    $Token = if ($saved.AGENT_TOKEN) { $saved.AGENT_TOKEN } else { -join ((1..48) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) }) }
    $HelperPort = if ($saved.LISTEN_PORT) { $saved.LISTEN_PORT } else { "8786" }
    $settings = [ordered]@{
        CONTROL = "process"; SERVERS_ROOT = $Servers; SERVERS_DIR = $Servers; CONFIG_DIR = $Config; BACKUP_DIR = $Backups
        DATA_DIR = (Join-Path $DataDir "empty"); LOG_DIR = $Logs; PORT = "$Port"; PORT_RANGE = $PortRange
        LISTEN_HOST = "127.0.0.1"; LISTEN_PORT = "$HelperPort"; AGENT_URL = "http://127.0.0.1:$HelperPort"; AGENT_TOKEN = $Token
        EVENTS_FILE = (Join-Path $Config "helper-events.json"); HELPER_CONTAINER = "Blockwarden Helper"; PORTAL_CONTAINER = "Blockwarden"
        RCON_HOST = "127.0.0.1"
    }
    $settings | ConvertTo-Json | Set-Content -Encoding UTF8 $SettingsFile
    # Only this user, administrators and Windows itself can read it: it holds the helper's secret.
    icacls $SettingsFile /inheritance:r /grant:r "${User}:(R)" "*S-1-5-32-544:(F)" "*S-1-5-18:(F)" | Out-Null

    # First account (only on a new install; the file is deleted straight away)
    if ($AccountFile -and (Test-Path $AccountFile)) {
        $lines = Get-Content $AccountFile
        Remove-Item -Force $AccountFile
        if (-not (Test-Path (Join-Path $Config "portal.db")) -and $lines.Count -ge 2) {
            $env:CONFIG_DIR = $Config
            Push-Location $AppDir
            $lines[1] | & $Py -m app.cli adduser $lines[0] 2>&1 | ForEach-Object { Log "adduser: $_" }
            Pop-Location
            Remove-Item Env:\CONFIG_DIR
        }
    }
    # The data folder's files were made by the installer (an administrator): hand them to the user.
    icacls $DataDir /setowner "$User" /T /Q | Out-Null

    # Background tasks: start with Windows, run as the user (no password stored), restart if they stop
    Remove-Tasks
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType S4U -RunLevel Limited
    $taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    $launcher = Join-Path $AppDir "launcher.py"
    foreach ($t in @(@{ Name = "Blockwarden Helper"; What = "helper"; About = "Starts, stops and watches your Minecraft servers" },
                     @{ Name = "Blockwarden"; What = "web"; About = "Blockwarden's web page" })) {
        $action = New-ScheduledTaskAction -Execute $PyW -Argument "-X utf8 `"$launcher`" `"$SettingsFile`" $($t.What)" -WorkingDirectory $AppDir
        Register-ScheduledTask -TaskName $t.Name -Description $t.About -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) `
            -Principal $principal -Settings $taskSettings | Out-Null
        Log "registered task $($t.Name)"
    }

    if ($Firewall) {
        Get-NetFirewallRule -DisplayName "Blockwarden*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        New-NetFirewallRule -DisplayName "Blockwarden web page" -Direction Inbound -Protocol TCP -LocalPort $Port -Action Allow -Profile Private | Out-Null
        New-NetFirewallRule -DisplayName "Blockwarden game ports" -Direction Inbound -Protocol TCP -LocalPort $PortRange -Action Allow -Profile Private | Out-Null
        Log "firewall rules added"
    }

    Start-ScheduledTask -TaskName "Blockwarden Helper"
    Start-Sleep -Seconds 2
    Start-ScheduledTask -TaskName "Blockwarden"
    # Wait (up to a minute) for the web page, so "Open Blockwarden" at the end works straight away
    for ($i = 0; $i -lt 60; $i++) {
        try { Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port/healthz" -TimeoutSec 2 | Out-Null; Log "web page is up"; break }
        catch { Start-Sleep -Seconds 1 }
    }
    exit 0
} catch {
    Log "FAILED: $($_.Exception.Message)"
    Write-Error $_
    exit 1
}
