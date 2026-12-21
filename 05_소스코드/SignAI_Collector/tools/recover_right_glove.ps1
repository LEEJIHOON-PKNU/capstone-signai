param(
  [string]$Port = "",
  [switch]$WaitForBootloader,
  [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
$FallbackRoot = "D:\SignAI_Collector"
if (-not (Test-Path -LiteralPath (Join-Path $Root ".venv\Scripts\platformio.exe")) -and
    (Test-Path -LiteralPath (Join-Path $FallbackRoot ".venv\Scripts\platformio.exe"))) {
  $Root = $FallbackRoot
}
$PlatformIO = Join-Path $Root ".venv\Scripts\platformio.exe"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Esptool = Join-Path $Root ".platformio\packages\tool-esptoolpy\esptool.py"
$FirmwareUploaded = $false

if (-not (Test-Path -LiteralPath $PlatformIO)) {
  throw "PlatformIO not found: $PlatformIO"
}
if (-not (Test-Path -LiteralPath $Python)) {
  throw "Python not found: $Python"
}

function Get-Uf2BootloaderDrive {
  $volume = Get-Volume | Where-Object {
    $_.FileSystemLabel -eq "FTHRS3BOOT" -and $_.DriveLetter
  } | Select-Object -First 1
  if ($volume) {
    return ("{0}:\" -f $volume.DriveLetter)
  }
  return ""
}

function Get-SignAiPorts {
  @'
from serial.tools import list_ports
for p in list_ports.comports(include_links=True):
    vid = "" if p.vid is None else f"{p.vid:04X}"
    pid = "" if p.pid is None else f"{p.pid:04X}"
    print(f"{p.device}|{vid}|{pid}|{p.description}|{p.hwid}")
'@ | & $Python -
}

function Show-Ports {
  Write-Host "Detected serial ports:"
  $ports = Get-SignAiPorts
  if (-not $ports) {
    Write-Host "  (none)"
    return
  }
  foreach ($line in $ports) {
    $parts = $line -split "\|", 5
    Write-Host ("  {0}  VID={1} PID={2}  {3}" -f $parts[0], $parts[1], $parts[2], $parts[3])
  }
}

function Select-SignAiPort {
  param([switch]$BootloaderOnly)
  $ports = Get-SignAiPorts
  $candidates = @()
  foreach ($line in $ports) {
    $parts = $line -split "\|", 5
    $device = $parts[0]
    $vid = $parts[1]
    $pidValue = $parts[2]
    if ($vid -eq "239A" -or $vid -eq "303A") {
      if ($BootloaderOnly -and -not ($pidValue -in @("811C", "011B", "1001"))) {
        continue
      }
      $score = 10
      if ($pidValue -in @("811C", "011B", "1001")) { $score += 20 }
      if ($pidValue -eq "811B") { $score += 5 }
      $candidates += [pscustomobject]@{ Device = $device; Score = $score; Pid = $pidValue }
    }
  }
  $selected = $candidates | Sort-Object -Property Score,Device -Descending | Select-Object -First 1
  if ($selected) { return $selected.Device }
  return ""
}

function Select-SignAiAppPort {
  $ports = Get-SignAiPorts
  foreach ($line in $ports) {
    $parts = $line -split "\|", 5
    if ($parts[1] -eq "239A" -and $parts[2] -eq "811B") {
      return $parts[0]
    }
  }
  return ""
}

function Get-PortIdentity {
  param([string]$Device)
  foreach ($line in Get-SignAiPorts) {
    $parts = $line -split "\|", 5
    if ($parts[0] -eq $Device) {
      return [pscustomobject]@{ Device = $parts[0]; Vid = $parts[1]; Pid = $parts[2]; Description = $parts[3] }
    }
  }
  return $null
}

function Test-RomBootloaderPort {
  param([string]$Device)
  $identity = Get-PortIdentity -Device $Device
  return [bool]($identity -and $identity.Vid -eq "303A" -and $identity.Pid -eq "1001")
}

function Wait-ForPort {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    $selected = Select-SignAiPort -BootloaderOnly
    if ($selected) { return $selected }
    Start-Sleep -Milliseconds 500
  }
  return ""
}

function Wait-ForRecoveryTarget {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    $drive = Get-Uf2BootloaderDrive
    if ($drive) {
      return [pscustomobject]@{ Type = "uf2"; Value = $drive }
    }
    $appPort = Select-SignAiAppPort
    if ($appPort) {
      return [pscustomobject]@{ Type = "app"; Value = $appPort }
    }
    foreach ($line in Get-SignAiPorts) {
      $parts = $line -split "\|", 5
      if ($parts[1] -eq "303A" -and $parts[2] -eq "1001") {
        return [pscustomobject]@{ Type = "rom"; Value = $parts[0] }
      }
      if ($parts[1] -eq "239A" -and ($parts[2] -in @("811C", "011B"))) {
        return [pscustomobject]@{ Type = "serial"; Value = $parts[0] }
      }
    }
    Start-Sleep -Milliseconds 500
  }
  return $null
}

function Wait-ForAppPort {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    $selected = Select-SignAiAppPort
    if ($selected) { return $selected }
    Start-Sleep -Milliseconds 500
  }
  return ""
}

