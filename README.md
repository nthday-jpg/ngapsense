# NgậpSense — IoT Water Level Monitoring & Flood Warning System

> **Course project.** An IoT prototype built on a simulated ESP32.
> It does not connect to real drainage infrastructure.

> **Current implementation — local PostgreSQL storage and station read APIs.** FastAPI exposes
> station list, latest reading, status, history, and alerts alongside the two health endpoints.
> The local seed script populates PostgreSQL for frontend development. The ESP32 publishes MQTT,
> which a standalone listener prints. Streamlit remains a placeholder.

---

## 1. Overview

**NgậpSense** (from Vietnamese *ngập* — flooding — and *sense*) collects **water level** and **rainfall**
data from sensors and publishes it over **MQTT**. The planned dashboard shows live and historical
readings stored by the backend. Configured thresholds will drive dashboard alerts and remote notifications.
Extensions include a short-term water level forecast and demo device controls.

The ESP32 and its sensors run in the **Wokwi simulator**, so the system can be demonstrated without hardware.

## 2. Objectives

- Collect water level and rainfall readings and publish them via MQTT.
- Store time-series data and visualize current and historical values.
- Raise alerts against configurable thresholds and notify remotely.
- Forecast water level for a short horizon from past readings.
- Send LED and buzzer commands from the dashboard to the demo device.

## 3. Scope

| In scope | Out of scope |
| --- | --- |
| IoT architecture on a simulated test model | City-wide flood forecasting |
| Monitoring, storage, alerting, short-term forecasting | Control of real drainage infrastructure |
| Simulated LED and buzzer controls | Integration with municipal SCADA systems |

## 4. Architecture

Target architecture after MQTT and REST integration.

```mermaid
flowchart LR
  subgraph Edge[Wokwi simulation]
    S1[Water level sensor] --> ESP[ESP32]
    S2[Rain sensor] --> ESP
    ESP --> ACT[LED and buzzer]
  end
  ESP <-->|MQTT| B[(MQTT broker)]
  B <--> BE[Backend API]
  BE <--> DB[(Database)]
  BE --> ML[Forecast service]
  BE <-->|REST| FE[Streamlit dashboard]
  BE --> NOTI[Notifications]
  USER[User] --> FE
```

- **Monitoring:** `Sensor → ESP32 → MQTT broker → Backend → Database → Dashboard`
- **Control:** `Dashboard → Backend → MQTT broker → ESP32 → LED or buzzer`
- Stored readings feed the forecast service; predictions are shown alongside live measurements.

## 5. Components

| Layer | Technology | Role |
| --- | --- | --- |
| Edge | ESP32, HC-SR04, pushbutton simulating a tipping-bucket rain gauge (Wokwi) | Publish readings and health; log received commands |
| Transport | Public EMQX test broker (`broker.emqx.io:1883`) | Relay MQTT messages |
| Backend | FastAPI, SQLAlchemy, psycopg, standalone paho-mqtt listener | Station read APIs, health checks, and a separate MQTT logging tool |
| Database | PostgreSQL | Stations, separate water level and rainfall readings, alerts, and a user table for future authentication |
| Analytics | scikit-learn | Standalone water level forecast prototype in `AI/`, with backend integration planned |
| Dashboard | Streamlit | Placeholder for live readings, history, alerts, and controls |

## 6. Functional Requirements & Progress

**Status:** ✅ Done · 🚧 In progress · ⬜ Not started · 🔶 Extension

| ID | Feature | Description | Priority | Status |
| --- | --- | --- | --- | --- |
| FR01 | Water level monitoring | Read level via sensor and ESP32, publish over MQTT | Core | ✅ |
| FR02 | Rainfall tracking | Read rain sensor, process and publish measurements | Core | ✅ |
| FR03 | Data display | Show current level, rainfall, and system status | Core | ⬜ |
| FR04 | Data storage | Store time-series readings in PostgreSQL. Seed data is available and MQTT ingestion is planned | Core | 🚧 |
| FR05 | Historical visualization | The API queries readings over a selected time range. Dashboard charts are planned | Core | 🚧 |
| FR06 | Flood risk alert | Compare level with thresholds; alert on dashboard and/or device | Core | ⬜ |
| FR07 | Remote notification | Email or push message when an alert condition is met | Core | ⬜ |
| FR08 | Water level forecast | Short-horizon forecast from historical data | Extension | 🔶 |
| FR09 | Demo device control | Send LED and buzzer commands and track their results | Extension | 🔶 |
| FR10 | Device status monitoring | Publish device health and expose stored status via REST. Dashboard integration is planned | Optional | 🚧 |
| FR11 | Access management | Sign in with a provisioned administrator account and authenticate protected actions | Optional | ⬜ |
| FR12 | System information query | Look up current level, history, and alert state | Optional | ⬜ |

