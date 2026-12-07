# NgậpSense — IoT Water Level Monitoring & Flood Warning System

NgậpSense is a course project for monitoring water level and rainfall from an ESP32 simulated in
Wokwi. The project targets a local monitoring dashboard and threshold-based flood warnings. Its
scope is a simulated station and demo actuators. Control of real drainage infrastructure and
city-wide forecasting are outside the project scope.

## Architecture and progress

```mermaid
flowchart LR
  ESP[Wokwi ESP32 and sensors] --> Broker[EMQX MQTT broker]
  Broker --> Listener[Standalone MQTT listener]
  Broker -. planned ingestion .-> API[FastAPI]
  API <--> DB[(PostgreSQL)]
  UI[Streamlit] --> API
```

| Component | Current status |
| --- | --- |
| ESP32 and MQTT | An HC-SR04 measures water level and a pushbutton simulates a tipping-bucket rain gauge. Firmware publishes measurements and device health. The paho-mqtt listener prints messages. |
| Backend and storage | FastAPI, Pydantic, SQLAlchemy ORM, and psycopg provide health checks and station read APIs. PostgreSQL runs locally or on Supabase. Demo data supports frontend development. |
| Dashboard and analytics | Streamlit displays the latest measurements, station connectivity, sensor health, recent alerts, and historical charts over REST. The standalone scikit-learn prototype in `AI/` awaits integration. |

## MQTT contract

The firmware uses the public test broker `broker.emqx.io:1883` and device ID `esp32-01-7f3a9c`.
Topics below are relative to `ngapsense/{device_id}/`.

### Current firmware

| Topic suffix | Behavior |
| --- | --- |
| `telemetry` | Combined water and rain payload, QoS 0, non-retained. Sent every 5 s while connected and a valid water reading is available. A water read failure suppresses the combined message. |
| `status` | Retained online announcement and 30 s health heartbeat at QoS 0. The broker publishes a retained QoS 1 Last Will. |
| `alert` | Reserved. The listener subscribes, and the firmware sends no alerts. |
| `cmd` | The ESP32 subscribes at QoS 0 and logs the payload. |
| `cmd/ack` | Non-retained QoS 0 ACK with `{"result":"received"}`. |

The combined telemetry has `device_id`, `water_level`, `rain_mm`, `rain_rate`, `rssi`, and
`uptime_ms`. It carries no wall-clock timestamp. The listener subscribes to `telemetry`, `status`,
`alert`, and `cmd/ack`. It runs independently of FastAPI.

