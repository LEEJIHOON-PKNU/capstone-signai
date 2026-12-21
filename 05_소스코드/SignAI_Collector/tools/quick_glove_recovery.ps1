param(
  [int]$TimeoutSeconds = 180,
  [switch]$NoWait
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$PlatformIO = Join-Path $Root ".venv\Scripts\platformio.exe"
$Esptool = Join-Path $Root ".platformio\packages\tool-esptoolpy\esptool.py"
$Recover = Join-Path $Root "tools\recover_right_glove.ps1"
$Diagnose = Join-Path $Root "tools\diagnose_right_glove.py"
$PrebuiltUf2 = Join-Path $Root ".pio\build\right_glove\right_glove_tinyuf2_app0.uf2"

if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }
if (-not (Test-Path -LiteralPath $PlatformIO)) { throw "PlatformIO not found: $PlatformIO" }
if (-not (Test-Path -LiteralPath $Esptool)) { throw "esptool.py not found: $Esptool" }
if (-not (Test-Path -LiteralPath $Recover)) { throw "Recovery script not found: $Recover" }
if (-not (Test-Path -LiteralPath $Diagnose)) { throw "Diagnostic script not found: $Diagnose" }

function Get-Uf2BootloaderDrive {
  $volume = Get-Volume | Where-Object {
    $_.FileSystemLabel -eq "FTHRS3BOOT" -and $_.DriveLetter
  } | Select-Object -First 1
  if ($volume) { return ("{0}:\" -f $volume.DriveLetter) }
  return ""
}

function Get-SerialPorts {
  @'
from serial.tools import list_ports
for p in list_ports.comports(include_links=True):
    vid = "" if p.vid is None else f"{p.vid:04X}"
    pid = "" if p.pid is None else f"{p.pid:04X}"
    print(f"{p.device}|{vid}|{pid}|{p.description}|{p.hwid}")
'@ | & $Python -
}

function Select-RightAppPort {
  foreach ($line in Get-SerialPorts) {
    $parts = $line -split "\|", 5
    if ($parts[1] -eq "239A" -and $parts[2] -eq "811B") { return $parts[0] }
  }
  return ""
}

function Select-RomBootloaderPort {
  foreach ($line in Get-SerialPorts) {
    $parts = $line -split "\|", 5
    if ($parts[1] -eq "303A" -and $parts[2] -eq "1001") { return $parts[0] }
  }
  return ""
}

function Select-LeftDebugPort {
  foreach ($line in Get-SerialPorts) {
    $parts = $line -split "\|", 5
    if ($parts[1] -eq "1A86" -and $parts[2] -eq "55D4") { return $parts[0] }
  }
  return ""
}

function Wait-ForRomBootloaderPort {
  param([int]$Seconds)
  $deadline = (Get-Date).AddSeconds($Seconds)
  $lastNotice = (Get-Date).AddSeconds(-30)
  while ((Get-Date) -lt $deadline) {
    $port = Select-RomBootloaderPort
    if ($port) { return $port }
    if (((Get-Date) - $lastNotice).TotalSeconds -ge 10) {
      Write-Host "Waiting for ESP32-S3 ROM bootloader port..."
      $lastNotice = Get-Date
    }
    Start-Sleep -Milliseconds 500
  }
  return ""
}

function Wait-ForRightTarget {
  param([int]$Seconds)
  $deadline = (Get-Date).AddSeconds($Seconds)
  $lastNotice = (Get-Date).AddSeconds(-30)
  while ((Get-Date) -lt $deadline) {
    $drive = Get-Uf2BootloaderDrive
    if ($drive) { return [pscustomobject]@{ Type = "uf2"; Value = $drive } }
    $port = Select-RightAppPort
    if ($port) { return [pscustomobject]@{ Type = "app"; Value = $port } }
    $romPort = Select-RomBootloaderPort
    if ($romPort) { return [pscustomobject]@{ Type = "rom"; Value = $romPort } }
    if (((Get-Date) - $lastNotice).TotalSeconds -ge 10) {
      Write-Host "Waiting for right glove USB/app/bootloader/ROM..."
      $lastNotice = Get-Date
    }
    Start-Sleep -Milliseconds 500
  }
  return $null
}

function Wait-ForRightAppPort {
  param([int]$Seconds)
  $deadline = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $deadline) {
    $port = Select-RightAppPort
    if ($port) { return $port }
    Start-Sleep -Milliseconds 500
  }
  return ""
}

function Invoke-RightDiagnose {
  param([string]$Port)
  Write-Host "Diagnosing right glove stream on $Port..."
  & $Python $Diagnose --port $Port --seconds 5
  return $LASTEXITCODE
}

function Restore-FromRomBootloader {
  param([string]$Port)
  Write-Host "ROM bootloader detected on $Port"
  Write-Host "Building right_glove firmware before full ROM upload..."
  Push-Location -LiteralPath $Root
  try {
    & $PlatformIO run -e right_glove
    $code = $LASTEXITCODE
  } finally {
    Pop-Location
  }
  if ($code -ne 0) { return $code }

  $buildDir = Join-Path $Root ".pio\build\right_glove"
  $bootloader = Join-Path $Root ".platformio\packages\framework-arduinoespressif32\variants\adafruit_feather_esp32s3\bootloader-tinyuf2.bin"
  $partitions = Join-Path $buildDir "partitions.bin"
  $bootApp0 = Join-Path $Root ".platformio\packages\framework-arduinoespressif32\tools\partitions\boot_app0.bin"
  $tinyUf2 = Join-Path $Root ".platformio\packages\framework-arduinoespressif32\variants\adafruit_feather_esp32s3\tinyuf2.bin"
  $firmware = Join-Path $buildDir "firmware.bin"
  foreach ($path in @($bootloader, $partitions, $bootApp0, $tinyUf2, $firmware)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "Flash image missing: $path" }
  }

  Write-Host "Uploading complete right_glove firmware through esptool no-reset path..."
  & $Python $Esptool --chip esp32s3 --port $Port --baud 115200 --before no_reset --after hard_reset write_flash -z --flash_mode dio --flash_freq 80m --flash_size 4MB 0x0000 $bootloader 0x8000 $partitions 0xe000 $bootApp0 0x2d0000 $tinyUf2 0x10000 $firmware
  $code = $LASTEXITCODE
  if ($code -ne 0) { return $code }

  Write-Host "Upload complete. Waiting for right app serial..."
  $appPort = Wait-ForRightAppPort -Seconds 45
  if ($appPort) {
    return (Invoke-RightDiagnose -Port $appPort)
  }

  Write-Host "Upload finished, but the right app serial port did not appear."
  Write-Host "Tap RESET once without holding BOOT, or unplug/replug the right glove, then rerun Quick_Glove_Recovery.bat."
  return 2
}

