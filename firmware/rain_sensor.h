#ifndef RAIN_SENSOR_H
#define RAIN_SENSOR_H

#include <Arduino.h>

const int RAIN_PIN = 23;
const float RAIN_MM_PER_TIP = 0.2794f;
const unsigned long RAIN_DEBOUNCE_MS = 50UL;

// A tip closes the reed switch to GND (LOW). Track the last reading and the
// debounced state separately, resetting the timer whenever the reading changes.
static bool rainLastLow = false;
static bool rainStableLow = false;
static unsigned long rainChangedAtMs = 0;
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
  // Require a release before counting a tip if the switch is held at boot.
  rainLastLow = digitalRead(RAIN_PIN) == LOW;
  rainStableLow = rainLastLow;
  rainChangedAtMs = millis();
  previousRainSampleMs = millis();
}

inline void updateRainSensor() {
  const bool low = digitalRead(RAIN_PIN) == LOW;
  const unsigned long now = millis();

  if (low != rainLastLow) {
    rainLastLow = low;
    rainChangedAtMs = now;
  }

  if (low != rainStableLow && now - rainChangedAtMs >= RAIN_DEBOUNCE_MS) {
    rainStableLow = low;
    // Count only the debounced LOW transition (tip down); releasing is ignored.
    if (rainStableLow) {
      ++rainTips;
    }
  }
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