FR01–FR07 are the core monitoring and alerting scope; FR08–FR09 are extensions; FR10–FR12 depend on time.

## 7. Target Specifications

| Item | Target |
| --- | --- |
| Firmware cadence | Water level sampled every 1 s, valid telemetry sent every 5 s while connected |
| Update latency | ≤ 3 s from MQTT publication to dashboard |
| Alert thresholds | 30 cm watch, 50 cm warning, 80 cm danger |
| Retention | At least 30 days of readings |
| Forecast horizon | 15–60 min, evaluated with MAE/RMSE |
| Connectivity loss | Device auto-reconnects to the broker |
| Health reporting | Sensor health published every 30 s and after reconnect |

## 8. MQTT Contract

The firmware uses the public test broker `broker.emqx.io:1883` without authentication or TLS, with
topic root `ngapsense`. The configured device ID is `esp32-01-7f3a9c`. The standalone
`backend/mqtt_listener.py` subscribes to `telemetry`, `status`, `alert`, and `cmd/ack` for all
device IDs and prints the messages. FastAPI and Streamlit currently run independently of MQTT.

### Implemented on the ESP32

| Topic | Direction | Current behavior |
| --- | --- | --- |
| `ngapsense/{device_id}/telemetry` | ESP32 → backend | Sensor readings, QoS 0, non-retained |
| `ngapsense/{device_id}/status` | ESP32 or broker → backend | Retained connection announcement and heartbeat at QoS 0, retained Last Will configured at QoS 1 |
| `ngapsense/{device_id}/alert` | ESP32 → backend | Reserved. The listener subscribes, and the firmware sends no alerts |
| `ngapsense/{device_id}/cmd` | Backend → ESP32 | ESP32 subscribes at QoS 0 and logs the payload |
| `ngapsense/{device_id}/cmd/ack` | ESP32 → backend | `{"result":"received"}` confirms receipt, QoS 0, non-retained |

**Telemetry** is published every 5 s while connected and when a valid water level is available. A
failed ultrasonic read suppresses the telemetry message.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "water_level": 42.5,
  "rain_mm": 1.68,
  "rain_rate": 16.76,
  "rssi": -55,
  "uptime_ms": 120000
}
```

| Field | JSON type | Meaning |
| --- | --- | --- |
| `device_id` | string | Station identifier in the topic and payload |
| `water_level` | number | Water height above the bottom of the tank in cm |
| `rain_mm` | number | Total rainfall in mm since boot. Each tip adds 0.2794 mm, and reboot resets the total |
| `rain_rate` | number | Rainfall intensity in mm/h, calculated from bucket tips in the preceding 60 s and scaled to one hour |
| `rssi` | integer | Wi-Fi received signal strength in dBm |
| `uptime_ms` | integer | ESP32 `millis()` counter in ms since boot, subject to counter wraparound |

The firmware serializes the three measurements to two decimal places. The ESP32 sends no wall-clock
timestamp. The planned backend adds a UTC `timestamp` when it receives a reading.

**Status** has three payload forms. The ESP32 publishes `{"online":true,"fw":"0.1.0"}` on each MQTT
connection. It publishes the following health heartbeat when the main loop detects a connection and
then every 30 s while connected, including when the water sensor fails.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "online": true,
  "fw": "0.1.0",
  "uptime_ms": 120000,
  "rssi": -55,
  "sensors": {
    "water_level": "HEALTHY",
    "rain": "HEALTHY"
  }
}
```

The broker publishes the Last Will `{"online":false}` on an unexpected disconnect. Each retained
status replaces the previous retained status for the station. A new subscriber can receive this
stored message immediately.

`online` is a boolean. `fw` is the firmware version string. The `uptime_ms` and `rssi` fields use
the same types and units as telemetry. `sensors.water_level` and `sensors.rain` are health strings.

| Status | Water sensor | Rain sensor |
| --- | --- | --- |
| `HEALTHY` | Valid readings without a recent failure | Contact passes the stuck check |
| `DEGRADED` | No valid reading yet, or one or two consecutive failures, unless an `ERROR` condition applies | — |
| `ERROR` | Three consecutive failures or more than 15 s since the last valid reading | Contact closed for at least 5 min |

