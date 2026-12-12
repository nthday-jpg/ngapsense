#ifndef MQTT_COMMANDS_H
#define MQTT_COMMANDS_H

#include <Arduino.h>
#include <PubSubClient.h>
#include <string>
#include <string.h>

// Arduino's prototype pass preserves macro comments. Disable the library's
// versioned namespace so that pass does not paste comments into identifiers.
// Keep this include here, after the define, when bundle.py hoists includes.
#define NLOHMANN_JSON_NAMESPACE_NO_VERSION 1
# include <json.hpp>

#include "config.h"
#include "led_control.h"
#include "buzzer_control.h"

static_assert(MQTT_PACKET_BUFFER_SIZE >=
                  MQTT_MAX_HEADER_SIZE + 2 + sizeof(TOPIC_CMD) - 1 + 256,
              "MQTT packet buffer must fit at least 256 command payload bytes");

static std::string buzzerCommandId;

inline void publishCommandAck(PubSubClient &client, const std::string &commandId,
                              const std::string &action, const char *error = nullptr) {
  nlohmann::json ack = {{"command_id", commandId},
                        {"result", error ? "error" : "success"}};
  if (!action.empty()) {
    ack["action"] = action;
  }
  if (error != nullptr) {
    ack["error"] = error;
  }

  std::string payload = ack.dump();
  // The result fields can make an ACK longer than the received command.
  // With beginPublish(), only the header and topic use the MQTT packet buffer.
  bool sent = client.beginPublish(TOPIC_CMD_ACK, payload.size(), false);
  if (sent) {
    size_t written = client.write(reinterpret_cast<const uint8_t *>(payload.data()),
                                  payload.size());
    client.endPublish();
    sent = written == payload.size();
  }
  if (!sent) {
    Serial.println("MQTT command ACK publish failed");
  }
}

inline void publishBuzzerAckIfFinished(PubSubClient &client) {
  BuzzerState state = getBuzzerState();
  if (buzzerCommandId.empty() || state == BuzzerState::Playing) {
    return;
  }

  publishCommandAck(client, buzzerCommandId, "buzzer_beep",
                    state == BuzzerState::Stopped ? nullptr : "buzzer_unavailable");
  buzzerCommandId.clear();
}

inline void handleMqttCommand(PubSubClient &client, const uint8_t *payload,
                              unsigned int length) {
  // JSON text cannot contain a raw NUL. Guard against treating it as end of input.
  if (memchr(payload, '\0', length) != nullptr) {
    Serial.println("Invalid MQTT command JSON");
    return;
  }

  unsigned int commandIdFields = 0;
  unsigned int actionFields = 0;
  nlohmann::json command = nlohmann::json::parse(
      payload, payload + length,
      [&](int depth, nlohmann::json::parse_event_t event, nlohmann::json &token) {
        if (depth == 1 && event == nlohmann::json::parse_event_t::key) {
          commandIdFields += (token == "command_id");
          actionFields += (token == "action");
        }
        return true;
      },
      false);
  if (!command.is_object()) {
    Serial.println("Invalid MQTT command JSON object");
    return;
  }

  const std::string *commandId = command["command_id"].get_ptr<const std::string *>();
  if (commandIdFields != 1 || commandId == nullptr || commandId->empty()) {
    Serial.println("Invalid MQTT command_id");
    return;
  }
  const std::string *action = command["action"].get_ptr<const std::string *>();
  if (actionFields != 1 || action == nullptr || action->empty()) {
    publishCommandAck(client, *commandId, "", "invalid_action");
    return;
  }

  const char *error = nullptr;
  if (*action == "led_on" || *action == "led_off") {
    setLed(*action == "led_on");
  } else if (*action == "buzzer_beep") {
    publishBuzzerAckIfFinished(client);
    if (!buzzerCommandId.empty()) {
      error = "buzzer_busy";
    } else if (startBuzzer()) {
      buzzerCommandId = *commandId;
      return;
    } else {
      error = "buzzer_unavailable";
    }
  } else {
    error = "unsupported_action";
  }
  publishCommandAck(client, *commandId, *action, error);
}

#endif
