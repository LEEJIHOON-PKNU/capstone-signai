# SignAI glove firmware reference

This folder keeps the firmware contract aligned with the dataset collector:

- Left module reads left sensors and sends a 15-value packet by ESP-NOW.
- Right module reads right sensors, exchanges ESP-NOW packets with the left module, and prints one 30-value CSV frame over USB Serial.
- Both modules include the same `SignAI_Glove_Firmware.h`, `SignAI_Glove_Common.h`, and generated flex calibration table. The tiny left/right wrappers only select the glove role.
- Flex channels are normalized to a common 0..4095 range before transmission/output.

Workflow:

1. Run the dataset wizard and perform the glove check while bending every finger.
2. The wizard writes `config/flex_calibration.json` and `firmware/generated_flex_calibration.h`.
3. Flash the PlatformIO `left_glove` environment to the left module.
4. Flash the PlatformIO `right_glove` environment to the right module.
5. Keep the right module connected to the collection PC. It is the only module that prints the 30-column CSV stream.

The Arduino IDE `.ino` files are compatibility wrappers around the same common firmware. Before flashing, update `SIGN_AI_FLEX_PINS`, `SIGN_AI_BATTERY_PIN`, and `SIGN_AI_PEER_MAC` in `SignAI_Glove_Firmware.h` for your boards.