A water sensor read fails when there is no echo or the measured distance is outside 2–400 cm.
Station connectivity is represented separately by `online`.

### Planned backend handling and device commands

- Take `device_id` from the topic for every message. If the payload supplies a different
  `device_id`, discard the message. For status, require a boolean `online`. Accept `fw`,
  `uptime_ms`, `rssi`, and `sensors` as optional fields. Either sensor key may be omitted within
  `sensors`. Merge supplied fields with the
  last known metadata and expose unknown values as `null` in REST.
- Mark a station online on a live `status` message with `online: true`. The connection announcement
  starts the same 90 s timer as a heartbeat. A retained online replay can populate metadata and
  leaves the timer unchanged. Telemetry also leaves the timer unchanged.
- Mark a station offline immediately on `online: false`, including a retained Last Will, or once
  90 s have elapsed since the last live online status. With no live online status yet, report
  `online: false`. A new live online status restores connectivity.
- Publish commands to `cmd` with **retain disabled**. The payload contains a backend-generated,
  unique string `command_id` and an `action` of `LED_ON`, `LED_OFF`, or `BUZZER_ON`.
  Example command `{"command_id":"cmd-123","action":"LED_ON"}`.
- The ESP32 will publish a non-retained ACK to `cmd/ack` after attempting the action. It echoes
  `command_id` and `action` and sets `result` to `success` or `error`.
  Example ACK `{"command_id":"cmd-123","action":"LED_ON","result":"success"}`.
  The current `{"result":"received"}` ACK cannot complete a command under this contract.

## 9. REST API Contract

The five station read endpoints below are implemented against PostgreSQL and are currently available
without a token for local development. Authentication and command dispatch are planned. The access
rules and **401** responses below describe the planned interface for provisioned administrator accounts. See
[Running Locally](#11-running-locally) for the health endpoints and examples.

Water level and rainfall readings share a `device_id` and have independent timestamps. They keep
the MQTT measurement names, types, and units. Each reading can include `rssi` and `uptime_ms`,
with `null` for metadata that was unavailable. When MQTT ingestion is added, the current combined
firmware payload can create both readings in the same transaction with the same receipt timestamp.
REST timestamps are RFC 3339 strings in UTC with a `Z` suffix. For each reading this is the backend
receipt time. For alerts it is the detection time, and for commands it is the
acceptance time. Status uses `timestamp` for the backend receipt time of the last accepted status
message, including a retained replay or a Last Will. `last_heartbeat_at` records the last live
`online: true` status and is `null` until the first one arrives. Timing out changes `online` and
leaves both timestamps unchanged.

A station becomes known when the backend accepts valid telemetry or status for its topic. Station
and alert lists use an `items` array, which may be empty. Send request bodies with
`Content-Type: application/json`. Protected endpoints require `Authorization: Bearer <access_token>`.

The codes listed below apply to each endpoint. Protected requests return **401** with a missing or
invalid token. Errors use
`{"detail":"Station not found"}` or a message appropriate to the error. Request validation errors
return **422** with FastAPI's validation details in the `detail` array.
The station read endpoints return **503** with `{"detail":"Database unavailable"}` if the
database cannot serve the query.

### `GET /stations`

List known stations with their current connectivity. Authenticated administrators. No request body or query
parameters. **200** with the list, **401** for an authentication failure.

```json
{
  "items": [
    {"device_id":"esp32-01-7f3a9c","online":true,"last_heartbeat_at":"2026-12-06T01:00:00Z"}
  ]
}
```

### `GET /stations/{device_id}/latest`

Return the latest saved reading for each sensor, including when the station is offline. Each sensor
keeps its own `timestamp`. Authenticated administrators. Supply `device_id` in the path. **200** if at least
one sensor has a reading, with `null` for a sensor that has no readings. **401** for an authentication
failure, **404** for an unknown station or a station without readings from either sensor.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "water": {
    "water_level": 42.5,
    "timestamp": "2026-12-06T01:00:00Z",
    "rssi": -55,
    "uptime_ms": 120000
  },
  "rain": {
    "rain_mm": 1.68,
    "rain_rate": 16.76,
    "timestamp": "2026-12-06T01:00:12Z",
    "rssi": -58,
    "uptime_ms": 132000
  }
}
```

### `GET /stations/{device_id}/status`

Return station connectivity and the last known status fields. Authenticated administrators. Supply
`device_id` in the path. **200** with the status, **401** for an authentication failure, **404**
for an unknown station. For a station known only from telemetry, `online` is `false` and the status
timestamps and metadata are `null`. Both keys in `sensors` are present with individual nullable values.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "online": true,
  "fw": "0.1.0",
  "uptime_ms": 120000,
  "rssi": -55,
  "sensors": {"water_level":"HEALTHY","rain":"HEALTHY"},
  "timestamp": "2026-12-06T01:00:00Z",
  "last_heartbeat_at": "2026-12-06T01:00:00Z"
}
```

