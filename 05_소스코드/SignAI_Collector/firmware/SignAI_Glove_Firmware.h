#pragma once

#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#if __has_include(<esp_arduino_version.h>)
#include <esp_arduino_version.h>
#endif

#include "SignAI_Glove_Common.h"

#ifndef SIGN_AI_GLOVE_IS_RIGHT
#error "Define SIGN_AI_GLOVE_IS_RIGHT as 0 for the left glove or 1 for the right glove before including this file."
#endif

static const int SIGN_AI_BATTERY_PIN = -1;

#ifndef SIGN_AI_LEFT_FLEX_PIN_1
#define SIGN_AI_LEFT_FLEX_PIN_1 34
#endif
#ifndef SIGN_AI_LEFT_FLEX_PIN_2
#define SIGN_AI_LEFT_FLEX_PIN_2 39
#endif
#ifndef SIGN_AI_LEFT_FLEX_PIN_3
#define SIGN_AI_LEFT_FLEX_PIN_3 36
#endif
#ifndef SIGN_AI_LEFT_FLEX_PIN_4
#define SIGN_AI_LEFT_FLEX_PIN_4 33
#endif
#ifndef SIGN_AI_LEFT_FLEX_PIN_5
#define SIGN_AI_LEFT_FLEX_PIN_5 32
#endif

#ifndef SIGN_AI_RIGHT_FLEX_PIN_1
#define SIGN_AI_RIGHT_FLEX_PIN_1 17
#endif
#ifndef SIGN_AI_RIGHT_FLEX_PIN_2
#define SIGN_AI_RIGHT_FLEX_PIN_2 16
#endif
#ifndef SIGN_AI_RIGHT_FLEX_PIN_3
#define SIGN_AI_RIGHT_FLEX_PIN_3 15
#endif
#ifndef SIGN_AI_RIGHT_FLEX_PIN_4
#define SIGN_AI_RIGHT_FLEX_PIN_4 14
#endif
#ifndef SIGN_AI_RIGHT_FLEX_PIN_5
#define SIGN_AI_RIGHT_FLEX_PIN_5 8
#endif

#if SIGN_AI_GLOVE_IS_RIGHT
static constexpr uint8_t SIGN_AI_LOCAL_HAND = HAND_RIGHT;
static constexpr uint8_t SIGN_AI_PEER_HAND = HAND_LEFT;
static const FlexCalibration* const SIGN_AI_LOCAL_FLEX_CALIBRATION = RIGHT_FLEX_CALIBRATION;
static const int SIGN_AI_FLEX_PINS[5] = {
    SIGN_AI_RIGHT_FLEX_PIN_1,
    SIGN_AI_RIGHT_FLEX_PIN_2,
    SIGN_AI_RIGHT_FLEX_PIN_3,
    SIGN_AI_RIGHT_FLEX_PIN_4,
    SIGN_AI_RIGHT_FLEX_PIN_5,
};
static uint8_t SIGN_AI_PEER_MAC[6] = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};
#else
static constexpr uint8_t SIGN_AI_LOCAL_HAND = HAND_LEFT;
static constexpr uint8_t SIGN_AI_PEER_HAND = HAND_RIGHT;
static const FlexCalibration* const SIGN_AI_LOCAL_FLEX_CALIBRATION = LEFT_FLEX_CALIBRATION;
static const int SIGN_AI_FLEX_PINS[5] = {
    SIGN_AI_LEFT_FLEX_PIN_1,
    SIGN_AI_LEFT_FLEX_PIN_2,
    SIGN_AI_LEFT_FLEX_PIN_3,
    SIGN_AI_LEFT_FLEX_PIN_4,
    SIGN_AI_LEFT_FLEX_PIN_5,
};
static uint8_t SIGN_AI_PEER_MAC[6] = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};
#endif

static volatile bool hasPeerPacket = false;
static GlovePacket latestPeerPacket{};
static uint32_t latestPeerReceivedMs = 0;
static portMUX_TYPE peerPacketMux = portMUX_INITIALIZER_UNLOCKED;
static uint16_t sequenceNumber = 0;
static uint32_t lastSampleMs = 0;

