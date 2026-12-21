#pragma once

#include <Arduino.h>
#include <Wire.h>
#include <math.h>

#include "generated_flex_calibration.h"

static constexpr uint8_t SIGN_AI_ESPNOW_CHANNEL = 1;
static constexpr uint32_t SIGN_AI_BAUD_RATE = 115200;
static constexpr uint32_t SIGN_AI_SAMPLE_INTERVAL_MS = 33;
static constexpr uint8_t SIGN_AI_PACKET_VERSION = 1;
static constexpr float SIGN_AI_GRAVITY = 9.80665f;
static constexpr float SIGN_AI_DEG_TO_RAD = 0.017453292519943295f;

enum HandId : uint8_t {
  HAND_LEFT = 1,
  HAND_RIGHT = 2,
};

struct __attribute__((packed)) GlovePacket {
  uint8_t version;
  uint8_t hand;
  uint16_t sequence;
  uint32_t timestampMs;
  float values[15];
};

inline float clampFloat(float value, float low, float high) {
  if (value < low) return low;
  if (value > high) return high;
  return value;
}

inline float normalizeFlexAdc(int raw, const FlexCalibration& calibration) {
  const float span = calibration.rawMax - calibration.rawMin;
  if (fabsf(span) < 1.0f) {
    return clampFloat(static_cast<float>(raw), 0.0f, 4095.0f);
  }
  float ratio = (static_cast<float>(raw) - calibration.rawMin) / span;
  if (calibration.invert) {
    ratio = 1.0f - ratio;
  }
  return clampFloat(ratio, 0.0f, 1.0f) * 4095.0f;
}

inline float readBatteryPercent(int pin) {
  if (pin < 0) return 100.0f;
  const int raw = analogRead(pin);
  return clampFloat((static_cast<float>(raw) / 4095.0f) * 100.0f, 0.0f, 100.0f);
}

inline void clearHandValues(float values[15]) {
  for (int i = 0; i < 15; ++i) {
    values[i] = 0.0f;
  }
}

struct SimpleImuState {
  bool beginAttempted;
  bool accelGyroOk;
  bool magOk;
  uint8_t address;
};

static SimpleImuState SIGN_AI_IMU_STATE = {false, false, false, 0};

inline bool wireWriteByte(uint8_t address, uint8_t reg, uint8_t value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

inline bool wireReadBytes(uint8_t address, uint8_t reg, uint8_t* data, uint8_t len) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) {
    return false;
  }
  const int received = Wire.requestFrom(static_cast<int>(address), static_cast<int>(len));
  if (received != len) {
    while (Wire.available()) {
      Wire.read();
    }
    return false;
  }
  for (uint8_t i = 0; i < len; ++i) {
    data[i] = static_cast<uint8_t>(Wire.read());
  }
  return true;
}

inline bool imuSelectBank(uint8_t address, uint8_t bank) {
  return wireWriteByte(address, 0x7f, static_cast<uint8_t>((bank & 0x03) << 4));
}

inline bool imuWriteReg(uint8_t address, uint8_t bank, uint8_t reg, uint8_t value) {
  return imuSelectBank(address, bank) && wireWriteByte(address, reg, value);
}

inline bool imuReadRegs(uint8_t address, uint8_t bank, uint8_t reg, uint8_t* data, uint8_t len) {
  return imuSelectBank(address, bank) && wireReadBytes(address, reg, data, len);
}

inline int16_t readInt16Be(const uint8_t* data) {
  return static_cast<int16_t>((static_cast<uint16_t>(data[0]) << 8) | data[1]);
}

inline int16_t readInt16Le(const uint8_t* data) {
  return static_cast<int16_t>((static_cast<uint16_t>(data[1]) << 8) | data[0]);
}

inline void enableBoardI2cPower() {
#if defined(PIN_I2C_POWER)
  pinMode(PIN_I2C_POWER, OUTPUT);
  digitalWrite(PIN_I2C_POWER, HIGH);
#endif
#if defined(I2C_POWER)
  pinMode(I2C_POWER, OUTPUT);
  digitalWrite(I2C_POWER, HIGH);
#endif
#if defined(NEOPIXEL_I2C_POWER)
  pinMode(NEOPIXEL_I2C_POWER, OUTPUT);
  digitalWrite(NEOPIXEL_I2C_POWER, HIGH);
#endif
  delay(20);
}

