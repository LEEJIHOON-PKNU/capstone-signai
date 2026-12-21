# Glove bootloader recovery note

## Fast path

Run this from `D:\SignAI_Collector`:

```bat
Quick_Glove_Recovery.bat
```

What it does:

- If `FTHRS3BOOT` is already visible, it copies the prebuilt right-glove TinyUF2 image.
- If that UF2 copy exits bootloader but no right app COM port appears, it now falls back to ESP32-S3 ROM bootloader full upload.
- If the right app serial port is visible, it runs the 30-column stream diagnostic first.
- If only the left glove is visible, it waits for the right glove. Press right-glove `RESET` once or unplug/replug USB while the window is waiting.

## Important finding

The Adafruit Feather ESP32-S3 TinyUF2 drive used here expects UF2 app blocks to start at address `0x0`, not flash address `0x10000`.

This is why generic ESP32 UF2 files made with `0x10000 firmware.bin` can copy without fixing the board. The working app image is:

```text
D:\SignAI_Collector\.pio\build\right_glove\right_glove_tinyuf2_app0.uf2
```

It is generated from:

```text
D:\SignAI_Collector\.pio\build\right_glove\firmware.bin
```

## Expected ports

- Right glove normal app: either `VID_239A PID_811B` or ESP32-S3 USB-Serial/JTAG `VID_303A PID_1001` when it emits valid 30-column CSV frames. On this PC it is currently `COM7`.
- Right glove bootloader: `FTHRS3BOOT` drive, Adafruit Feather ESP32-S3
- Left glove debug/module: `VID_1A86 PID_55D4`, currently seen as `COM10` on this PC

The web collector needs the right glove app stream, because the right module prints the combined 30-column CSV. If only the left debug COM port is visible, the web diagnostic will show `invalid_stream` or `no_stream` from `# left_debug ...`, and dataset collection is not ready.

## When UF2 exits but no COM appears

Use the ROM bootloader fallback:

1. Run `Quick_Glove_Recovery.bat`.
2. When it says to enter ROM bootloader mode, hold right-glove `BOOT`.
3. Tap `RESET` once.
4. Release `BOOT` after a new COM port appears or after the USB sound.

The expected ROM upload port is `VID_303A PID_1001`. The script then runs PlatformIO full upload for `right_glove`, including bootloader/partitions/app/TinyUF2 extras.

## Current incident record

2026-06-04:

- Existing dataset validation passed: 155 CSV files, 155 valid sessions, 0 invalid sessions, active target progress 155/155.
- Quick model sanity check passed at 93.3% accuracy (14/15 test sessions).
- The collector saw only the left debug port `COM10` (`VID_1A86 PID_55D4`) and no right app serial port.
- `FTHRS3BOOT` appeared once. `right_glove` was rebuilt and `right_glove_tinyuf2_app0.uf2` was copied as `RIGHTAPP0.UF2`.
- After UF2 copy, `FTHRS3BOOT` disappeared but the right app serial port (`VID_239A PID_811B`) did not enumerate.
- `tools/recover_right_glove.ps1` was fixed so TinyUF2 generation logs no longer corrupt the returned UF2 path.
- `tools/recover_right_glove.ps1` was also extended to handle ESP32-S3 ROM bootloader (`VID_303A PID_1001`) with a full esptool upload path.
- The ROM upload path initially failed with `--before no_reset`; `--before default_reset` was verified with `chip_id` and used for full upload.
- After full upload, the right glove remained on `COM7` (`VID_303A PID_1001`) but emitted valid 30-column CSV frames, so the web collector and diagnostic scripts now treat that port as `esp32s3_usb_serial_jtag`.
- Test recording through the web API reached `needs_review` with 208 rows and `quality_ok=true`; the test job was discarded so no extra CSV was added.

2026-05-29:

- Right glove entered `FTHRS3BOOT`.
- `INFO_UF2.TXT` reported `Adafruit Feather ESP32-S3`.
- Rebuilt `right_glove` firmware with PlatformIO.
- UF2 generated at flash address `0x10000` did not recover the board.
- Parsed `CURRENT.UF2`; family id was `0xC47E5767`, payload blocks were 256 bytes, addresses started at `0x0`.
- Regenerated UF2 with address `0x0`, `--md5-disable`, `--chunk-size 256`.
- Copying that UF2 made `FTHRS3BOOT` disappear.
- After that, Windows did not enumerate the right app port; only left `COM15` remained visible. Hardware reset/replug is required before software can continue.
- `Quick_Glove_Recovery.bat` was added. It caught `FTHRS3BOOT`, copied `RIGHTAPP0.UF2`, and again the bootloader disappeared without a right app COM port appearing. Present USB devices still showed only left `COM15`, so the remaining fault is USB re-enumeration/power/cable/board reset state, not the 30-column collector code.

## Left flex observation

Left raw flex values above 1000 are not automatically bad. Raw ADC baselines can sit around 1000-2000.

Observed without intentional touch:

- `L_F2`: around 1935-1998, stable high baseline.
- `L_F5`: around 1531-1691, stable high baseline.
- `L_F4`: around 1050-1147, but previously dropped to 0 in some frames.
- `L_F3`: often 0 or unstable; currently excluded from training.

The actual problem to inspect is intermittent 0 drops, especially on `L_F4`, because that points to wiring/contact/ADC input instability more than a high baseline.
