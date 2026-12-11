#ifndef RAIN_SENSOR_H
#define RAIN_SENSOR_H

#include <Arduino.h>

// Wokwi has no rain gauge part, so a tipping-bucket gauge is emulated with a
// pushbutton: one press = one bucket tip. A real tipping bucket closes a reed
// switch once per fixed volume of rain; 0.2794 mm per tip is the usual value
// for a 0.011 inch bucket. The firmware therefore reports rainfall in mm (and
// mm/h), not a wetness percentage.
//
// GPIO 23 is on the right-hand header, next to the ESP32's GND rail feed, and
// supports the internal pull-up (unlike the input-only GPIO 34-39 pins).

#define RAIN_PIN 23

const float RAIN_MM_PER_TIP = 0.2794f;

// Ignore further falling edges within 50 ms of an accepted tip.
const unsigned long RAIN_DEBOUNCE_MS = 50UL;
const unsigned long RAIN_STUCK_MS = 300000UL;

// Rainfall rate is measured over this trailing window.
const unsigned long RAIN_RATE_WINDOW_MS = 60000UL;

// The rate uses at most the most recent 64 tips (1072.896 mm/h in 60 s).
// Additional tips still contribute to the accumulated total.
const int RAIN_HISTORY_SIZE = 64;

// The GPIO ISR and the loop share this event state under the same spinlock.
portMUX_TYPE rainMux = portMUX_INITIALIZER_UNLOCKED;
int rainPinState = HIGH;
unsigned long rainPinChangedAt = 0;
uint64_t rainTipCount = 0;
unsigned long lastRainTipMs = 0;
unsigned long rainTipTimes[RAIN_HISTORY_SIZE];
int rainTipHead = 0;
int rainTipHistoryCount = 0;

inline void ARDUINO_ISR_ATTR onRainPinChange() {
  portENTER_CRITICAL_ISR(&rainMux);
  int reading = digitalRead(RAIN_PIN);
  if (reading != rainPinState) {
    unsigned long now = millis();
    rainPinState = reading;
    rainPinChangedAt = now;
    if (reading == LOW && (rainTipHistoryCount == 0 ||
                           now - lastRainTipMs >= RAIN_DEBOUNCE_MS)) {
      lastRainTipMs = now;
      rainTipCount++;
      rainTipTimes[rainTipHead] = now;
      rainTipHead = (rainTipHead + 1) % RAIN_HISTORY_SIZE;
      if (rainTipHistoryCount < RAIN_HISTORY_SIZE) {
        rainTipHistoryCount++;
      }
    }
  }
  portEXIT_CRITICAL_ISR(&rainMux);
}

inline void setupRainSensor() {
  pinMode(RAIN_PIN, INPUT_PULLUP);
  rainPinState = digitalRead(RAIN_PIN);
  rainPinChangedAt = millis();
  // Track both edges to determine how long the contact stays closed.
  attachInterrupt(digitalPinToInterrupt(RAIN_PIN), onRainPinChange, CHANGE);
}

inline bool readRainSensor(float &totalMm, float &rateMmH) {
  portENTER_CRITICAL(&rainMux);
  unsigned long now = millis();
  // Remove expired entries so they cannot reappear after millis() wraps.
  while (rainTipHistoryCount > 0) {
    int oldest = (rainTipHead - rainTipHistoryCount + RAIN_HISTORY_SIZE) %
                 RAIN_HISTORY_SIZE;
    if (now - rainTipTimes[oldest] < RAIN_RATE_WINDOW_MS) {
      break;
    }
    rainTipHistoryCount--;
  }
  int recentTips = rainTipHistoryCount;
  uint64_t totalTips = rainTipCount;
  int pinState = rainPinState;
  unsigned long changedAt = rainPinChangedAt;
  portEXIT_CRITICAL(&rainMux);

  // Latch a stuck contact until it opens, including across millis() wraparound.
  static bool stuck = false;
  static unsigned long lowSince = 0;
  stuck = pinState == LOW && ((stuck && changedAt == lowSince) || now - changedAt >= RAIN_STUCK_MS);
  lowSince = changedAt;
  totalMm = totalTips * RAIN_MM_PER_TIP;
  rateMmH = recentTips * RAIN_MM_PER_TIP * (3600000.0f / RAIN_RATE_WINDOW_MS);
  return !stuck;
}

#endif