The online announcement is `{"online":true,"fw":"0.1.0"}`. The Last Will is `{"online":false}`.
The heartbeat runs after connecting and every 30 s, including when the water sensor fails.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "online": true,
  "fw": "0.1.0",
  "uptime_ms": 120000,
  "rssi": -55,
  "sensors": {"water_level": "HEALTHY", "rain": "HEALTHY"}
}
```

Water sensor health is `HEALTHY`, `DEGRADED`, or `ERROR`. A failed read has no echo or a
distance outside 2–400 cm. Three consecutive failures or more than 15 s since the last valid
reading give `ERROR`. One or two failures, or no valid reading yet, give `DEGRADED` unless
the error condition applies. Rain sensor health is `HEALTHY` unless the contact stays closed
for at least five minutes, when it becomes `ERROR`. Device connectivity is separate.

### Planned telemetry and backend handling

`ngapsense/{device_id}/telemetry/water`

```json
{"device_id":"esp32-01","water_level":25.4,"rssi":-55,"uptime_ms":120000}
```

`ngapsense/{device_id}/telemetry/rain`

```json
{"device_id":"esp32-01","rain_mm":12.57,"rain_rate":16.76,"rssi":-55,"uptime_ms":120000}
```

- `water_level` is in cm, `rain_mm` is accumulated rainfall in mm since boot, and `rain_rate`
  is in mm/h. Zero is a valid reading. `rssi` is in dBm and `uptime_ms` is the ESP32 counter in ms.
- The planned cadence is 5 s for water, 60 s for rain, and 30 s for heartbeat, with a 90 s
  heartbeat timeout. An error in one sensor leaves the other sensor free to publish. The backend
  adds a UTC receipt timestamp to each message independently.
- Use the topic's `device_id` and discard messages with a conflicting payload ID. A station
  becomes known on valid telemetry or status. For `status`,
  require boolean `online` and merge optional `fw`, `uptime_ms`, `rssi` and supplied sensor keys
  with the last known values. A live online message starts or renews the 90 s heartbeat timer.
  Retained online status can update metadata without renewing it. Telemetry leaves the timer
  untouched. An offline status, including Last Will, marks the station offline immediately.
- Planned commands are non-retained and use a unique `command_id` with action `LED_ON`, `LED_OFF`,
  or `BUZZER_ON`, for example `{"command_id":"cmd-123","action":"LED_ON"}`. The non-retained ACK
  echoes both fields and sets `result` to `success` or `error` after attempting the action, for
  example `{"command_id":"cmd-123","action":"LED_ON","result":"success"}`.
  The current receipt-only ACK cannot complete a planned command.

The firmware and listener still use the current topics. The telemetry split and database ingestion
are planned for the MQTT integration stage. When adding ingestion, the backend needs an allowlist
of accepted `device_id` values. The unauthenticated public EMQX broker is suitable only for
simulation. An allowlist cannot prevent impersonation of an accepted ID.

## REST API

### Implemented

Local development endpoints are available without authentication. Inspect their schemas at
`/docs`. All response timestamps are UTC with a `Z` suffix.

| Endpoint | Response |
| --- | --- |
| `GET /health` | **200** with `{"status":"ok"}`, independent of PostgreSQL. |
| `GET /health/db` | **200** with `{"database":"connected"}`, or **503** with `{"database":"unavailable"}`. |
| `GET /stations` | `{"items":[...]}` containing `device_id`, `online`, and nullable `last_heartbeat_at` per station. |
| `GET /stations/{device_id}/latest` | `device_id`, `water`, and `rain`. A known station returns **200**, including when offline or missing any or all readings. A missing sensor reading is `null`. |
| `GET /stations/{device_id}/status` | The list entry fields plus `fw`, `rssi`, `uptime_ms`, `sensors` with nullable `water_level` and `rain` states, and `timestamp` for the last status. Unknown metadata is `null`. |
| `GET /stations/{device_id}/history` | `device_id` and separate `water` and `rain` arrays in ascending timestamp and ID order. Empty series return `[]`. |
| `GET /stations/{device_id}/alerts` | `{"items":[...]}` containing up to the **100** most recent alerts in descending timestamp and ID order. Each item has `device_id`, `level`, `water_level` in cm, and `timestamp`. |

Each water or rain reading includes the respective measurement fields from MQTT, its own
`timestamp`, and nullable `rssi` and `uptime_ms`. Latest picks the greatest ID when timestamps
tie. An empty station returns `{"device_id":"esp32-01","water":null,"rain":null}`.
`last_heartbeat_at` tracks live online status. The read API reports a station online only
while `mqtt_online` is true and its last heartbeat is less than 90 s old.

History requires inclusive `start` and `end` query parameters with a timezone. Use UTC or a
UTC offset, for example `?start=2026-12-06T08:00:00%2B07:00&end=2026-12-06T02:00:00Z`.
The API compares the bounds in UTC. Missing or invalid bounds, `start > end`, and ranges
over 24 hours return **422**. An unknown station returns **404**. Station reads return **503**
for connection failures or pool timeouts. Database query or schema errors return **500** with
`{"detail":"Internal server error"}`.

### Planned

All accounts are provisioned administrators with equal access. Public registration is outside the
product scope. Authentication and account registration are unimplemented, and the course report
must record that status.

| Endpoint | Planned contract |
| --- | --- |
| `POST /auth/login` | JSON `{"username":"admin","password":"example-password"}` returns **200** with `{"access_token":"example-token","token_type":"bearer"}`. Invalid credentials return **401** and malformed requests return **422**. |
| `GET /auth/me` | A Bearer token returns **200** with `{"user_id":"usr-123","username":"admin"}`. Missing or invalid tokens return **401**. |
| `POST /stations/{device_id}/command` | Bearer token and JSON such as `{"action":"LED_ON"}`. **202** returns `device_id`, `command_id`, `action`, `result: pending`, and acceptance `timestamp`. Errors are **401** for invalid access, **404** for unknown station, **409** for offline, **422** for invalid input, or **503** if dispatch cannot be accepted. |
| `GET /stations/{device_id}/command/{command_id}` | Bearer token. **200** returns the command record, **401** for invalid access, or **404** for unknown station or command. A matching ACK updates the result to `success` or `error`. After 10 s without one the result is `timeout`. Late or duplicate ACKs leave completed results unchanged. |

## Database schema

| Table | Fields |
| --- | --- |
| `stations` | `device_id` (PK), `mqtt_online` (default false), nullable `last_heartbeat_at`, `status_at`, `fw`, `uptime_ms`, `rssi`, `water_sensor_status`, and `rain_sensor_status`. |
| `water_level_readings` | Generated `id` (PK), `device_id` (FK to `stations`), `water_level`, `timestamp`, nullable `rssi` and `uptime_ms`. |
| `rain_readings` | Generated `id` (PK), `device_id` (FK to `stations`), `rain_mm`, `rain_rate`, `timestamp`, nullable `rssi` and `uptime_ms`. |
| `alerts` | Generated `id` (PK), `device_id` (FK to `stations`), `level` (`watch`, `warning`, `danger`), `water_level`, and `timestamp`. |
| `users` | Generated `id` (PK), unique `username`, and `password_hash` for provisioned accounts. |

Times use `TIMESTAMPTZ`. Both reading tables and the alerts table index
`(device_id, timestamp, id)`. Sensor states and alert levels have enum checks. Measurements must
be finite and nonnegative. An uptime is either `NULL` or a nonnegative bigint.

## Run locally

From the repository root, use Python 3.13+, uv, and Docker Compose or an existing PostgreSQL
database. Copy the root `.env.example` to `.env` on first setup and set matching PostgreSQL
credentials in `POSTGRES_*` and `DATABASE_URL`. Use scheme `postgresql+psycopg://` and percent-encode
reserved characters in the URL password. A process `DATABASE_URL` overrides `.env`. For Supabase,
use its PostgreSQL connection details and required SSL settings.

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --directory backend python -m app.db.init_db
uv run --directory backend python -m app.db.seed_db
uv run uvicorn app.main:app --app-dir backend --reload --port 8000
```

FastAPI starts with a valid URL even when PostgreSQL is offline. In a separate terminal, run
the dashboard and open `http://localhost:8501`.

