#ifndef LED_CONTROL_H
#define LED_CONTROL_H

#include <Arduino.h>

#include "config.h"

inline void setLed(bool on) {
  digitalWrite(ALERT_LED_PIN, on ? HIGH : LOW);
}

inline void setupLed() {
  pinMode(ALERT_LED_PIN, OUTPUT);
  setLed(false);
}

#endif
