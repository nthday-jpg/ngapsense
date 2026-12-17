#ifndef RAIN_SENSOR_H
#define RAIN_SENSOR_H

#include <Arduino.h>

const int RAIN_PIN = 23;
const float RAIN_MM_PER_TIP = 0.2794f;
const unsigned long RAIN_DEBOUNCE_MS = 50UL;

static bool rainRawState = HIGH;
static bool rainStableState = HIGH;
static unsigned long rainLastChangeMs = 0;
static uint32_t rainTips = 0;
static uint32_t previousRainTips = 0;
static unsigned long previousRainSampleMs = 0;

struct RainReading {
  float totalMm;
  float deltaMm;
  float rateMmH;
};
inline RainReading readRainSensor();

inline void setupRainSensor() {
  pinMode(RAIN_PIN, INPUT_PULLUP);
  rainRawState = digitalRead(RAIN_PIN);
  rainStableState = rainRawState;
  rainLastChangeMs = millis();
  previousRainSampleMs = millis();
}

inline void updateRainSensor() {
  const bool reading = digitalRead(RAIN_PIN);
  const unsigned long now = millis();

  if (reading != rainRawState) {
    rainRawState = reading;
    rainLastChangeMs = now;
    return;
  }

  if (now - rainLastChangeMs < RAIN_DEBOUNCE_MS) {
    return;
  }

  // Chỉ đếm một lần khi trạng thái ổn định chuyển HIGH -> LOW (nhấn xuống).
  // Giữ nút ở LOW qua debounce sẽ không đếm lại; nhả nút không tính.
  if (rainStableState == HIGH && rainRawState == LOW) {
    ++rainTips;
  }
  rainStableState = rainRawState;
}

inline RainReading readRainSensor() {
  uint32_t tips = rainTips;
  unsigned long now = millis();

  float delta = (tips - previousRainTips) * RAIN_MM_PER_TIP;
  unsigned long elapsed = now - previousRainSampleMs;
  previousRainTips = tips;
  previousRainSampleMs = now;
  float rate = elapsed > 0 ? delta * 3600000.0f / elapsed : 0.0f;
  return {tips * RAIN_MM_PER_TIP, delta, rate};
}

#endif
