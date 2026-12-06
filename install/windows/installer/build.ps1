<#
  Builds Blockwarden-Setup-<version>.exe. Runs on GitHub's Windows machines (see
  .github/workflows/windows-installer.yml), or on any Windows PC with Python 3.13 and Inno Setup 6:

      powershell -ExecutionPolicy Bypass -File install\windows\installer\build.ps1

  The setup program carries its own copy of Python (the official "embeddable" build from python.org)
  with Blockwarden's packages, so the people installing it don't need Python.
#>
param(
    [string]$PythonVersion = "",          # e.g. 3.13.9; default: the Python running this script, if python.org has its embeddable build
    [string]$FallbackPython = "3.13.5"    # a 3.13 release known to have an embeddable build
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Here = $PSScriptRoot
$Root = (Resolve-Path (Join-Path $Here "..\..\..")).Path
$Build = Join-Path $Here "build"
$Out = Join-Path $Here "Output"

$Version = (Select-String -Path (Join-Path $Root "portal\app\config.py") -Pattern '^APP_VERSION = "(.+)"').Matches[0].Groups[1].Value
Write-Host "Building Blockwarden $Version"

if (Test-Path $Build) { Remove-Item -Recurse -Force $Build }
New-Item -ItemType Directory -Force -Path $Build, $Out | Out-Null

# ---------- Python (embeddable) ----------
if (-not $PythonVersion) { $PythonVersion = (python -c "import platform; print(platform.python_version())").Trim() }
$zip = Join-Path $env:TEMP "python-embed.zip"
$got = $false
foreach ($v in @($PythonVersion, $FallbackPython)) {
    $url = "https://www.python.org/ftp/python/$v/python-$v-embed-amd64.zip"
    try { Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing; $PythonVersion = $v; $got = $true; break }
    catch { Write-Host "No embeddable Python at $url" }
}
if (-not $got) { throw "Couldn't download an embeddable Python." }
$Py = Join-Path $Build "python"
Expand-Archive -Path $zip -DestinationPath $Py -Force
Write-Host "Python $PythonVersion"
$tag = ($PythonVersion.Split(".")[0..1] -join "")          # 3.13.5 -> 313
# The embeddable build ignores PYTHONPATH and the current folder; list what it may import from:
# its own files, the packages below, and the install folder (for Blockwarden's "app" package).
Set-Content -Encoding ASCII (Join-Path $Py "python$tag._pth") @"
python$tag.zip
.
Lib\site-packages
..
import site
"@

# ---------- packages ----------
$site = Join-Path $Py "Lib\site-packages"
New-Item -ItemType Directory -Force -Path $site | Out-Null
$short = ($PythonVersion.Split(".")[0..1] -join ".")
python -m pip install --disable-pip-version-check --no-compile --only-binary=:all: --platform win_amd64 `
    --python-version $short --implementation cp --target $site -r (Join-Path $Root "portal\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip failed" }

# ---------- Blockwarden ----------
Copy-Item -Recurse (Join-Path $Root "portal\app") (Join-Path $Build "app")
Copy-Item -Recurse (Join-Path $Root "portal\static") (Join-Path $Build "static")
New-Item -ItemType Directory -Force -Path (Join-Path $Build "helper") | Out-Null
Copy-Item (Join-Path $Root "helper\helper.py") (Join-Path $Build "helper\helper.py")
Copy-Item (Join-Path $Root "LICENSE") (Join-Path $Build "LICENSE.txt")
Get-ChildItem -Path $Build -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Get-ChildItem -Path $Build -Recurse -Directory -Filter "tests" | Where-Object { $_.FullName -like "*\app\*" } | Remove-Item -Recurse -Force

# ---------- quick check: the bundled Python can load Blockwarden ----------
$env:CONFIG_DIR = Join-Path $env:TEMP "bw-build-check"
New-Item -ItemType Directory -Force -Path $env:CONFIG_DIR | Out-Null
Push-Location $Build
& (Join-Path $Py "python.exe") -c "import app.hub, app.main, uvicorn, numpy, PIL; print('imports ok')"
$ok = $LASTEXITCODE
Pop-Location
if ($ok -ne 0) { throw "The bundled Python couldn't load Blockwarden." }

# ---------- check: Blockwarden starts on Windows and serves its pages ----------
$check = Join-Path $env:TEMP "bw-run-check"
if (Test-Path $check) { Remove-Item -Recurse -Force $check }
foreach ($d in "config", "servers", "backups", "empty", "logs") { New-Item -ItemType Directory -Force -Path (Join-Path $check $d) | Out-Null }
$settings = Join-Path $check "blockwarden.json"
@{ CONTROL = "process"; SERVERS_ROOT = "$check\servers"; SERVERS_DIR = "$check\servers"; CONFIG_DIR = "$check\config"
   BACKUP_DIR = "$check\backups"; DATA_DIR = "$check\empty"; LOG_DIR = "$check\logs"; PORT = "8797"; HOST = "127.0.0.1"
   LISTEN_HOST = "127.0.0.1"; LISTEN_PORT = "8796"; AGENT_URL = "http://127.0.0.1:8796"
   AGENT_TOKEN = "build-check-token-0123456789abcdef0123"; EVENTS_FILE = "$check\config\events.json" } |
    ConvertTo-Json | Set-Content -Encoding UTF8 $settings
$pyexe = Join-Path $Py "python.exe"
$launcher = Join-Path $Here "launcher.py"
Copy-Item $launcher (Join-Path $Build "launcher.py")
$procs = foreach ($what in "helper", "web") {
    Start-Process -FilePath $pyexe -ArgumentList "-X", "utf8", "`"$(Join-Path $Build 'launcher.py')`"", "`"$settings`"", $what -WorkingDirectory $Build -PassThru -WindowStyle Hidden
}
$failed = $null
try {
    $up = $false
    for ($i = 0; $i -lt 60 -and -not $up; $i++) {
        Start-Sleep -Seconds 1
        try { Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8797/healthz" -TimeoutSec 3 | Out-Null; $up = $true } catch { }
    }
    if (-not $up) { $failed = "Blockwarden didn't start" }
    else {
        $paths = [System.Collections.Generic.List[string]]@("/", "/api/auth")
        for ($n = 0; $n -lt $paths.Count; $n++) {
            $path = $paths[$n]
            try {
                $r = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8797$path" -TimeoutSec 15
                Write-Host "GET $path -> $($r.StatusCode)"
                if ($path -eq "/") {   # then the page's own stylesheet and script
                    [regex]::Matches($r.Content, '/static/bundle\.[A-Za-z0-9]+\.(css|js)') | ForEach-Object { $paths.Add($_.Value) }
                    if ($paths.Count -lt 4) { $failed = "The page doesn't link its stylesheet and script"; break }
                }
            } catch { $failed = "GET $path failed: $($_.Exception.Message)"; break }
        }
    }
} finally {
    $procs | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$Build*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
if ($failed) {
    Get-ChildItem (Join-Path $check "logs") -Filter *.log | ForEach-Object { Write-Host "----- $($_.Name)"; Get-Content $_.FullName -Tail 60 }
    throw $failed
}
Remove-Item (Join-Path $Build "launcher.py")
Write-Host "Blockwarden ran on Windows and served its pages"

# ---------- the setup program ----------
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    Write-Host "Installing Inno Setup"
    choco install innosetup --no-progress -y | Out-Null
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
}
& $iscc "/DAppVersion=$Version" "/DBuildDir=$Build" "/O$Out" (Join-Path $Here "blockwarden.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-ChildItem $Out
