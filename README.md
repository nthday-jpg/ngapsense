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
  Broker --> API[FastAPI MQTT ingestion]
  API <--> DB[(PostgreSQL telemetry)]
  UI[Streamlit] --> API
```

| Component | Current status |
| --- | --- |
| ESP32 and MQTT | An HC-SR04 measures water level and a pushbutton simulates a tipping-bucket rain gauge. Firmware publishes measurements and device health. The paho-mqtt listener prints messages. |
| Backend and storage | FastAPI subscribes to allowed ESP32 devices, validates incoming messages, and stores unified telemetry and station status in PostgreSQL. The station read APIs serve the same measurement fields to Streamlit for latest and history. Demo data supports frontend development. |
| Dashboard and analytics | Streamlit displays the latest measurements, station connectivity, sensor health, recent alerts, and historical charts over REST. The dashboard also configures per-station water thresholds for SMTP alerts. The standalone scikit-learn prototype in `AI/` awaits integration. |

## MQTT contract

The firmware uses the public test broker `broker.emqx.io:1883` and device ID `esp32-01-7f3a9c`.
Topics below are relative to `ngapsense/{device_id}/`.

### Current firmware

| Topic suffix | Behavior |
| --- | --- |
| `telemetry` | Unified water and rain payload, QoS 0, non-retained. Sent every 5 s while connected when at least one sensor has valid data. |
| `status` | Retained online announcement and 30 s health heartbeat at QoS 0. The broker publishes a retained QoS 1 Last Will. |
| `cmd` | The ESP32 subscribes at QoS 0 and logs the payload. |
| `cmd/ack` | Non-retained QoS 0 ACK with `{"result":"received"}`. |

The combined telemetry has `device_id`, `water_level`, `rain_mm`, `rain_rate`, `rssi`, and
`uptime_ms`. It carries no wall-clock timestamp. Water-level warnings are evaluated by FastAPI
from incoming `telemetry`; they are not sent over MQTT or routed back to the ESP32.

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

### FastAPI MQTT ingestion

FastAPI creates one paho-mqtt client in its lifespan, with a client ID distinct from firmware
and the debug listener. `connect_async()` and `loop_start()` let REST start while the broker is
unavailable. Paho reconnects automatically and subscribes to the exact allowed `telemetry` and
`status` topics on every successful connection. Shutdown disconnects MQTT and joins its network
thread before disposing the database engine. Run **one FastAPI worker and one ingestion instance**
per allowlist and database. Additional instances with overlapping subscriptions can store the same
live publish multiple times.

- FastAPI checks the topic and allowlist before validating a UTF-8 JSON object of up to 4 KiB.
  The telemetry `device_id` must match the topic. All three measurements are required and may
  be null according to the unified telemetry contract. PostgreSQL `INTEGER` and `BIGINT` bound
  RSSI and uptime respectively. Each accepted live telemetry message creates one record with a
  UTC timestamp from the start of the MQTT callback. Nulls stay null and repeated identical
  readings are stored separately. Telemetry leaves heartbeat and station metadata untouched.
- Status requires boolean `online`. The payload device ID is optional and must match the topic
  when supplied. A live online announcement or heartbeat starts or renews the 90 s timeout.
  Supplied `fw`, `uptime_ms`, `rssi` and individual sensor states update station metadata.
  Omitted fields keep their values. Explicit nulls in status are rejected because this contract
  defines no operation for clearing metadata.
- A retained online replay can create a station or fill missing metadata. It leaves known
  metadata, the online flag and the heartbeat unchanged. Offline status, including a retained
  Last Will, sets the online flag to false immediately after commit and preserves the last
  heartbeat. `status_at` records the most recent live status receipt, including a live Last
  Will. A replay leaves it unchanged. It is an event timestamp, with no separate timestamp
  for individual metadata fields.
- Each accepted message uses its own database session and transaction, including initial
  station creation. On a database failure FastAPI rolls back, logs the error without payloads
  or credentials, and drops that message. New messages can be stored once PostgreSQL recovers.
- Ingestion is best effort. QoS 0 telemetry may be lost during an outage and provides no
  exactly-once guarantee. FastAPI skips telemetry delivered as a retained replay. In MQTT 3.1.1
  a broker can forward a retained publish to an existing subscription with the retain flag cleared,
  so the callback flag cannot detect every publisher violating the telemetry contract.

### Planned commands

- Planned commands are non-retained and use a unique `command_id` with action `LED_ON`, `LED_OFF`,
  or `BUZZER_ON`, for example `{"command_id":"cmd-123","action":"LED_ON"}`. The non-retained ACK
  echoes both fields and sets `result` to `success` or `error` after attempting the action, for
  example `{"command_id":"cmd-123","action":"LED_ON","result":"success"}`.
  The current receipt-only ACK cannot complete a planned command.

## REST API

### Implemented

Local development endpoints are available without authentication. Inspect their schemas at
`/docs`. All response timestamps are UTC with a `Z` suffix.

| Endpoint | Response |
| --- | --- |
| `GET /health` | **200** with `{"status":"ok"}`, independent of PostgreSQL and MQTT. |
| `GET /health/db` | **200** with `{"database":"connected"}`, or **503** with `{"database":"unavailable"}`. |
| `GET /health/mqtt` | **200** with `{"enabled":true,"connected":true}` when connected or `{"enabled":false,"connected":false}` when disabled. **503** with `{"enabled":true,"connected":false}` when enabled and disconnected. This reflects the broker connection only. |
| `GET /stations` | `{"items":[...]}` containing `device_id`, `online`, and nullable `last_heartbeat_at` per station. |
| `GET /stations/{device_id}/latest` | `device_id` and `reading`, the complete latest telemetry record by timestamp and ID descending. A known station returns **200** even when offline. `reading` is `null` until the station has a record. |
| `GET /stations/{device_id}/status` | The list entry fields plus `fw`, `rssi`, `uptime_ms`, `sensors` with nullable `water_level` and `rain` states, and `timestamp` for the last live status receipt. Unknown metadata is `null`. |
| `GET /stations/{device_id}/history` | `device_id` and `items`, one list of telemetry records in ascending timestamp and ID order. An empty range returns `items: []`. |
| `GET /stations/{device_id}/alerts` | `{"items":[...]}` containing up to the **100** most recent alerts in descending timestamp and ID order. Each item has `device_id`, `level`, `water_level` in cm, and `timestamp`. |
| `GET /stations/{device_id}/water-alert` | Returns `threshold_cm` (`null` if disabled) and `email_enabled` (SMTP and MQTT enabled in backend configuration, not a delivery check). |
| `PUT /stations/{device_id}/water-alert` | Saves `{"threshold_cm":30}` (cm) or `{"threshold_cm":null}` to disable the rule. Returns the same fields as GET. |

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

### Configure FastAPI MQTT

Set the following values in the root `.env` or in the FastAPI process environment. Process
values take precedence. FastAPI validates enabled MQTT configuration at startup. The debug
listener reads its own `backend/.env` and can run independently.

| Setting | Local use |
| --- | --- |
| `MQTT_ENABLED` | Defaults to `false`. Set `true` for live ingestion. |
| `MQTT_HOST` | Required when enabled. Use the hostname or IP without a scheme or port, such as `broker.emqx.io` for the Wokwi demo. |
| `MQTT_PORT` | Defaults to `1883`. Set the broker's TLS port explicitly when using TLS. |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Optional broker credentials. A password requires a username. |
| `MQTT_TLS` | Defaults to `false`. Set `true` to use TLS with standard certificate and hostname verification. |
| `MQTT_TOPIC_ROOT` | Defaults to `ngapsense`. Match the firmware root. Use letters, digits, `_`, `-`, or `.` in each slash-delimited segment. |
| `MQTT_ALLOWED_DEVICE_IDS` | Required when enabled. List one or more device IDs separated by commas, for example `esp32-01-7f3a9c,esp32-02-test`. Each ID is a single topic segment. |

The allowlist restricts which topics FastAPI processes. On a public broker, another publisher
can impersonate an allowed device by publishing to its topic. Use the unauthenticated EMQX
public broker only for simulation. For a shared or sensitive deployment, use a private broker
with authentication, TLS, and access control for device topics.

### Start PostgreSQL, FastAPI and Streamlit

```powershell
uv sync --locked
docker compose up -d --wait postgres
uv run --directory backend python -m app.db.init_db
uv run uvicorn app.main:app --app-dir backend --workers 1 --port 8000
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
and sensor health come from station status. During a backend outage the station table and online
count show the last loaded connection states and the time of the last successful list request.
The dashboard reports the MQTT connection once per list refresh. The broker connection, station
online state, sensor diagnostics and telemetry freshness are separate indicators.

