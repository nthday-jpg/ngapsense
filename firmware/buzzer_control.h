#ifndef BUZZER_CONTROL_H
#define BUZZER_CONTROL_H

#include <Arduino.h>
#include <mutex>

#include "config.h"

enum class BuzzerMode { Off, OneShot, Periodic };
inline void setBuzzerMode(BuzzerMode mode);

static std::mutex buzzerMutex;
static BuzzerMode buzzerMode = BuzzerMode::Off;
static unsigned long buzzerStartedAt = 0;
static bool buzzerOn = false;

inline void setupBuzzer() {
  ledcAttachChannel(BUZZER_PIN, BUZZER_FREQUENCY_HZ,
                    BUZZER_PWM_RESOLUTION_BITS, BUZZER_PWM_CHANNEL);
  ledcWrite(BUZZER_PIN, 0);
}

inline void setBuzzerOutput(bool on) {
  if (buzzerOn != on) {
    ledcWrite(BUZZER_PIN, on ? 1U << (BUZZER_PWM_RESOLUTION_BITS - 1) : 0);
    buzzerOn = on;
  }
}

inline void setBuzzerMode(BuzzerMode mode) {
  std::lock_guard lock(buzzerMutex);
  buzzerMode = mode;
  buzzerStartedAt = millis();
  setBuzzerOutput(mode != BuzzerMode::Off);
}

inline void updateBuzzer() {
  std::lock_guard lock(buzzerMutex);
  unsigned long elapsed = millis() - buzzerStartedAt;
  if (buzzerMode == BuzzerMode::OneShot && elapsed >= BUZZER_DURATION_MS) {
    buzzerMode = BuzzerMode::Off;
  }
  if (buzzerMode == BuzzerMode::Periodic) {
    setBuzzerOutput(elapsed % BUZZER_PERIOD_MS < BUZZER_DURATION_MS);
  } else {
    setBuzzerOutput(buzzerMode == BuzzerMode::OneShot);
  }
}

#endif