inline void setupImu() {
  if (SIGN_AI_IMU_STATE.beginAttempted) {
    return;
  }
  SIGN_AI_IMU_STATE.beginAttempted = true;

  enableBoardI2cPower();
#if defined(SDA) && defined(SCL)
  Wire.begin(SDA, SCL);
#else
  Wire.begin();
#endif
  Wire.setClock(400000);
  Wire.setTimeOut(50);

  uint8_t whoAmI = 0;
  const uint8_t candidates[2] = {0x68, 0x69};
  for (uint8_t address : candidates) {
    if (imuReadRegs(address, 0, 0x00, &whoAmI, 1) && whoAmI == 0xea) {
      SIGN_AI_IMU_STATE.address = address;
      break;
    }
  }
  if (SIGN_AI_IMU_STATE.address == 0) {
    return;
  }

  const uint8_t address = SIGN_AI_IMU_STATE.address;
  imuWriteReg(address, 0, 0x06, 0x80);
  delay(100);
  imuWriteReg(address, 0, 0x06, 0x01);
  delay(20);
  imuWriteReg(address, 0, 0x07, 0x00);
  imuWriteReg(address, 2, 0x01, 0x02);  // gyro +/-500 dps
  imuWriteReg(address, 2, 0x14, 0x02);  // accel +/-4 g
  SIGN_AI_IMU_STATE.accelGyroOk = true;

  // Try direct AK09916 access through ICM-20948 bypass. If it is unavailable,
  // accel/gyro still remain valid and magnetometer columns stay at zero.
  imuWriteReg(address, 0, 0x03, 0x00);
  imuWriteReg(address, 0, 0x0f, 0x02);
  delay(10);
  uint8_t magWhoAmI = 0;
  if (wireReadBytes(0x0c, 0x01, &magWhoAmI, 1) && magWhoAmI == 0x09) {
    wireWriteByte(0x0c, 0x32, 0x01);
    delay(10);
    SIGN_AI_IMU_STATE.magOk = wireWriteByte(0x0c, 0x31, 0x08);
  }
}

inline void readImuValues(float values[15]) {
  setupImu();
  if (!SIGN_AI_IMU_STATE.accelGyroOk) {
    return;
  }

  uint8_t raw[12] = {};
  if (imuReadRegs(SIGN_AI_IMU_STATE.address, 0, 0x2d, raw, sizeof(raw))) {
    const int16_t ax = readInt16Be(&raw[0]);
    const int16_t ay = readInt16Be(&raw[2]);
    const int16_t az = readInt16Be(&raw[4]);
    const int16_t gx = readInt16Be(&raw[6]);
    const int16_t gy = readInt16Be(&raw[8]);
    const int16_t gz = readInt16Be(&raw[10]);
    values[0] = (static_cast<float>(ax) / 8192.0f) * SIGN_AI_GRAVITY;
    values[1] = (static_cast<float>(ay) / 8192.0f) * SIGN_AI_GRAVITY;
    values[2] = (static_cast<float>(az) / 8192.0f) * SIGN_AI_GRAVITY;
    values[3] = (static_cast<float>(gx) / 65.5f) * SIGN_AI_DEG_TO_RAD;
    values[4] = (static_cast<float>(gy) / 65.5f) * SIGN_AI_DEG_TO_RAD;
    values[5] = (static_cast<float>(gz) / 65.5f) * SIGN_AI_DEG_TO_RAD;
  }

  if (SIGN_AI_IMU_STATE.magOk) {
    uint8_t status = 0;
    uint8_t magRaw[8] = {};
    if (wireReadBytes(0x0c, 0x10, &status, 1) && (status & 0x01) &&
        wireReadBytes(0x0c, 0x11, magRaw, sizeof(magRaw)) && !(magRaw[7] & 0x08)) {
      values[6] = static_cast<float>(readInt16Le(&magRaw[0])) * 0.15f;
      values[7] = static_cast<float>(readInt16Le(&magRaw[2])) * 0.15f;
      values[8] = static_cast<float>(readInt16Le(&magRaw[4])) * 0.15f;
    }
  }
}

inline void readFlexValues(
    float values[15],
    const int flexPins[5],
    const FlexCalibration calibration[5]) {
  for (int i = 0; i < 5; ++i) {
    values[9 + i] = normalizeFlexAdc(analogRead(flexPins[i]), calibration[i]);
  }
}

inline void readHandValues(
    float values[15],
    const int flexPins[5],
    int batteryPin,
    const FlexCalibration calibration[5]) {
  clearHandValues(values);
  readImuValues(values);
  readFlexValues(values, flexPins, calibration);
  values[14] = readBatteryPercent(batteryPin);
}

inline void printCombinedCsv(const float leftValues[15], const float rightValues[15]) {
  for (int i = 0; i < 15; ++i) {
    if (i > 0) Serial.print(',');
    Serial.print(leftValues[i], 3);
  }
  for (int i = 0; i < 15; ++i) {
    Serial.print(',');
    Serial.print(rightValues[i], 3);
  }
  Serial.println();
}
