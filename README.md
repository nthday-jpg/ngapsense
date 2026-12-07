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
  API <--> DB[(PostgreSQL telemetry)]
  UI[Streamlit] --> API
```

| Component | Current status |
| --- | --- |
| ESP32 and MQTT | An HC-SR04 measures water level and a pushbutton simulates a tipping-bucket rain gauge. Firmware publishes measurements and device health. The paho-mqtt listener prints messages. |
| Backend and storage | FastAPI, Pydantic, SQLAlchemy ORM, and psycopg provide health checks and station read APIs. PostgreSQL stores one telemetry record per sampling instant. FastAPI and Streamlit use the same measurement fields for latest and history. Demo data supports frontend development. |
| Dashboard and analytics | Streamlit displays the latest measurements, station connectivity, sensor health, recent alerts, and historical charts over REST. The standalone scikit-learn prototype in `AI/` awaits integration. |

## MQTT contract

The firmware uses the public test broker `broker.emqx.io:1883` and device ID `esp32-01-7f3a9c`.
Topics below are relative to `ngapsense/{device_id}/`.

### Current firmware

| Topic suffix | Behavior |
| --- | --- |
| `telemetry` | Unified water and rain payload, QoS 0, non-retained. Sent every 5 s while connected when at least one sensor has valid data. |
| `status` | Retained online announcement and 30 s health heartbeat at QoS 0. The broker publishes a retained QoS 1 Last Will. |
| `alert` | Reserved. The listener subscribes, and the firmware sends no alerts. |
| `cmd` | The ESP32 subscribes at QoS 0 and logs the payload. |
| `cmd/ack` | Non-retained QoS 0 ACK with `{"result":"received"}`. |

The combined telemetry has `device_id`, `water_level`, `rain_mm`, `rain_rate`, `rssi`, and
`uptime_ms`. It carries no wall-clock timestamp. The listener subscribes to `telemetry`, `status`,
`alert`, and `cmd/ack`. It runs independently of FastAPI.

The online announcement is `{"online":true,"fw":"0.1.0"}`. The Last Will is `{"online":false}`.
The heartbeat runs on each MQTT connect and every 30 s while connected, even if both sensors fail.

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
the error condition applies. A rain contact held LOW for five minutes gives `ERROR` until it
opens. Rain `HEALTHY` means the stuck-contact diagnostic has detected no fault. An open
or disconnected switch can look the same as dry weather. The diagnostic cannot verify
calibration or that each bucket tip produces a pulse.

### Unified telemetry contract

The firmware sends one unified message on `ngapsense/{device_id}/telemetry`.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "water_level": null,
  "rain_mm": 12.57,
  "rain_rate": 16.76,
  "rssi": -55,
  "uptime_ms": 120000
}
```

- The firmware reads water level every 1 s and uses the latest read attempt, including any
  failure, for telemetry. The rain sensor records individual bucket tips. `water_level`
  is in cm. `rain_mm` accumulates since boot at 0.2794 mm per tip. `rain_rate` expresses
  the tips in the trailing 60 s in mm/h and is recalculated for each publish. `rssi` is
  in dBm and `uptime_ms` is the ESP32 millisecond counter.
- A failed water read gives JSON `null` for `water_level`. A diagnosed rain contact
  fault gives JSON `null` for both `rain_mm` and `rain_rate`. Valid readings are finite
  and nonnegative, including zero. If both sensors fail, firmware skips telemetry until
  at least one recovers. After a failed publish or a disconnect, firmware waits for the
  next scheduled slot and sends current data. QoS 0 provides no delivery or database
  acknowledgement.
- A GPIO interrupt captures rain tips during HC-SR04 and network waits. Further falling
  edges within 50 ms of a tip are ignored. Spurious edges outside that interval can be
  counted. The rate buffer retains the most recent 64 tips, so the reported rate caps at
  about 1,072.9 mm/h. Additional accepted tips still add to `rain_mm`.
- The echo wait is limited to 30 ms, the TCP connect timeout is 1.5 s, and the MQTT socket
  timeout is 2 s. Network calls, including DNS, can delay water samples, telemetry and
  heartbeats. Sampling and publish timers use elapsed milliseconds and skip missed slots
  without replaying them.

### Planned MQTT ingestion and commands

- Store each accepted telemetry message as one database record with a UTC timestamp
  assigned at receipt.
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

The backend, REST API, and dashboard support unified telemetry with nullable fields using demo
data. MQTT ingestion remains pending. When adding ingestion, the backend needs an allowlist
of accepted `device_id` values. The unauthenticated public EMQX broker is suitable only for
simulation.

## REST API

### Implemented

Local development endpoints are available without authentication. Inspect their schemas at
`/docs`. All response timestamps are UTC with a `Z` suffix.

| Endpoint | Response |
| --- | --- |
| `GET /health` | **200** with `{"status":"ok"}`, independent of PostgreSQL. |
| `GET /health/db` | **200** with `{"database":"connected"}`, or **503** with `{"database":"unavailable"}`. |
| `GET /stations` | `{"items":[...]}` containing `device_id`, `online`, and nullable `last_heartbeat_at` per station. |
| `GET /stations/{device_id}/latest` | `device_id` and `reading`, the complete latest telemetry record by timestamp and ID descending. A known station returns **200** even when offline. `reading` is `null` until the station has a record. |
| `GET /stations/{device_id}/status` | The list entry fields plus `fw`, `rssi`, `uptime_ms`, `sensors` with nullable `water_level` and `rain` states, and `timestamp` for the last status. Unknown metadata is `null`. |
| `GET /stations/{device_id}/history` | `device_id` and `items`, one list of telemetry records in ascending timestamp and ID order. An empty range returns `items: []`. |
| `GET /stations/{device_id}/alerts` | `{"items":[...]}` containing up to the **100** most recent alerts in descending timestamp and ID order. Each item has `device_id`, `level`, `water_level` in cm, and `timestamp`. |

