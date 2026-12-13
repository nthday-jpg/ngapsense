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

constexpr size_t MAX_COMMAND_PAYLOAD_SIZE = 256;
constexpr size_t MAX_COMMAND_ID_SIZE = 64;
// A byte can take up to six characters as a JSON escape (\u00XX).
constexpr size_t MAX_ACK_PAYLOAD_SIZE =
    MAX_COMMAND_ID_SIZE * 6 +
    sizeof(R"({"command_id":"","result":"error","error":"buzzer_unavailable"})") - 1;
static_assert(MQTT_PACKET_BUFFER_SIZE >=
                  MQTT_MAX_HEADER_SIZE + 2 + sizeof(TOPIC_CMD_ACK) - 1 +
                      MAX_ACK_PAYLOAD_SIZE,
              "MQTT packet buffer cannot hold the largest command ACK");

static std::string buzzerCommandId;

inline void publishCommandAck(PubSubClient &client, const std::string &commandId,
                              const char *error) {
  nlohmann::json ack = {{"command_id", commandId},
                        {"result", error != nullptr ? "error" : "success"}};
  if (error != nullptr) {
    ack["error"] = error;
  }

  const std::string payload = ack.dump();
  if (client.publish(TOPIC_CMD_ACK, payload.c_str(), false)) {
    Serial.printf("MQTT command ACK sent: %s\n", payload.c_str());
  } else {
    Serial.printf("MQTT command ACK publish failed: %s\n", payload.c_str());
  }
}

inline void publishBuzzerAckIfFinished(PubSubClient &client) {
  BuzzerState state = getBuzzerState();
  if (buzzerCommandId.empty() || state == BuzzerState::Playing) {
    return;
  }

  publishCommandAck(client, buzzerCommandId,
                    state == BuzzerState::Stopped ? nullptr : "buzzer_unavailable");
  buzzerCommandId.clear();
}

inline void handleMqttCommand(PubSubClient &client, const uint8_t *payload,
                              unsigned int length) {
  // The parser can treat a raw NUL as end of input even with a bounded range.
  if (length > MAX_COMMAND_PAYLOAD_SIZE || memchr(payload, '\0', length) != nullptr) {
    return;
  }

  nlohmann::json command = nlohmann::json::parse(payload, payload + length, nullptr, false);
  if (!command.is_object()) {
    return;
  }

  const std::string *commandId = command["command_id"].get_ptr<const std::string *>();
  if (commandId == nullptr || commandId->empty() || commandId->size() > MAX_COMMAND_ID_SIZE) {
    return;
  }

  // Only exact JSON strings match these actions. A missing field is null.
  const nlohmann::json &action = command["action"];
  const char *error = nullptr;
  if (action == "led_on" || action == "led_off") {
    const bool on = action == "led_on";
    setLed(on);
    Serial.println(on ? "LED on" : "LED off");
  } else if (action == "buzzer_beep") {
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
    error = "invalid_action";
  }
  publishCommandAck(client, *commandId, error);
}

#endif