function New-RightGloveTinyUf2 {
  if (-not (Test-Path -LiteralPath $Esptool)) {
    throw "esptool.py not found: $Esptool"
  }
  $buildDir = Join-Path $Root ".pio\build\right_glove"
  $firmwareBin = Join-Path $buildDir "firmware.bin"
  if (-not (Test-Path -LiteralPath $firmwareBin)) {
    throw "Firmware binary not found: $firmwareBin"
  }
  $uf2 = Join-Path $buildDir "right_glove_tinyuf2_app0.uf2"
  Write-Host "Creating TinyUF2 app image..."
  $output = & $Python $Esptool --chip esp32s3 merge_bin --output $uf2 --format uf2 --md5-disable --chunk-size 256 --flash_mode dio --flash_freq 80m --flash_size 4MB 0x0 $firmwareBin
  $output | ForEach-Object { Write-Host $_ }
  if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
  }
  return $uf2
}

function Upload-Uf2BootloaderDrive {
  param([string]$Drive)
  $uf2 = New-RightGloveTinyUf2
  $target = Join-Path $Drive "RIGHTAPP0.UF2"
  Write-Host "Copying $uf2 to $target..."
  Copy-Item -LiteralPath $uf2 -Destination $target -Force
  Write-Host "UF2 copied. Waiting for the board to restart..."
  Start-Sleep -Seconds 4
}

function Restore-FromRomBootloader {
  param([string]$Port)
  Write-Host "ESP32-S3 ROM bootloader detected on $Port."
  $buildDir = Join-Path $Root ".pio\build\right_glove"
  $bootloader = Join-Path $Root ".platformio\packages\framework-arduinoespressif32\variants\adafruit_feather_esp32s3\bootloader-tinyuf2.bin"
  $partitions = Join-Path $buildDir "partitions.bin"
  $bootApp0 = Join-Path $Root ".platformio\packages\framework-arduinoespressif32\tools\partitions\boot_app0.bin"
  $tinyUf2 = Join-Path $Root ".platformio\packages\framework-arduinoespressif32\variants\adafruit_feather_esp32s3\tinyuf2.bin"
  $firmware = Join-Path $buildDir "firmware.bin"
  foreach ($path in @($bootloader, $partitions, $bootApp0, $tinyUf2, $firmware)) {
    if (-not (Test-Path -LiteralPath $path)) {
      throw "Flash image missing: $path"
    }
  }

  Write-Host "Uploading complete right_glove image through ROM bootloader..."
  & $Python $Esptool --chip esp32s3 --port $Port --baud 115200 --before default_reset --after hard_reset write_flash -z --flash_mode dio --flash_freq 80m --flash_size 4MB 0x0000 $bootloader 0x8000 $partitions 0xe000 $bootApp0 0x2d0000 $tinyUf2 0x10000 $firmware
  if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
  }

  Write-Host "ROM upload complete. Waiting for right glove app serial..."
  $appPort = Wait-ForAppPort
  if (-not $appPort) {
    Write-Host "Upload finished, but the right app serial port did not appear."
    Write-Host "Tap RESET once without holding BOOT, or unplug/replug the right glove, then run Diagnose_Right_Glove.bat."
    exit 2
  }
  $script:Port = $appPort
  $script:FirmwareUploaded = $true
}

Set-Location -LiteralPath $Root

Write-Host "Building right_glove firmware..."
& $PlatformIO run -e right_glove
if ($LASTEXITCODE -ne 0) {
  exit $LASTEXITCODE
}

Show-Ports

