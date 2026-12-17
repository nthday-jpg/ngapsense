#ifndef RAIN_SENSOR_H
#define RAIN_SENSOR_H

#include <Arduino.h>

const int RAIN_PIN = 23;
const float RAIN_MM_PER_TIP = 0.2794f;
const unsigned long RAIN_DEBOUNCE_MS = 50UL;

static portMUX_TYPE rainMux = portMUX_INITIALIZER_UNLOCKED;
static uint32_t rainTips = 0;
static unsigned long lastRainTipMs = 0;
static uint32_t previousRainTips = 0;
static unsigned long previousRainSampleMs = 0;

struct RainReading {
  float totalMm;
  float deltaMm;
  float rateMmH;
};
inline RainReading readRainSensor();

inline void ARDUINO_ISR_ATTR onRainTip() {
  portENTER_CRITICAL_ISR(&rainMux);
  unsigned long now = millis();
  if (rainTips == 0 || now - lastRainTipMs >= RAIN_DEBOUNCE_MS) {
    ++rainTips;
    lastRainTipMs = now;
  }
  portEXIT_CRITICAL_ISR(&rainMux);
}

inline void setupRainSensor() {
  pinMode(RAIN_PIN, INPUT_PULLUP);
  previousRainSampleMs = millis();
  attachInterrupt(digitalPinToInterrupt(RAIN_PIN), onRainTip, FALLING);
}

inline RainReading readRainSensor() {
  portENTER_CRITICAL(&rainMux);
  uint32_t tips = rainTips;
  unsigned long now = millis();
  portEXIT_CRITICAL(&rainMux);

  float delta = (tips - previousRainTips) * RAIN_MM_PER_TIP;
  unsigned long elapsed = now - previousRainSampleMs;
  previousRainTips = tips;
  previousRainSampleMs = now;
  return {tips * RAIN_MM_PER_TIP, delta, delta * 3600000.0f / elapsed};
}

#endif
