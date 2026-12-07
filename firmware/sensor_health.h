#ifndef SENSOR_HEALTH_H
#define SENSOR_HEALTH_H

#include <Arduino.h>

// Sensor health is inferred from evidence rather than from a self-test:
//   1. read errors       - no echo / out-of-range distance
//   2. valid data range  - the distance must be usable by the HC-SR04
//   3. stale data        - no valid reading for WATER_STALE_MS
//
// Reported status values:
//   HEALTHY   recent data passes all checks
//   DEGRADED  a few read errors, or no reading yet
//   ERROR     repeated read errors or no valid data for too long
//
// OFFLINE is not a sensor state: it is reported separately by the MQTT
// last-will message when the device loses its connection.

const unsigned long WATER_STALE_MS = 15000UL;
const unsigned int WATER_MAX_CONSECUTIVE_ERRORS = 3;
const unsigned long RAIN_STUCK_MS = 300000UL;

struct WaterSensorHealth {
  unsigned long lastOkMs;
  unsigned int consecutiveErrors;
  bool hasReading;
};

WaterSensorHealth waterHealth = {0, 0, false};

inline void recordWaterReading(float levelCm, unsigned long now) {
  if (levelCm < 0) {
    waterHealth.consecutiveErrors++;
    return;
  }

  waterHealth.lastOkMs = now;
  waterHealth.consecutiveErrors = 0;
  waterHealth.hasReading = true;
}

inline const char *waterHealthStatus(unsigned long now) {
  if (waterHealth.consecutiveErrors >= WATER_MAX_CONSECUTIVE_ERRORS) {
    return "ERROR";
  }
  if (waterHealth.hasReading && now - waterHealth.lastOkMs > WATER_STALE_MS) {
    return "ERROR";
  }
  if (waterHealth.consecutiveErrors > 0 || !waterHealth.hasReading) {
    return "DEGRADED";
  }
  return "HEALTHY";
}

struct RainSensorHealth {
  unsigned long pinLowSinceMs;
  bool stuck;
};

RainSensorHealth rainHealth = {0, false};

inline void recordRainPinState(int reading, unsigned long changedAt,
                               unsigned long now) {
  // Latch a stuck contact until it opens, including across millis() wraparound.
  rainHealth.stuck = reading == LOW &&
                     ((rainHealth.stuck && changedAt == rainHealth.pinLowSinceMs) ||
                      now - changedAt >= RAIN_STUCK_MS);
  rainHealth.pinLowSinceMs = changedAt;
}

inline const char *rainHealthStatus() {
  // HEALTHY means the stuck-contact check has detected no fault.
  return rainHealth.stuck ? "ERROR" : "HEALTHY";
}

#endif