### Enable SMTP water-level alerts

1. On an existing database, run `uv run --directory backend python -m app.db.init_db`
   before starting the updated backend. This adds `water_alert_rules` without deleting data.
2. In the root `.env`, set `MQTT_ENABLED=true` with the correct broker and device allowlist.
   Configure SMTP there as well, for example for Gmail with 2-Step Verification and an app password:

   ```dotenv
   SMTP_ENABLED=true
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_SECURITY=starttls
   SMTP_USERNAME=sender@gmail.com
   SMTP_PASSWORD=your_app_password
   SMTP_FROM=sender@gmail.com
   SMTP_TO=recipient@example.com
   ```

   For implicit TLS, use `SMTP_SECURITY=ssl` (typically port 465). Keep `.env` private.
   Restart FastAPI after changing these settings. The threshold-setting API does not have
   authentication yet; keep the app local or behind access controls, and use a trusted MQTT broker.
3. In Streamlit, open **Thông báo**, select a station, enable **Bật ngưỡng cảnh báo**, enter the
   threshold in cm, and click **Lưu ngưỡng**. Only new live MQTT measurements are evaluated.

The first valid measurement strictly above the threshold records a warning and queues an email.
Later measurements above the same threshold do not repeat it until a valid reading is at or below
the threshold. A missing water reading does not reset this state. Changing the threshold starts a
new evaluation on the next measurement. The browser can be closed; FastAPI must stay running.
Warnings remain in the database if SMTP is disabled or fails. SMTP uses an in-memory queue and does
not retry failed messages; check the backend log when email is missing.

