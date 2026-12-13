#ifndef MQTT_CONNECTION_H
#define MQTT_CONNECTION_H

#include <PubSubClient.h>

#include "config.h"

constexpr char ONLINE_STATUS[] = "{\"online\":true}";

inline void setupMqtt(PubSubClient &client,
                      void (*callback)(char *, uint8_t *, unsigned int)) {
  client.setServer(MQTT_HOST, MQTT_PORT);
  client.setCallback(callback);
  client.setSocketTimeout(MQTT_SOCKET_TIMEOUT_S);
  if (!client.setBufferSize(MQTT_PACKET_BUFFER_SIZE)) {
    Serial.println("MQTT packet buffer allocation failed");
  }
}

inline bool ensureMqtt(PubSubClient &client) {
  if (client.connected()) {
    return true;
  }

  static unsigned long lastAttempt = millis() - MQTT_RETRY_INTERVAL_MS;
  unsigned long now = millis();
  if (now - lastAttempt < MQTT_RETRY_INTERVAL_MS) {
    return false;
  }
  lastAttempt = now;

  Serial.print("Connecting to MQTT broker...");

  // The last-will message marks the device offline if it disconnects.
  bool connected = client.connect(
      DEVICE_ID,
      nullptr,
      nullptr,
      TOPIC_STATUS,
      1,
      true,
      "{\"online\":false}");

  if (!connected) {
    Serial.print(" failed, rc=");
    Serial.println(client.state());
    return false;
  }

  if (!client.subscribe(TOPIC_CMD)) {
    Serial.println(" command subscription request failed");
    client.disconnect();
    return false;
  }

  Serial.println(" connected");
  if (!client.publish(TOPIC_STATUS, ONLINE_STATUS, true)) {
    Serial.println("MQTT online announcement failed");
  }
  return true;
}

#endif
