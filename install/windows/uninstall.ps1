<#
  Remove Blockwarden's background tasks and firewall rules. Run in an Administrator PowerShell:
      powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
  Your servers, worlds, backups and Blockwarden's settings are NOT deleted. Stop your servers from the
  web page first, so their worlds are saved.
#>
$ErrorActionPreference = "Stop"
foreach ($name in @("Blockwarden", "Blockwarden Helper")) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "  Removed the task '$name'"
    }
}
Get-NetFirewallRule -DisplayName "Blockwarden*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Write-Host "  Removed the firewall rules"
Write-Host "Blockwarden removed. Delete its folder (for example C:\Blockwarden) to remove your servers and settings too."