```powershell
uv run streamlit run frontend/app.py --server.port 8501
```

Set `API_BASE_URL` in the root `.env` or in the Streamlit process environment. The process
variable takes precedence, and the default is `http://127.0.0.1:8000`. The Streamlit process
reads the setting at startup. Latest readings, station status, and alerts refresh every 5 s.
The station list refreshes about every 30 s. **Làm mới dữ liệu** refreshes both the list and the
live readings, status, and alerts. The dashboard displays sensor, heartbeat, and alert times in
`Asia/Ho_Chi_Minh` (UTC+7). Using each sensor's own timestamp, it marks water readings stale
after 15 s and rain readings stale after 180 s. Station connectivity and sensor health come from
the API.

In **Lịch sử quan trắc** (FR05 in the proposal), choose 15 minutes, 1 hour (the default), 6 hours,
24 hours, or enter a custom start and end in Vietnam time (UTC+7). The dashboard queries the current
station's history API in UTC for up to 24 hours at a time, independently of the 5 s live refresh.
Use **Làm mới lịch sử** to fetch the selected window again. The Plotly charts show water level (cm),
rainfall accumulated since the ESP32 booted (mm), and rain intensity (mm/h). Rainfall accumulation
can drop when the device reboots. Each series uses its own recorded timestamps. Lines break when
consecutive water readings are more than 15 s apart or rain readings are more than 180 s apart.

To print MQTT messages, optionally configure `backend/.env` from `backend/.env.example` and run
`uv run python backend/mqtt_listener.py`.

Seeding is explicit and intended for a development database. `demo-esp32-01` starts online and
times out after 90 s without heartbeats. `demo-esp32-02` is offline with saved readings, and
`demo-esp32-03` has no readings. The demo water and rain series sample every 5 s and 60 s,
respectively, with independent timestamps. Rerunning the seed skips existing demo IDs. To reset
the three managed IDs and their samples in one transaction, run:

```powershell
uv run --directory backend python -m app.db.seed_db --refresh
```

### Update an existing local database

1. Back up the development database with `pg_dump` before changing its schema. If an older
   `telemetry` table contains readings that still need to be copied, run `app.db.init_db` from an
   isolated checkout of commit `2784350` first, against that local database. That version copies
   the two series using `legacy_telemetry_id` to avoid duplicates. Verify the copy and retain the
   original table and any existing legacy IDs for provenance.
2. Run the current `init_db` to create missing tables. SQLAlchemy's `create_all()` leaves existing
   tables unchanged. Existing nullable `legacy_telemetry_id` columns and their unique constraints
   can stay in place. The current backend no longer uses them.
3. Apply the SQL below once to the tables created by `2784350`. For a mixed schema, execute only
   the missing constraints. If validation fails, roll back and review the invalid rows against
   the source data before retrying. The transaction makes no changes to the stored measurements.

```sql
BEGIN;
ALTER TABLE stations
  ADD CONSTRAINT ck_stations_uptime_ms CHECK (uptime_ms >= 0);
ALTER TABLE water_level_readings
  ADD CONSTRAINT ck_water_level_readings_water_level
    CHECK (water_level >= 0 AND COALESCE(water_level - water_level, -1) = 0),
  ADD CONSTRAINT ck_water_level_readings_uptime_ms CHECK (uptime_ms >= 0);
ALTER TABLE rain_readings
  ADD CONSTRAINT ck_rain_readings_rain_mm CHECK (rain_mm >= 0 AND COALESCE(rain_mm - rain_mm, -1) = 0),
  ADD CONSTRAINT ck_rain_readings_rain_rate CHECK (rain_rate >= 0 AND COALESCE(rain_rate - rain_rate, -1) = 0),
  ADD CONSTRAINT ck_rain_readings_uptime_ms CHECK (uptime_ms >= 0);
ALTER TABLE alerts
  ADD CONSTRAINT ck_alerts_water_level CHECK (water_level >= 0 AND COALESCE(water_level - water_level, -1) = 0);
COMMIT;
```

## Testing and next steps

```powershell
uv sync --locked
uv run pytest -q
git diff --check
```

The suite uses SQLite and isolated connection checks. For a PostgreSQL smoke test, use a dedicated
development or test database, run initialization and seed twice, then refresh and query the demo
station endpoints from `/docs`. With FastAPI still running, stop the test PostgreSQL instance and
check `/health` (**200**) and `/health/db` (**503**). Start PostgreSQL and check that `/health/db`
returns **200** again.

Next, split telemetry in firmware and add MQTT ingestion. Administrator login, automatic
alerts and notifications, demo controls, chatbot queries, and forecast
integration remain planned.