Both endpoints use the same reading object. It contains the stored UTC timestamp, all three
nullable measurements, and nullable `rssi` and `uptime_ms`. They return the recorded nulls
and zeros. A missing measurement in the latest record stays null even if an older record
contains a value for that sensor.

```json
{
  "device_id": "esp32-01",
  "reading": {
    "timestamp": "2026-12-08T00:00:05Z",
    "water_level": null,
    "rain_mm": 12.57,
    "rain_rate": 16.76,
    "rssi": -55,
    "uptime_ms": 120000
  }
}
```

The history response wraps the same objects as `{"device_id":"esp32-01","items":[...]}`.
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
| `telemetry` | Generated `BIGINT` ID (PK), `device_id` (FK to `stations`), required `timestamp` (`TIMESTAMPTZ`), nullable `water_level`, `rain_mm` and `rain_rate` (`DOUBLE PRECISION`), `rssi` (`INTEGER`) and `uptime_ms` (`BIGINT`). |
| `alerts` | Generated `id` (PK), `device_id` (FK to `stations`), `level` (`watch`, `warning`, `danger`), `water_level`, and `timestamp`. |
| `users` | Generated `id` (PK), unique `username`, and `password_hash` for provisioned accounts. |

Times use `TIMESTAMPTZ`. Telemetry and alerts each index `(device_id, timestamp, id)`.
Telemetry requires at least one sensor reading. Rain fields are both present or both null.
Present measurements must be finite and nonnegative. An uptime is either `NULL` or a
nonnegative bigint. Sensor states and alert levels have enum checks.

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
live readings, status, and alerts. The station table shows one latest telemetry timestamp in
Vietnam time (UTC+7), including for offline stations. A record is stale when it is more than
15 s old. A null measurement is displayed as unavailable. Connectivity, heartbeat, Wi-Fi signal,
and sensor health come from station status.

In **Dữ liệu lịch sử** (FR05 in the proposal), choose 15 minutes, 1 hour (the default), 6 hours,
24 hours, or enter a custom start and end in Vietnam time. The dashboard requests one time
series for the selected station and window. **Làm mới lịch sử** reloads that window independently
of the 5 s live polling. A null breaks only the affected measurement line. A gap of more than
15 s between records breaks all lines. The rainfall total can drop when the ESP32 reboots.

Seeding is explicit and intended for a development database. `demo-esp32-01` starts online and
times out after 90 s without heartbeats. `demo-esp32-02` is offline with saved readings, and
`demo-esp32-03` has no readings. The seed includes 5 s samples, zero readings, partial sensor
failures, a telemetry gap, and alerts. Rerunning it skips existing demo IDs. To refresh the
three managed demo IDs and their samples in one transaction, run the following command.

```powershell
uv run --directory backend python -m app.db.seed_db --refresh
```

### Start a fresh development database after the schema change

For an existing development database that only contains demo data, create a fresh database in
the local PostgreSQL instance. With Docker Compose, use the configured `POSTGRES_USER` in place
of `ngapsense` if it differs.

```powershell
docker compose up -d --wait postgres
docker compose exec postgres createdb -U ngapsense ngapsense_unified_dev
```

Change the database name at the end of the root `.env` value for `DATABASE_URL` to
`ngapsense_unified_dev`. Update the process variable too if it is set. Then initialize the schema,
seed the data, and restart FastAPI against that database.

```powershell
uv run --directory backend python -m app.db.init_db
uv run --directory backend python -m app.db.seed_db
```

`create_all()` creates missing tables. Existing tables and rows stay in place. If the old
database contains historical data to preserve, back it up and plan a separate import into the
new database. Keep each source reading's station, timestamp, metadata and sensor values. Import
independent readings as partial telemetry records and verify the imported rows against the
source before switching databases. A pre-existing table named `telemetry` also needs a schema
check before any import.

## Testing and next steps

### Check firmware messages with Wokwi and the MQTT listener

From the repository root, run `uv run python firmware/bundle.py`. Use
`firmware/dist/wokwi_sketch.ino` as the sketch in an ESP32 Wokwi project, along with
`firmware/diagram.json` and `firmware/libraries.txt`. Choose a unique `DEVICE_ID` on the
public broker before bundling if the default ID is already in use.

After `uv sync --locked`, run `uv run python -u backend/mqtt_listener.py`. To override the
listener defaults, use `backend/.env.example` as a template for `backend/.env` and match
the broker and topic root in `firmware/config.h`. The listener can run on its own.
Start the simulation and watch `ngapsense/{device_id}/telemetry` and
`ngapsense/{device_id}/status`.

- Check the 5 s telemetry cadence and the 30 s heartbeat using `uptime_ms`. With no rain
  after boot, both rain fields are zero. Press the rain button once to see about 0.28 mm
  added and 16.76 mm/h for 60 s after the tip.
- Set the simulated distance to 120 cm to read zero water. Run a test diagram with ECHO
  disconnected to get `water_level: null` while rain is available.
- Ctrl-click the Wokwi rain button (Cmd-click on macOS) to hold it LOW. After five minutes
  of simulated time, both rain fields become `null` if water is available. With ECHO also
  disconnected, only the status heartbeat continues. Click again to release the button
  and verify that rain measurements resume. [Wokwi pushbutton reference](https://docs.wokwi.com/parts/wokwi-pushbutton#stickiness)
- The listener prints messages from the broker. It runs independently of database ingestion.

### Application checks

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

Next, add MQTT ingestion. Administrator login, automatic
alerts and notifications, demo controls, chatbot queries, and forecast
integration remain planned.
