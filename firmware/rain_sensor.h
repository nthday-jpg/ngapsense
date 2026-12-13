#ifndef RAIN_SENSOR_H
#define RAIN_SENSOR_H

#include <Arduino.h>

#define RAIN_PIN 23

const float RAIN_MM_PER_TIP = 0.2794f;
const unsigned long RAIN_DEBOUNCE_MS = 50UL;
const unsigned long RAIN_RATE_WINDOW_MS = 60000UL;
const int RAIN_HISTORY_SIZE = RAIN_RATE_WINDOW_MS / RAIN_DEBOUNCE_MS;

// The GPIO ISR and the loop share this event state under the same spinlock.
portMUX_TYPE rainMux = portMUX_INITIALIZER_UNLOCKED;
uint64_t rainTipCount = 0;
unsigned long lastRainTipMs = 0;
unsigned long rainTipTimes[RAIN_HISTORY_SIZE];
int rainTipHead = 0;
int rainTipHistoryCount = 0;

inline void ARDUINO_ISR_ATTR onRainTip() {
  portENTER_CRITICAL_ISR(&rainMux);
  unsigned long now = millis();
  if (rainTipCount == 0 || now - lastRainTipMs >= RAIN_DEBOUNCE_MS) {
    lastRainTipMs = now;
    rainTipCount++;
    rainTipTimes[rainTipHead] = now;
    rainTipHead = (rainTipHead + 1) % RAIN_HISTORY_SIZE;
    if (rainTipHistoryCount < RAIN_HISTORY_SIZE) {
      rainTipHistoryCount++;
    }
  }
  portEXIT_CRITICAL_ISR(&rainMux);
}

inline void setupRainSensor() {
  pinMode(RAIN_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(RAIN_PIN), onRainTip, FALLING);
}

inline void readRainSensor(float &totalMm, float &rateMmH) {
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
  portEXIT_CRITICAL(&rainMux);

  totalMm = totalTips * RAIN_MM_PER_TIP;
  rateMmH = recentTips * RAIN_MM_PER_TIP * (3600000.0f / RAIN_RATE_WINDOW_MS);
}

#endif
