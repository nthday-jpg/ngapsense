#include <WiFi.h>
#include <PubSubClient.h>

#include "config.h"
#include "wifi_connection.h"
#include "mqtt_connection.h"
#include "water_sensor.h"
#include "rain_sensor.h"
#include "servo_control.h"
#include "led_control.h"
#include "buzzer_control.h"
#include "mqtt_commands.h"

WiFiClient netClient;
PubSubClient mqttClient(netClient);
unsigned long lastTelemetry = 0;
bool bootPending = true;

void onMqttMessage(char *topic, uint8_t *payload, unsigned int length) {
  if (strcmp(topic, TOPIC_CMD) == 0) {
    handleMqttCommand(payload, length);
  }
}

void setup() {
  Serial.begin(115200);

  setupWaterSensor();
  setupRainSensor();
  setupLed();
  setupBuzzer();
  setupServoControl();
  lastTelemetry = millis();
  setupWiFi();
  netClient.setConnectionTimeout(MQTT_TCP_CONNECT_TIMEOUT_MS);
  setupMqtt(mqttClient, onMqttMessage);
}

void publishTelemetry(float rainTotal, float rainDelta, float rainRate) {
  float waterLevel = readWaterLevel();
  bool waterAvailable = waterLevel != WATER_LEVEL_UNAVAILABLE;

  nlohmann::json telemetry = {
      {"water_level", waterAvailable ? nlohmann::json(waterLevel) : nlohmann::json(nullptr)},
      {"rain_mm", rainTotal},
      {"rain_delta_mm", rainDelta},
      {"rain_rate", rainRate},
      {"uptime_ms", millis()},
      {"boot", bootPending && waterAvailable},
  };
  const std::string payload = telemetry.dump();
  if (mqttClient.publish(TOPIC_TELEMETRY, payload.c_str())) {
    if (waterAvailable) {
      bootPending = false;
    }
    Serial.printf("MQTT telemetry sent: %s\n", payload.c_str());
  } else {
    Serial.println("Telemetry publish failed");
  }
}

void loop() {
  unsigned long now = millis();
  updateRainSensor();
  updateLed(now);
  if (now - lastTelemetry >= TELEMETRY_INTERVAL_MS) {
    lastTelemetry = now;
    // Advance the rain interval even offline so lost samples stay unobserved.
    RainReading rain = readRainSensor();
    if (WiFi.status() == WL_CONNECTED && mqttClient.connected()) {
      publishTelemetry(rain.totalMm, rain.deltaMm, rain.rateMmH);
    }
  }
  if (ensureWiFi() && ensureMqtt(mqttClient)) {
    mqttClient.loop();
  }
  delay(10);
}
