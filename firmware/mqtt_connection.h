#ifndef MQTT_CONNECTION_H
#define MQTT_CONNECTION_H

#include <PubSubClient.h>
#include <stdio.h>

#include "config.h"

constexpr size_t TELEMETRY_PAYLOAD_SIZE = 200;
constexpr size_t HEALTH_PAYLOAD_SIZE = 256;

// PubSubClient reserves up to five header bytes and two for the topic length.
static_assert(MQTT_PACKET_BUFFER_SIZE >=
                  MQTT_MAX_HEADER_SIZE + 2 + sizeof(TOPIC_TELEMETRY) - 1 +
                      TELEMETRY_PAYLOAD_SIZE - 1,
              "MQTT packet buffer cannot hold telemetry");
static_assert(MQTT_PACKET_BUFFER_SIZE >=
                  MQTT_MAX_HEADER_SIZE + 2 + sizeof(TOPIC_STATUS) - 1 +
                      HEALTH_PAYLOAD_SIZE - 1,
              "MQTT packet buffer cannot hold heartbeat");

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

  Serial.println(" connected");
  if (!client.publish(TOPIC_STATUS,
                      "{\"online\":true,\"fw\":\"" FIRMWARE_VERSION "\"}", true)) {
    Serial.println("MQTT online announcement failed");
  }
  if (!client.subscribe(TOPIC_CMD)) {
    Serial.println("MQTT command subscription request failed");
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

// Publish the retained status topic with one health status per sensor.
inline bool publishHealth(PubSubClient &client, const char *waterStatus,
                          const char *rainStatus, int rssi,
                          unsigned long uptimeMs) {
  if (!client.connected()) {
    return false;
  }

  char payload[HEALTH_PAYLOAD_SIZE];
  int written = snprintf(
      payload,
      sizeof(payload),
      "{\"device_id\":\"%s\",\"online\":true,\"fw\":\"" FIRMWARE_VERSION
      "\",\"uptime_ms\":%lu,\"rssi\":%d,"
      "\"sensors\":{\"water_level\":\"%s\",\"rain\":\"%s\"}}",
      DEVICE_ID,
      uptimeMs,
      rssi,
      waterStatus,
      rainStatus);

  if (written < 0 || written >= static_cast<int>(sizeof(payload))) {
    Serial.println("Health payload too large");
    return false;
  }

  return client.publish(TOPIC_STATUS, payload, true);
}

#endif