$Uf2Drive = Get-Uf2BootloaderDrive
if ($Uf2Drive) {
  Write-Host "Detected FTHRS3BOOT at $Uf2Drive"
  Upload-Uf2BootloaderDrive -Drive $Uf2Drive
  $Port = Wait-ForAppPort
  if (-not $Port) {
    Write-Host ""
    Write-Host "Firmware was copied through UF2, but the right glove app serial port did not appear."
    if (-not $WaitForBootloader) {
      Write-Host "Tap RESET once or unplug/replug the right glove USB cable, then run Diagnose_Right_Glove.bat."
      exit 2
    }
    Write-Host "Now waiting for a right glove app, UF2, or ROM bootloader target."
    Write-Host "If no port appears, hold BOOT, tap RESET once, then release BOOT after the USB sound."
    $target = Wait-ForRecoveryTarget
    if ($target) {
      if ($target.Type -eq "uf2") {
        Write-Host "Detected FTHRS3BOOT at $($target.Value)"
        Upload-Uf2BootloaderDrive -Drive $target.Value
        $Port = Wait-ForAppPort
        if (-not $Port) {
          Write-Host ""
          Write-Host "Firmware was copied through UF2 again, but the right glove app serial port did not appear."
          Write-Host "Use BOOT+RESET to enter ROM bootloader and rerun this script."
          exit 2
        }
      } else {
        if ($target.Type -eq "rom") {
          Restore-FromRomBootloader -Port $target.Value
        } else {
          $Port = $target.Value
        }
      }
    } else {
      Write-Host "Timed out waiting for the right glove recovery target."
      exit 2
    }
  }
}

if (-not $Port) {
  if ($WaitForBootloader) {
    Write-Host ""
    Write-Host "Put the right glove in bootloader mode now:"
    Write-Host "  1. Hold BOOT."
    Write-Host "  2. Tap RESET."
    Write-Host "  3. Release BOOT after a new USB serial port appears."
    Write-Host "If FTHRS3BOOT appears, this script will copy the correct TinyUF2 image automatically."
    Write-Host "Waiting up to $TimeoutSeconds seconds..."
    $target = Wait-ForRecoveryTarget
    if ($target) {
      if ($target.Type -eq "uf2") {
        Write-Host "Detected FTHRS3BOOT at $($target.Value)"
        Upload-Uf2BootloaderDrive -Drive $target.Value
        $Port = Wait-ForAppPort
        if (-not $Port) {
          Write-Host ""
          Write-Host "Firmware was copied through UF2, but the right glove app serial port did not appear."
          Write-Host "Tap RESET once or unplug/replug the right glove USB cable, then run Diagnose_Right_Glove.bat."
          exit 2
        }
      } elseif ($target.Type -eq "rom") {
        Restore-FromRomBootloader -Port $target.Value
      } else {
        $Port = $target.Value
      }
    }
  } else {
    $Port = Select-SignAiPort
  }
}

if (-not $Port) {
  Write-Host "No SignAI/ESP USB serial port was detected."
  Write-Host "Reconnect the right glove USB cable or rerun with -WaitForBootloader."
  exit 2
}

if (-not $FirmwareUploaded -and (Test-RomBootloaderPort -Device $Port)) {
  Restore-FromRomBootloader -Port $Port
}

if (-not $FirmwareUploaded) {
  Write-Host "Uploading right_glove firmware to $Port..."
  & $PlatformIO run -e right_glove -t upload --upload-port $Port
  $code = $LASTEXITCODE
  if ($code -ne 0) {
    Write-Host ""
    Write-Host "Upload failed."
    Write-Host "If the port is visible but not functional, unplug/replug the right glove."
    Write-Host "If upload still fails, rerun this script with -WaitForBootloader and use BOOT+RESET."
    exit $code
  }
}

Write-Host "Upload complete. Waiting for the board to restart..."
Start-Sleep -Seconds 4

$Diagnose = Join-Path $Root "tools\diagnose_right_glove.py"
if (Test-Path -LiteralPath $Diagnose) {
  Write-Host "Checking the 30-column right glove stream..."
  & $Python $Diagnose --port $Port --seconds 5
  if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Firmware uploaded, but the stream check did not pass yet."
    Write-Host "Unplug/replug the right glove, wait a few seconds, then run Diagnose_Right_Glove.bat."
    exit $LASTEXITCODE
  }
}

Write-Host "Right glove stream is ready. Open http://127.0.0.1:9321/ and connect the glove."