### `GET /stations/{device_id}/history`

Return telemetry for a time range. Authenticated administrators. Supply `device_id` in the path and the required
UTC query parameters `start` and `end`, for example
`?start=2026-12-06T01:00:00Z&end=2026-12-06T02:00:00Z`. Both RFC 3339 bounds are inclusive and
`start <= end`. **200** with a `water` array and a `rain` array, each in ascending `timestamp` order.
A sensor with no readings in the selected range has an empty array. **401** for an authentication
failure, **404** for an unknown station, **422** for missing or invalid bounds.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "water": [
    {
      "water_level": 42.5,
      "timestamp": "2026-12-06T01:00:00Z",
      "rssi": -55,
      "uptime_ms": 120000
    }
  ],
  "rain": [
    {
      "rain_mm": 1.68,
      "rain_rate": 16.76,
      "timestamp": "2026-12-06T01:00:12Z",
      "rssi": -58,
      "uptime_ms": 132000
    }
  ]
}
```

### `GET /stations/{device_id}/alerts`

List backend-detected water level alerts in descending `timestamp` order. Authenticated administrators. Supply
`device_id` in the path. An alert's `level` is `watch`, `warning`, or `danger`. `water_level`
is a number in cm. **200** with the list, **401** for an authentication failure, **404** for an unknown
station. A known station without alerts returns `{"items":[]}`.

```json
{
  "items": [
    {"device_id":"esp32-01-7f3a9c","level":"watch","water_level":42.5,"timestamp":"2026-12-06T01:00:00Z"}
  ]
}
```

### `POST /stations/{device_id}/command`

Accept a command for MQTT dispatch. Admin only. Supply `device_id` in the path and a JSON body such
as `{"action":"LED_ON"}`. Use one of the three MQTT actions. The backend generates `command_id`.
**202** with a `pending` command on acceptance, **401** for an authentication failure, **404** for
an unknown station, **409** for an offline station, **422** for an invalid body, or **503** if the
backend cannot accept the command for MQTT dispatch.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "command_id": "cmd-123",
  "action": "LED_ON",
  "result": "pending",
  "timestamp": "2026-12-06T01:00:05Z"
}
```

### `GET /stations/{device_id}/command/{command_id}`