function Wait-AndRestore-FromRomBootloader {
  param([int]$Seconds)
  Write-Host "Put the right glove into ESP32-S3 ROM bootloader mode:"
  Write-Host "  1. Hold BOOT."
  Write-Host "  2. Tap RESET once."
  Write-Host "  3. Release BOOT after the USB sound or a new COM port appears."
  $romPort = Wait-ForRomBootloaderPort -Seconds $Seconds
  if (-not $romPort) {
    Write-Host "Timed out waiting for ESP32-S3 ROM bootloader. Check USB cable/port and BOOT button."
    return 2
  }
  return (Restore-FromRomBootloader -Port $romPort)
}

function Restore-FromUf2Drive {
  param([string]$Drive)
  if (Test-Path -LiteralPath $PrebuiltUf2) {
    $target = Join-Path $Drive "RIGHTAPP0.UF2"
    Write-Host "FTHRS3BOOT detected at $Drive"
    Write-Host "Copying prebuilt TinyUF2 app image to $target"
    Copy-Item -LiteralPath $PrebuiltUf2 -Destination $target -Force
    Start-Sleep -Seconds 6
  } else {
    Write-Host "Prebuilt TinyUF2 image is missing. Falling back to full recovery build."
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Recover -TimeoutSeconds 60
    return $LASTEXITCODE
  }

  $port = Wait-ForRightAppPort -Seconds 30
  if ($port) {
    return (Invoke-RightDiagnose -Port $port)
  }

  Write-Host "UF2 copy finished, but the right app serial port did not appear."
  Write-Host "Falling back to ROM bootloader full upload."
  return (Wait-AndRestore-FromRomBootloader -Seconds $TimeoutSeconds)
}

Write-Host "SignAI quick glove recovery"
Write-Host ("Time: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))

$drive = Get-Uf2BootloaderDrive
if ($drive) {
  exit (Restore-FromUf2Drive -Drive $drive)
}

$rightPort = Select-RightAppPort
if ($rightPort) {
  $diagnoseCode = Invoke-RightDiagnose -Port $rightPort
  if ($diagnoseCode -eq 0) {
    Write-Host "Right glove stream is ready."
    exit 0
  }
  Write-Host "Right app port exists, but stream check failed. Re-uploading firmware."
  & powershell -NoProfile -ExecutionPolicy Bypass -File $Recover -Port $rightPort -TimeoutSeconds 60
  exit $LASTEXITCODE
}

$leftPort = Select-LeftDebugPort
if ($leftPort) {
  Write-Host "Left glove is visible on $leftPort."
}
Write-Host "Right glove is not visible as app serial or FTHRS3BOOT."

if ($NoWait) {
  Write-Host "NoWait was set, exiting without waiting."
  exit 2
}

Write-Host "Press RESET once on the right glove, or unplug/replug its USB cable."
Write-Host "If the same no-COM state repeats, hold BOOT, tap RESET, then release BOOT after a USB sound."
Write-Host "This window will catch FTHRS3BOOT, the app port, or ESP32-S3 ROM for $TimeoutSeconds seconds."
$target = Wait-ForRightTarget -Seconds $TimeoutSeconds
if (-not $target) {
  Write-Host "Timed out waiting for the right glove. Check cable, hub, board power, and BOOT button state."
  exit 2
}
if ($target.Type -eq "uf2") {
  exit (Restore-FromUf2Drive -Drive $target.Value)
}
if ($target.Type -eq "rom") {
  exit (Restore-FromRomBootloader -Port $target.Value)
}

$diagnoseCode = Invoke-RightDiagnose -Port $target.Value
if ($diagnoseCode -eq 0) {
  Write-Host "Right glove stream is ready."
  exit 0
}

Write-Host "App port appeared, but stream check failed. Running full firmware recovery."
& powershell -NoProfile -ExecutionPolicy Bypass -File $Recover -Port $target.Value -TimeoutSeconds 60
exit $LASTEXITCODE
