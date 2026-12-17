#ifndef MQTT_COMMANDS_H
#define MQTT_COMMANDS_H

#include <Arduino.h>

// Keep the versioned namespace out of Arduino's generated prototypes.
#define NLOHMANN_JSON_NAMESPACE_NO_VERSION 1
# include <json.hpp>

#include "led_control.h"
#include "buzzer_control.h"
#include "servo_control.h"

enum class AlertLevel : int { Normal = 0, Watch = 1, Warning = 2, Danger = 3 };

inline void handleMqttCommand(const uint8_t *payload, unsigned int length) {
  nlohmann::json command = nlohmann::json::parse(payload, payload + length, nullptr, false);
  if (!command.is_object()) {
    return;
  }

  const nlohmann::json &action = command["action"];
  if (action == "led_on") {
    setLedMode(LedMode::On);
  } else if (action == "led_off") {
    setLedMode(LedMode::Off);
  } else if (action == "led_blink") {
    setLedMode(LedMode::Blink);
  } else if (action == "buzzer_beep") {
    setBuzzerMode(BuzzerMode::OneShot);
  } else if (action == "buzzer_stop") {
    setBuzzerMode(BuzzerMode::Off);
  } else if (action == "set_alert_level" && command["level"].is_number_integer()) {
    switch (command["level"].get<AlertLevel>()) {
      case AlertLevel::Normal:
        setLedMode(LedMode::Off);
        setBuzzerMode(BuzzerMode::Off);
        break;
      case AlertLevel::Watch:
        setLedMode(LedMode::On);
        setBuzzerMode(BuzzerMode::Off);
        break;
      case AlertLevel::Warning:
        setLedMode(LedMode::Blink);
        setBuzzerMode(BuzzerMode::Off);
        break;
      case AlertLevel::Danger:
        setLedMode(LedMode::Blink);
        setBuzzerMode(BuzzerMode::Periodic);
        requestServoOpen();
        break;
    }
  }
}

#endif
