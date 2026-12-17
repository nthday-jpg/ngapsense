#ifndef SERVO_CONTROL_H
#define SERVO_CONTROL_H

#include <Arduino.h>
#include <atomic>
#include <ESP32Servo.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include "config.h"
#include "buzzer_control.h"

static Servo localServo;
static std::atomic<bool> servoOpenRequested{false};

inline void requestServoOpen() {
  servoOpenRequested.store(true);
}

static void runLocalControls(void *) {
  // Require a release before accepting a press if the button is held at boot.
  bool stablePressed = digitalRead(SERVO_BUTTON_PIN) == LOW;
  bool lastPressed = stablePressed;
  bool open = false;
  unsigned long changedAt = millis();
  const TickType_t pollTicks = pdMS_TO_TICKS(5);

  for (;;) {
    updateBuzzer();
    // The servo task owns the position used by both MQTT and the button.
    if (servoOpenRequested.exchange(false) && !open) {
      open = true;
      localServo.write(SERVO_OPEN_ANGLE);
    }
    bool pressed = digitalRead(SERVO_BUTTON_PIN) == LOW;
    unsigned long now = millis();
    if (pressed != lastPressed) {
      lastPressed = pressed;
      changedAt = now;
    }

    if (pressed != stablePressed && now - changedAt >= SERVO_BUTTON_DEBOUNCE_MS) {
      stablePressed = pressed;
      if (stablePressed) {
        open = !open;
        localServo.write(open ? SERVO_OPEN_ANGLE : SERVO_CLOSED_ANGLE);
      }
    }
    vTaskDelay(pollTicks > 0 ? pollTicks : 1);
  }
}

inline void setupServoControl() {
  pinMode(SERVO_BUTTON_PIN, INPUT_PULLUP);
  localServo.setPeriodHertz(50);
  localServo.attach(SERVO_PIN);
  if (!localServo.attached()) {
    Serial.println("Servo PWM setup failed");
    return;
  }
  localServo.write(SERVO_CLOSED_ANGLE);

  // Network retries in loop() must not block button polling.
  if (xTaskCreate(runLocalControls, "local_controls", 2048, nullptr, 1, nullptr) != pdPASS) {
    Serial.println("Local controls task setup failed");
  }
}

#endif
