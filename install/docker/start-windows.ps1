# Start Blockwarden on Windows. Easiest: double-click start-windows.bat.
# Needs Docker Desktop, running. The first run writes .env with new secrets, starts the containers
# from compose.yml and asks for your sign-in name and password. The Minecraft server setup comes from
# itzg/docker-minecraft-server (Apache-2.0); see README.md#credits.
Set-Location -LiteralPath $PSScriptRoot

function Stop-Here([string]$Message) {
    Write-Host ''
    Write-Host "Stopped: $Message" -ForegroundColor Red
    Read-Host 'Press Enter to close' | Out-Null
    exit 1
}

# A random 48-character hex string for RCON_PASSWORD and AGENT_TOKEN
function New-Secret {
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $_.ToString('x2') })
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-Here 'Docker Desktop is not installed. Install it, start it, then run this again.'
}
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Stop-Here "Docker isn't running. Start Docker Desktop, wait until it says it's running, then run this again."
}
docker compose version *> $null
if ($LASTEXITCODE -ne 0) {
    Stop-Here 'The Docker Compose plugin is missing. Update Docker Desktop, then run this again.'
}

if (-not (Test-Path '.env')) {
    Write-Host 'Writing .env with new secrets' -ForegroundColor Cyan
    $values = @{
        RCON_PASSWORD = New-Secret
        AGENT_TOKEN   = New-Secret
        PUID          = '1000'   # Docker Desktop shares Windows folders, so these only set the container user
        PGID          = '1000'
    }
    $lines = foreach ($line in Get-Content '.env.example') {
        $key = ($line -split '=', 2)[0]
        if ($values.ContainsKey($key)) { "$key=$($values[$key])" } else { $line }
    }
    [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot '.env'), (($lines -join "`n") + "`n"))
}
New-Item -ItemType Directory -Force -Path 'minecraft-data', 'blockwarden-config', 'backups' | Out-Null

$portLine = Get-Content '.env' | Where-Object { $_ -match '^BW_PORT=' } | Select-Object -Last 1
$port = if ($portLine) { $portLine.Split('=')[1].Trim() } else { '8787' }

Write-Host 'Starting Blockwarden (the first run downloads and builds, so it can take a few minutes)' -ForegroundColor Cyan
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Stop-Here "Docker couldn't start the containers. The messages above say why." }

Write-Host -NoNewline 'Waiting for the panel'
$ready = $false
for ($i = 0; $i -lt 60 -and -not $ready; $i++) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:$port/healthz" -UseBasicParsing -TimeoutSec 3 | Out-Null
        $ready = $true
    } catch {
        Write-Host -NoNewline '.'
        Start-Sleep -Seconds 2
    }
}
Write-Host ''
if (-not $ready) { Stop-Here "The panel didn't answer. Run 'docker compose logs blockwarden' in this folder to see why." }

$users = docker compose exec -T blockwarden python -m app.cli users 2>$null
if (-not $users) {
    Write-Host 'Create your sign-in' -ForegroundColor Cyan
    $name = Read-Host 'Pick a name for yourself'
    if ($name) {
        docker compose exec blockwarden python -m app.cli adduser $name
        if ($LASTEXITCODE -ne 0) { Stop-Here "The account wasn't created. Run start-windows.bat again to retry." }
    }
}

Start-Process "http://localhost:$port"
Write-Host ''
Write-Host "Blockwarden is running at http://localhost:$port" -ForegroundColor Green
Write-Host 'The Minecraft server finishes its first download in a few minutes. To stop everything, run "docker compose down" in this folder.'
Read-Host 'Press Enter to close this window' | Out-Null
