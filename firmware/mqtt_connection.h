#ifndef MQTT_CONNECTION_H
#define MQTT_CONNECTION_H

#include <PubSubClient.h>
#include <stdio.h>

#include "config.h"

constexpr size_t TELEMETRY_PAYLOAD_SIZE = 200;
constexpr char ONLINE_STATUS[] = "{\"online\":true}";

// PubSubClient reserves up to five header bytes and two for the topic length.
static_assert(MQTT_PACKET_BUFFER_SIZE >=
                  MQTT_MAX_HEADER_SIZE + 2 + sizeof(TOPIC_TELEMETRY) - 1 +
                      TELEMETRY_PAYLOAD_SIZE - 1,
              "MQTT packet buffer cannot hold telemetry");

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

inline bool formatMeasurement(char *buffer, size_t size, float value,
                              bool available) {
  int written = available ? snprintf(buffer, size, "%.2f", value)
                          : snprintf(buffer, size, "null");
  return written >= 0 && written < static_cast<int>(size);
}

inline bool publishTelemetry(PubSubClient &client,
                             float waterLevel, bool waterAvailable,
                             float rainMm, float rainRateMmH, bool rainAvailable,
                             int rssi, unsigned long uptimeMs) {
  if (!client.connected()) {
    return false;
  }

  char waterField[48];
  char rainMmField[48];
  char rainRateField[48];
  if (!formatMeasurement(waterField, sizeof(waterField), waterLevel, waterAvailable) ||
      !formatMeasurement(rainMmField, sizeof(rainMmField), rainMm, rainAvailable) ||
      !formatMeasurement(rainRateField, sizeof(rainRateField), rainRateMmH,
                         rainAvailable)) {
    Serial.println("Telemetry measurement formatting failed");
    return false;
  }

  char payload[TELEMETRY_PAYLOAD_SIZE];
  int written = snprintf(
      payload,
      sizeof(payload),
      "{\"device_id\":\"%s\",\"water_level\":%s,\"rain_mm\":%s,"
      "\"rain_rate\":%s,\"rssi\":%d,\"uptime_ms\":%lu}",
      DEVICE_ID,
      waterField,
      rainMmField,
      rainRateField,
      rssi,
      uptimeMs);

  if (written < 0 || written >= static_cast<int>(sizeof(payload))) {
    Serial.println("Telemetry payload too large");
    return false;
  }

  return client.publish(TOPIC_TELEMETRY, payload, false);
}

#endif