Poll the result of an accepted command. Admin only. Supply both IDs in the path. **200** with the
command record, **401** for an authentication failure, **404** if the station or its command is
unknown.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "command_id": "cmd-123",
  "action": "LED_ON",
  "result": "success",
  "timestamp": "2026-12-06T01:00:05Z"
}
```

`result` starts as `pending` and changes to `success` or `error` on a valid ACK from the same
station with the same `command_id` and `action`. If no matching ACK arrives within 10 s of
acceptance, the backend sets `timeout`. Late or duplicate ACKs leave completed results unchanged.

### `POST /auth/login`

Exchange a provisioned administrator account's credentials for an access token. Public login endpoint.
Send JSON with string fields `email` and
`password`. **200** with a token, **401** for incorrect credentials, **422** for invalid input.

```json
{"access_token":"example-token","token_type":"bearer"}
```

### `GET /auth/me`

Return the current administrator's public profile. Authenticated administrators.
Supply the Bearer token. **200** with the profile, **401** for an authentication failure.

```json
{"user_id":"usr-123","email":"admin@example.com"}
```

## 10. Repository Layout

```
ngapsense/
├── firmware/              # Existing ESP32 firmware, unchanged
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py        # FastAPI application and health endpoints
│   │   ├── api/           # Station read routes
│   │   ├── core/
│   │   │   └── config.py  # DATABASE_URL from environment or root .env
│   │   ├── db/
│   │   │   ├── session.py # Shared engine and get_db dependency
│   │   │   ├── init_db.py # Create application tables
│   │   │   └── seed_db.py # Insert demo stations and readings
│   │   ├── models/        # SQLAlchemy tables
│   │   ├── schemas/       # Pydantic request and response models
│   │   └── services/      # Station queries and connectivity rules
│   ├── mqtt_listener.py   # Existing standalone listener, unchanged
│   ├── .env.example       # Existing MQTT configuration example
│   └── tests/             # Station APIs, configuration, sessions, and health
├── frontend/
│   ├── app.py             # Streamlit placeholder
│   ├── pages/
│   ├── components/
│   └── services/
├── docker-compose.yml     # PostgreSQL only
├── .env.example           # PostgreSQL and DATABASE_URL configuration
├── .python-version
├── pyproject.toml
├── uv.lock
├── main.py                # Original uv starter script, unchanged
└── README.md
```

### Database schema

| Table | Columns and constraints |
| --- | --- |
| `stations` | `device_id` (string PK), `mqtt_online` (boolean default `false`), nullable `last_heartbeat_at` and `status_at`, and nullable `fw`, `uptime_ms`, `rssi`, `water_sensor_status`, and `rain_sensor_status`. |
| `water_level_readings` | `id` (generated integer PK), `device_id` (FK to `stations`), `water_level` (cm), `timestamp`, nullable `rssi` (dBm) and `uptime_ms` (bigint), nullable unique `legacy_telemetry_id`. |
| `rain_readings` | `id` (generated integer PK), `device_id` (FK to `stations`), `rain_mm` (mm since boot), `rain_rate` (mm/h), `timestamp`, nullable `rssi` (dBm) and `uptime_ms` (bigint), nullable unique `legacy_telemetry_id`. |
| `alerts` | `id` (generated integer PK), `device_id` (FK to `stations`), `level` (`watch`, `warning`, `danger`), `water_level` (cm), `timestamp`. |
| `users` | `id` (generated integer PK), unique `username`, `password_hash`. The table is reserved for provisioned administrator accounts. |

All time columns use PostgreSQL `TIMESTAMPTZ`. Both readings tables and alerts have composite indexes on
`(device_id, timestamp, id)`. `id` breaks ties when multiple rows share a timestamp.
`status_at` maps to the REST status `timestamp`. The station row stores metadata from status
messages. `/stations` and `/status` report online only while
`mqtt_online` is true and less than 90 seconds have elapsed since `last_heartbeat_at`. Sensor columns
store the reported MQTT health strings and use SQL `NULL` until those fields arrive.
Python enums define the sensor statuses and alert levels. PostgreSQL stores the existing text values
with `CHECK` constraints, and the REST API returns the same strings.
The local `users` table stores `username`. The planned authentication contract uses `email` as its
login identifier.

## 11. Running Locally

Run commands from the repository root. Prerequisites: Python 3.13+ and
[uv](https://docs.astral.sh/uv/). Use Docker Compose v2 for the bundled PostgreSQL
service, or configure an existing PostgreSQL database. FastAPI needs a valid database URL but can start while PostgreSQL
is offline. Streamlit remains independent. Neither entrypoint connects to MQTT.

Install dependencies from the lockfile:

```powershell
uv sync --locked
```

Prepare the root configuration before starting FastAPI:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Edit .env: choose POSTGRES_PASSWORD and update DATABASE_URL to match.
```

`DATABASE_URL` in the process environment takes priority over the root `.env`.
The file is located relative to the backend source, independently of the working
directory; `backend/.env` remains reserved for the existing MQTT listener.
The backend does not construct credentials from `POSTGRES_*`; those variables
configure Docker Compose. For the example configuration:

```dotenv
POSTGRES_DB=ngapsense
POSTGRES_USER=ngapsense
POSTGRES_PASSWORD=change_me_local
POSTGRES_PORT=5432
DATABASE_URL=postgresql+psycopg://ngapsense:change_me_local@127.0.0.1:5432/ngapsense
```

Keep the username, password, database, and port in both places consistent. Use
the raw password for `POSTGRES_PASSWORD`; percent-encode reserved characters
only inside the URL (for example `@` becomes `%40`). Do not commit `.env`.
Missing/invalid `DATABASE_URL` prevents API startup with a clear configuration
error that does not include the supplied value. Restart FastAPI after changing
the URL because its engine is cached for the process lifetime.
For Supabase, use its PostgreSQL connection details with the `postgresql+psycopg://` scheme
and the required SSL settings. The database role needs permission to create the application tables.

