param(
  [int]$TimeoutSeconds = 240
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$QuickRecovery = Join-Path $Root "tools\quick_glove_recovery.ps1"

if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
if (-not (Test-Path -LiteralPath $QuickRecovery)) { throw "Quick recovery not found: $QuickRecovery" }

function Get-RomPort {
  $ports = @'
from serial.tools import list_ports
for p in list_ports.comports(include_links=True):
    vid = "" if p.vid is None else f"{p.vid:04X}"
    pid = "" if p.pid is None else f"{p.pid:04X}"
    print(f"{p.device}|{vid}|{pid}|{p.description}|{p.hwid}")
'@ | & $Python -
  foreach ($line in $ports) {
    $parts = $line -split "\|", 5
    if ($parts[1] -eq "303A" -and $parts[2] -eq "1001") {
      return $parts[0]
    }
  }
  return ""
}

Write-Host "Waiting only for ESP32-S3 ROM bootloader."
Write-Host "Hold BOOT, tap RESET, and keep BOOT held until upload starts."
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$lastNotice = (Get-Date).AddSeconds(-30)
$port = ""
while ((Get-Date) -lt $deadline) {
  $port = Get-RomPort
  if ($port) { break }
  if (((Get-Date) - $lastNotice).TotalSeconds -ge 10) {
    Write-Host "Waiting for VID_303A PID_1001 ROM port..."
    $lastNotice = Get-Date
  }
  Start-Sleep -Milliseconds 400
}

if (-not $port) {
  Write-Host "ROM port not detected."
  exit 2
}

Write-Host "ROM port detected: $port"
& powershell -NoProfile -ExecutionPolicy Bypass -File $QuickRecovery -TimeoutSeconds 60
exit $LASTEXITCODE