void onEspNowReceive(
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
    const esp_now_recv_info_t* info,
#else
    const uint8_t* mac,
#endif
    const uint8_t* data,
    int len) {
#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)info;
#else
  (void)mac;
#endif
  if (len != static_cast<int>(sizeof(GlovePacket))) return;
  GlovePacket packet{};
  memcpy(&packet, data, sizeof(packet));
  if (packet.version != SIGN_AI_PACKET_VERSION || packet.hand != SIGN_AI_PEER_HAND) return;

  portENTER_CRITICAL_ISR(&peerPacketMux);
  latestPeerPacket = packet;
  latestPeerReceivedMs = millis();
  hasPeerPacket = true;
  portEXIT_CRITICAL_ISR(&peerPacketMux);
}

void addPeer(const uint8_t mac[6]) {
  esp_now_peer_info_t peer{};
  memcpy(peer.peer_addr, mac, 6);
  peer.channel = SIGN_AI_ESPNOW_CHANNEL;
  peer.encrypt = false;
  if (!esp_now_is_peer_exist(mac)) {
    esp_now_add_peer(&peer);
  }
}

void setup() {
  Serial.begin(SIGN_AI_BAUD_RATE);
  analogReadResolution(12);
  for (int pin : SIGN_AI_FLEX_PINS) {
    analogSetPinAttenuation(pin, ADC_11db);
  }
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  esp_wifi_set_channel(SIGN_AI_ESPNOW_CHANNEL, WIFI_SECOND_CHAN_NONE);
  if (esp_now_init() != ESP_OK) {
    Serial.println("esp_now_init_failed");
    return;
  }
  addPeer(SIGN_AI_PEER_MAC);
  esp_now_register_recv_cb(onEspNowReceive);
}

void loop() {
  const uint32_t now = millis();
  if (now - lastSampleMs < SIGN_AI_SAMPLE_INTERVAL_MS) {
    delay(1);
    return;
  }
  lastSampleMs = now;

  GlovePacket localPacket{};
  localPacket.version = SIGN_AI_PACKET_VERSION;
  localPacket.hand = SIGN_AI_LOCAL_HAND;
  localPacket.sequence = sequenceNumber++;
  localPacket.timestampMs = now;
  readHandValues(
      localPacket.values,
      SIGN_AI_FLEX_PINS,
      SIGN_AI_BATTERY_PIN,
      SIGN_AI_LOCAL_FLEX_CALIBRATION);

  esp_now_send(
      SIGN_AI_PEER_MAC,
      reinterpret_cast<const uint8_t*>(&localPacket),
      sizeof(localPacket));

#if !SIGN_AI_GLOVE_IS_RIGHT
  static uint32_t lastLeftDebugMs = 0;
  if (now - lastLeftDebugMs >= 1000) {
    lastLeftDebugMs = now;
    Serial.print("# left_debug imu=");
    for (int i = 0; i < 6; ++i) {
      if (i > 0) Serial.print(',');
      Serial.print(localPacket.values[i], 3);
    }
    Serial.print(" flex=");
    for (int i = 9; i < 14; ++i) {
      if (i > 9) Serial.print(',');
      Serial.print(localPacket.values[i], 1);
    }
    Serial.println();
  }
#endif

#if SIGN_AI_GLOVE_IS_RIGHT
  float leftValues[15];
  clearHandValues(leftValues);

  portENTER_CRITICAL(&peerPacketMux);
  const bool peerReady = hasPeerPacket;
  GlovePacket peerCopy = latestPeerPacket;
  const uint32_t peerReceivedMs = latestPeerReceivedMs;
  portEXIT_CRITICAL(&peerPacketMux);

  if (peerReady && now - peerReceivedMs < 500) {
    memcpy(leftValues, peerCopy.values, sizeof(leftValues));
  }

  printCombinedCsv(leftValues, localPacket.values);
#endif
}