Start the bundled PostgreSQL service when using Docker Compose:

```powershell
docker compose config --quiet
docker compose up -d --wait postgres
docker compose ps
```

Initialize the tables and optionally insert the local demo data:

```powershell
uv run --directory backend python -m app.db.init_db
uv run --directory backend python -m app.db.seed_db
```

`init_db` creates missing tables with `metadata.create_all()`. On databases initialized before the
split, it copies each row from the old `telemetry` table into both readings tables, preserving the
original timestamp and metadata. The old table stays intact. `legacy_telemetry_id` prevents duplicates
when running the script again. Run `init_db` before restarting the upgraded backend.
For databases created with the older `users` schema, `init_db` preserves the existing table and its
legacy `role` column. The application model uses `id`, `username`, and `password_hash`.
`seed_db` inserts `demo-esp32-01` and `demo-esp32-02` along with their telemetry and alerts.
It skips any demo ID already present, preserving that station and its data on reruns.
New demo stations have water level readings every 5 seconds and rainfall readings every 15 seconds,
starting 8 seconds after the first water level reading.
On initial insert the first station starts online and times out after 90 seconds without new live
status. The second starts offline. The stored readings and alerts stay available after timeout.
Both scripts run explicitly and seed creates no users.

Start FastAPI in terminal 1:

```powershell
uv run uvicorn app.main:app --app-dir backend --reload --port 8000
```

Open <http://127.0.0.1:8000/health> (HTTP 200, `{"status":"ok"}`), or run:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Open <http://127.0.0.1:8000/docs>, expand a **Stations** operation, and use **Try it out**
to call it. The commands below query the same routes using the demo data.

```powershell
$base = 'http://127.0.0.1:8000/stations'
$device = 'demo-esp32-01'
Invoke-RestMethod $base
$latest = Invoke-RestMethod "$base/$device/latest"
$latest
Invoke-RestMethod "$base/$device/status"
$end = [datetimeoffset]$latest.water.timestamp
$startUtc = $end.AddMinutes(-5).UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')
$endUtc = $end.UtcDateTime.ToString('yyyy-MM-ddTHH:mm:ssZ')
Invoke-RestMethod "$base/$device/history?start=$startUtc&end=$endUtc"
Invoke-RestMethod "$base/$device/alerts"
```

Start Streamlit in terminal 2:

```powershell
uv run streamlit run frontend/app.py --server.port 8501
```

Open <http://localhost:8501> to see the NgậpSense title and placeholder message.
There are no charts, simulated readings, or API calls.

`POSTGRES_PORT` selects the local port (default `5432`), bound to
`127.0.0.1`. PostgreSQL 17 uses the named `postgres_data` volume and has a readiness
healthcheck. Stop it while retaining data with:

```powershell
docker compose down
```

The image initializes the database/user on its first start with an empty volume.
Changing `.env` later does not change credentials in an existing volume.
Check the database connection through FastAPI:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/db
```

Expected: HTTP 200 with `{"database":"connected"}`. When PostgreSQL is unavailable,
the endpoint returns HTTP 503 with `{"database":"unavailable"}` while `/health`
continues to return HTTP 200. PowerShell `Invoke-RestMethod` reports non-2xx as an
error; use `curl.exe -i http://127.0.0.1:8000/health/db` to see the status/body directly.

To check stop/restart recovery without restarting FastAPI:

```powershell
docker compose stop postgres
curl.exe -i http://127.0.0.1:8000/health/db  # Expected: 503
curl.exe -i http://127.0.0.1:8000/health     # Expected: 200
docker compose up -d --wait postgres
curl.exe -i http://127.0.0.1:8000/health/db  # Expected: 200
```

The synchronous SQLAlchemy engine is created once at API startup without opening
a connection. It uses `pool_pre_ping=True`, a pool of 5 connections with 5 overflow
slots, a 5-second pool wait timeout, and a 3-second connection timeout. `/health/db`
runs `SELECT 1` in a worker thread through `get_db()`. Every dependency invocation
creates its own session; closing it rolls back unfinished transactions and returns
the connection to the pool. The engine is disposed on application shutdown. There
is no automatic commit, schema creation, or retry of a failed transaction. A later
request can reconnect after PostgreSQL recovers.

Common connection problems:

