#ifndef BUZZER_CONTROL_H
#define BUZZER_CONTROL_H

#include <Arduino.h>
#include <mutex>
#include <esp_timer.h>

#include "config.h"

enum class BuzzerState { Playing, Stopped, StopFailed };
enum class BuzzerMode { Off, OneShot, Periodic };
// Keep these declarations after the enums in the Arduino bundle.
inline BuzzerState getBuzzerState();
inline bool setBuzzerMode(BuzzerMode mode);

static esp_timer_handle_t buzzerTimer = nullptr;
static std::mutex buzzerMutex;
static BuzzerMode buzzerMode = BuzzerMode::Off;
static BuzzerState buzzerState = BuzzerState::Stopped;
static unsigned long lastBeepAt = 0;
static int64_t beepEndsAt = 0;

inline bool stopBuzzerOutput() {
  bool stopped = ledcWrite(BUZZER_PIN, 0);
  buzzerState = stopped ? BuzzerState::Stopped : BuzzerState::StopFailed;
  return stopped;
}

inline void finishBeep(void *) {
  std::lock_guard lock(buzzerMutex);
  // An expired callback can still be in flight when a new command restarts the beep.
  if (buzzerState == BuzzerState::Playing && esp_timer_get_time() >= beepEndsAt) {
    stopBuzzerOutput();
    if (buzzerMode == BuzzerMode::OneShot) {
      buzzerMode = BuzzerMode::Off;
    }
  }
}

inline void setupBuzzer() {
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);

  // The shared ESP timer service ends the beep even during network timeouts.
  esp_timer_create_args_t timerArgs{};
  timerArgs.callback = finishBeep;
  timerArgs.name = "buzzer";
  if (!ledcAttachChannel(BUZZER_PIN, BUZZER_FREQUENCY_HZ,
                         BUZZER_PWM_RESOLUTION_BITS, BUZZER_PWM_CHANNEL) ||
      esp_timer_create(&timerArgs, &buzzerTimer) != ESP_OK) {
    Serial.println("Buzzer setup failed");
  }
}

inline bool startBeep(unsigned long now) {
  const uint32_t halfDuty = 1U << (BUZZER_PWM_RESOLUTION_BITS - 1);
  if (!ledcWrite(BUZZER_PIN, halfDuty)) {
    return false;
  }

  buzzerState = BuzzerState::Playing;
  lastBeepAt = now;
  beepEndsAt = esp_timer_get_time() + BUZZER_DURATION_MS * 1000UL;
  if (esp_timer_start_once(buzzerTimer, BUZZER_DURATION_MS * 1000UL) != ESP_OK) {
    stopBuzzerOutput();
    return false;
  }
  return true;
}

inline bool setBuzzerMode(BuzzerMode mode) {
  std::lock_guard lock(buzzerMutex);
  buzzerMode = mode;
  if (buzzerTimer == nullptr) {
    buzzerMode = BuzzerMode::Off;
    return false;
  }
  esp_timer_stop(buzzerTimer);
  bool stopped = stopBuzzerOutput();
  if (mode == BuzzerMode::Off) {
    return stopped;
  }
  if (!startBeep(millis())) {
    buzzerMode = BuzzerMode::Off;
    return false;
  }
  return true;
}

inline void updateBuzzer(unsigned long now) {
  std::lock_guard lock(buzzerMutex);
  if (buzzerMode == BuzzerMode::Periodic && buzzerState != BuzzerState::Playing &&
      now - lastBeepAt >= BUZZER_PERIOD_MS && !startBeep(now)) {
    buzzerMode = BuzzerMode::Off;
  }
}

inline BuzzerState getBuzzerState() {
  std::lock_guard lock(buzzerMutex);
  return buzzerState;
}

#endif