For a smoke test, save a 30 cm threshold for the Wokwi station and change its HC-SR04 distance
from 80 cm (20 cm water) to 60 cm (40 cm water) with the default 100 cm tank height.
Verify one warning on the dashboard and one email.

In **Dữ liệu lịch sử** (FR05 in the proposal), choose 15 minutes, 1 hour (the default), 6 hours,
24 hours, or enter a custom start and end in Vietnam time. The dashboard requests one time
series for the selected station and window. **Làm mới lịch sử** reloads that window independently
of the 5 s live polling. A null breaks only the affected measurement line. A gap of more than
15 s between records breaks all lines. The rainfall total can drop when the ESP32 reboots.

Seeding is explicit and intended for a development database. `demo-esp32-01` starts online and
times out after 90 s without heartbeats. `demo-esp32-02` is offline with saved readings, and
`demo-esp32-03` has no readings. The seed includes 5 s samples, zero readings, partial sensor
failures, a telemetry gap, and alerts. Use `uv run --directory backend python -m app.db.seed_db`
to create those samples. Rerunning it skips existing demo IDs. To refresh the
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
public broker before bundling if the default ID is already in use. Add that ID to the FastAPI
allowlist and enable MQTT in the root `.env` before starting the API.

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
- The listener prints messages from the broker without writing to PostgreSQL. To verify persisted
  data, check `/health/mqtt`, then query the station's `status`, `latest`, and `history` in `/docs`
  and select the same station in Streamlit. Stopping the simulator lets the broker send Last Will
  on an unexpected disconnect. A station also appears offline after 90 s without a live heartbeat.

### Local servo control

In Wokwi, click the green **Servo** button or press `S`. The servo starts at 0°;
the first press moves it to 90°, and the next returns it to 0°. Holding the button
does not repeat the action. The servo responds even when Wi-Fi or MQTT is unavailable:
neither the button nor the servo sends state to the server or accepts remote commands.
Water and rainfall telemetry are unchanged.

The button connects GPIO 26 to GND (internal pull-up). The servo signal connects to
GPIO 25. Wokwi powers the servo from the 5 V rail; for real hardware use a regulated
5 V supply rated for the servo's current and connect its ground to ESP32 ground.
Pins and angles are configured in `firmware/config.h`.

### Application checks

```powershell
uv sync --locked
uv run pytest -q
git diff --check
```

The suite uses SQLite, fake MQTT callbacks, and isolated loopback connection checks. For a smoke
test with real services, initialize a dedicated test PostgreSQL database, enable MQTT for a unique
test device ID, and publish a live online status, full telemetry, telemetry with `water_level: null`,
and an offline status to that device's topics. Check the stored rows, REST latest and history, rain
values in Streamlit, and the offline status. With FastAPI still running, stop the test PostgreSQL
instance and check `/health` (**200**) and `/health/db` (**503**). Publish during the outage, then
start PostgreSQL and check that `/health/db` returns **200** and a new publish is stored. If you
control the test broker, restart it and check that `/health/mqtt` returns **200** again and both
subscriptions receive new messages.

Administrator login, demo controls, chatbot queries, and
forecast integration remain planned.