- **Missing/invalid URL:** set `DATABASE_URL` in the root `.env` using
  `postgresql+psycopg://`. An existing process environment value overrides the file.
- **Connection refused / 503:** check `docker compose ps`, wait for PostgreSQL to
  become healthy, and ensure the URL uses `127.0.0.1` and the published host port.
- **Port already in use:** change `POSTGRES_PORT` and the port in `DATABASE_URL`,
  then recreate the container and restart FastAPI.
- **Authentication failure:** check that the URL matches the credentials used to
  initialize the existing volume. Editing `.env` does not alter an existing
  PostgreSQL user/password. Preserve the volume when diagnosing this issue.
- **Special characters in password:** percent-encode them in `DATABASE_URL` only.

Run automated checks independently of a running PostgreSQL server:

```powershell
uv run pytest -q
git diff --check
```

The development dependencies are pytest and httpx2 (required by the installed
FastAPI/Starlette TestClient). Tests isolate `.env` and credentials, check a real
psycopg connection refusal on a reserved local port, and use in-memory SQLite for
session cleanup and station read queries. The local setup above exercises PostgreSQL
schema creation, seed data, and HTTP requests.

The existing MQTT listener still loads `backend/.env`, independently of the root
`.env`. To run that existing tool separately (optional):

```powershell
Copy-Item backend/.env.example backend/.env  # First setup only; keep existing settings.
uv run python backend/mqtt_listener.py
```

### Step 2 verification (2026-10-26)

- `uv run pytest -q`: **21 passed**, without warnings. Configuration validation,
  environment precedence, secret-safe errors, lazy engine construction, separate
  sessions, rollback/connection release on success and failure, and pool disposal
  at API shutdown were checked.
- HTTP tests checked 200/503/200 recovery in the same API lifecycle with a mocked
  session, plus SQLAlchemy pool-timeout handling. SQLite session checks used only
  `SELECT 1` and created no tables.
- A real Uvicorn process started against an unreachable local database port.
  Two real psycopg connection attempts returned HTTP 503 from `/health/db`;
  `/health` remained HTTP 200 and the API stayed alive. The verification process
  was stopped; its logs contained neither the test password nor connection URL.
- `uv sync --locked`, `uv lock --check`, and `git diff --check` passed.
- Docker was still unavailable. PostgreSQL container health, a successful real
  PostgreSQL connection/HTTP 200, and stop/restart recovery with a real database
  remain **unverified**. Run the manual commands above in a Docker-enabled environment.
- Firmware, frontend, the MQTT listener, its environment example, and Docker
  Compose were preserved. No broker or ESP32 simulation was rerun for this step.

### Historical Step 1 verification (2026-10-26)

- `uv sync --locked`, `uv lock --check`, and `git diff --check` passed.
- A real Uvicorn process started; `/health` returned HTTP 200 and `{"status":"ok"}`.
  OpenAPI listed `/health` as the only application endpoint.
- A real Streamlit process started; its health endpoint and HTML shell returned
  HTTP 200. Streamlit AppTest confirmed the title, description, and placeholder
  without exceptions. Browser visual inspection was unavailable in this environment.
- YAML syntax and the Compose environment/volume/healthcheck structure were checked.
  Docker was unavailable, so `docker compose config` and PostgreSQL startup/readiness
  were not verified at runtime.
- SHA-256 comparison confirmed all tracked firmware files, `backend/mqtt_listener.py`,
  and `backend/.env.example` were unchanged. ESP32 simulation and broker connectivity
  were not rerun. Temporary verification servers were stopped.

## 12. Future Work

Future work includes MQTT ingestion, dashboard integration, authentication, automatic alert detection
and notifications, chatbot queries, device controls, forecast integration, and cloud deployment.

## 13. Roadmap

| Phase | Work | Deliverable |
| --- | --- | --- |
| M1 | Broker setup, Wokwi diagram, pin map | Working simulation |
| M2 | Sketch: sensor reads and MQTT publish | Telemetry stream |
| M3 | Backend, database, dashboard | FR01–FR05 |
| M4 | Threshold alerts and notifications | FR06–FR07 |
| M5 | Demo device control and station status | FR09–FR10 |
| M6 | Forecast model and evaluation | FR08, results |
| M7 | Deploy, test, demo, report | Final submission |

## 14. Limitations

- Simulated sensing: readings come from virtual inputs, so real sensor error is not measured.
- Forecasts are indicative only and not suitable for operational use.
