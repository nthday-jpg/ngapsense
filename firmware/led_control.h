#ifndef LED_CONTROL_H
#define LED_CONTROL_H

#include <Arduino.h>

#include "config.h"

enum class LedMode { Off, On, Blink };
inline void setLedMode(LedMode mode);

static LedMode ledMode = LedMode::Off;
static unsigned long ledStartedAt = 0;

inline void setLedMode(LedMode mode) {
  ledMode = mode;
  ledStartedAt = millis();
  digitalWrite(ALERT_LED_PIN, mode == LedMode::Off ? LOW : HIGH);
}

inline void updateLed(unsigned long now) {
  if (ledMode == LedMode::Blink) {
    bool on = ((now - ledStartedAt) / LED_BLINK_INTERVAL_MS) % 2 == 0;
    digitalWrite(ALERT_LED_PIN, on ? HIGH : LOW);
  }
}

inline void setupLed() {
  pinMode(ALERT_LED_PIN, OUTPUT);
  setLedMode(LedMode::Off);
}

#endif
