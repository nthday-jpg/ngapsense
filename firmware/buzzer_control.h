#ifndef BUZZER_CONTROL_H
#define BUZZER_CONTROL_H

#include <Arduino.h>
#include <atomic>
#include <esp_timer.h>

#include "config.h"

enum class BuzzerState { Playing, Stopped, StopFailed };
// Declare after the enum so Arduino does not generate a prototype above it.
inline BuzzerState getBuzzerState();

static esp_timer_handle_t buzzerTimer = nullptr;
static std::atomic<BuzzerState> buzzerState{BuzzerState::Stopped};

inline void stopBuzzer(void *) {
  bool stopped = ledcWrite(BUZZER_PIN, 0);
  buzzerState.store(stopped ? BuzzerState::Stopped : BuzzerState::StopFailed);
}

inline void setupBuzzer() {
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);

  // The shared ESP timer service ends the beep even during network timeouts.
  esp_timer_create_args_t timerArgs{};
  timerArgs.callback = stopBuzzer;
  timerArgs.name = "buzzer";
  if (!ledcAttachChannel(BUZZER_PIN, BUZZER_FREQUENCY_HZ,
                         BUZZER_PWM_RESOLUTION_BITS, BUZZER_PWM_CHANNEL) ||
      esp_timer_create(&timerArgs, &buzzerTimer) != ESP_OK) {
    Serial.println("Buzzer setup failed");
  }
}

inline bool startBuzzer() {
  const uint32_t halfDuty = 1U << (BUZZER_PWM_RESOLUTION_BITS - 1);
  if (buzzerTimer == nullptr || !ledcWrite(BUZZER_PIN, halfDuty)) {
    return false;
  }

  buzzerState.store(BuzzerState::Playing);
  if (esp_timer_start_once(buzzerTimer, BUZZER_DURATION_MS * 1000UL) != ESP_OK) {
    stopBuzzer(nullptr);
    return false;
  }
  return true;
}

inline BuzzerState getBuzzerState() {
  return buzzerState.load();
}

#endif
