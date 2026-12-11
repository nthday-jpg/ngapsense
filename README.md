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
| Backend and storage | FastAPI discovers stations from incoming MQTT messages and stores validated telemetry and status in PostgreSQL. The station read APIs serve the same measurement fields to Streamlit for latest and history. Demo data supports frontend development. |
| Dashboard and analytics | Streamlit displays the latest measurements, station connectivity, sensor health, recent alerts, and historical charts over REST. The dashboard also configures per-station water thresholds for SMTP alerts. The standalone scikit-learn prototype in `AI/` awaits integration. |

## MQTT contract

The firmware uses the public test broker `broker.emqx.io:1883` and device ID `esp32-01-7f3a9c`.
Topics below are relative to `ngapsense/{device_id}/`.

### Current firmware

| Topic suffix | Behavior |
| --- | --- |
| `telemetry` | Unified water and rain payload, QoS 0, non-retained. Sent every 5 s while connected when at least one sensor has valid data. |
| `status` | Retained online announcement and 30 s health heartbeat at QoS 0. The broker publishes a retained QoS 1 Last Will. |
| `alert` | Reserved for future use. |
| `cmd` | The ESP32 subscribes at QoS 0 and logs the payload. |
| `cmd/ack` | Non-retained QoS 0 ACK with `{"result":"received"}`. |

The combined telemetry has `device_id`, `water_level`, `rain_mm`, `rain_rate`, `rssi`, and
`uptime_ms`. It carries no wall-clock timestamp. The standalone listener subscribes to
`telemetry` and `status` for one configured device.
`uptime_ms`. It carries no wall-clock timestamp. Water-level warnings are evaluated by FastAPI
from incoming `telemetry`; they are not sent over MQTT or routed back to the ESP32.

Firmware version `0.2.0` identifies the unified telemetry and sensor-health contract.
The online announcement is `{"online":true,"fw":"0.2.0"}`. The Last Will is `{"online":false}`.
The heartbeat runs on each MQTT connect and every 30 s while connected, even if both sensors fail.

```json
{
  "device_id": "esp32-01-7f3a9c",
  "online": true,
  "fw": "0.2.0",
  "uptime_ms": 120000,
  "rssi": -55,
  "sensors": {"water_level": "HEALTHY", "rain": "HEALTHY"}
}
```

Sensor health labels describe diagnostic evidence. `HEALTHY` means no fault detected,
`DEGRADED` means unstable operation, and `ERROR` means a fault was detected. Water uses all
three states and rain uses `HEALTHY` and `ERROR`. A failed water read has no echo or a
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
  about 1,072.9 mm/h. Additional accepted tips still add to `rain_mm`. During a rain sensor
  fault the counter can miss real tips.
- The echo wait is limited to 30 ms, the TCP connect timeout is 1.5 s, and the MQTT socket
  timeout is 2 s. Network calls, including DNS, can delay water samples, telemetry and
  heartbeats. Sampling and publish timers use elapsed milliseconds and skip missed slots
  without replaying them.
- PubSubClient allocates a 320-byte MQTT packet buffer. Compile-time checks cover the topic,
  MQTT header and maximum formatted telemetry and heartbeat buffers. Use a short device ID
  and rebuild if you change the topic root or ID. FastAPI separately caps inbound payloads at 4 KiB.

### FastAPI MQTT ingestion

FastAPI creates one paho-mqtt client in its lifespan, with a client ID distinct from firmware
and the debug listener. `connect_async()` and `loop_start()` let REST start while the broker is
unavailable. After CONNACK, FastAPI records the broker connection and sends one subscription batch
for the exact device topics, requesting QoS 0 for telemetry and QoS 1 for status. It checks the
send result, then matches the SUBACK to that request and checks every topic result. A failed send
or rejected topic is logged. A partial SUBACK can still deliver messages for the accepted topics.
Disconnect clears the state. Paho reconnects automatically and sends a fresh subscription batch
after the next successful connection. A rejected subscription by itself leaves the connection
open. After correcting the broker ACL or configuration, reconnect or restart FastAPI to subscribe
again. `/health/mqtt` reports broker connectivity throughout this lifecycle.
For successful CONNACK, request and SUBACK messages, enable INFO for `app.mqtt` in the server's
Python logging configuration. Failures are logged at WARNING.
Shutdown disconnects MQTT and joins its network thread before disposing the database engine.
Run **one FastAPI worker and one ingestion instance**
per allowlist and database. Additional instances with overlapping subscriptions can store the same
unavailable. On every successful connection, Paho subscribes to `{root}/+/telemetry` and
`{root}/+/status`, where `+` matches one device ID. Shutdown disconnects MQTT and joins its network
thread before disposing the database engine. Run **one FastAPI worker and one ingestion instance**
per topic root and database. Additional instances with overlapping subscriptions can store the same
live publish multiple times.

- FastAPI checks the topic and device ID before validating a UTF-8 JSON object of up to 4 KiB.
  Each station needs a distinct ID of 1–128 ASCII letters, digits, `_`, `-`, or `.` (not `.` or `..`).
  A new ID is added automatically on its first accepted `status` or `telemetry`; no registration command is needed.
  Duplicate JSON keys cause rejection at any nesting depth, including in extra metadata.
  Unknown fields are ignored in telemetry, status and `sensors`. Known fields still follow
  the validation rules below.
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
- Each accepted message uses its own synchronous database session and transaction on the Paho
  network thread, including initial station creation. On database failure the transaction rolls
  back and the session is released. Logging includes the exception type and SQLSTATE when available.
  FastAPI drops the affected message. New messages can be stored once PostgreSQL recovers.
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
| `GET /health/mqtt` | **200** with `{"connected":true}` when connected; **503** with `{"connected":false}` otherwise. This reflects the broker connection only. |
| `GET /stations` | `{"items":[...]}` containing `device_id`, `online`, and nullable `last_heartbeat_at` per station. |
| `GET /stations/{device_id}/latest` | `device_id` and `reading`, the complete latest telemetry record by timestamp and ID descending. A known station returns **200** even when offline. `reading` is `null` until the station has a record. |
| `GET /stations/{device_id}/status` | The list entry fields plus `fw`, `rssi`, `uptime_ms`, `sensors` with nullable `water_level` and `rain` states, and `timestamp` for the last live status receipt. Unknown metadata is `null`. |
| `GET /stations/{device_id}/history` | `device_id` and `items`, one list of telemetry records in ascending timestamp and ID order. An empty range returns `items: []`. |
| `GET /stations/{device_id}/alerts` | `{"items":[...]}` containing up to the **100** most recent alerts in descending timestamp and ID order. Each item has `device_id`, `level`, `water_level` in cm, and `timestamp`. |
| `GET /stations/{device_id}/water-alert` | Returns `threshold_cm` (`null` if disabled) and `email_configured` (SMTP settings are present, not a delivery check). |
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
for database connection, pool, statement or lock failures classified as temporary. Other database
query and schema errors return **500** with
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

Use Python 3.13+, uv and a PostgreSQL database. Run the commands below from the repository root.
Copy `.env.example` to `.env` on first setup. The application reads the database connection from
`DATABASE_URL`. A process value takes precedence over the root `.env`. Use scheme
`postgresql+psycopg://` and percent-encode reserved characters in the URL password.

### Choose a database

- **Local PostgreSQL.** Start your installed PostgreSQL instance. Create an empty development
  database and a login role with access to create tables in its target schema and read and write
  application rows. Use their connection details in `DATABASE_URL`, following the example in
  `.env.example`.
- **Supabase.** In the project dashboard, open **Connect** and copy the PostgreSQL **Direct
  connection** string if your network can reach it. On IPv4-only networks, use the **Session
  pooler** string. Use the hostname, port and database username from the copied string, change
  its scheme to `postgresql+psycopg://`, and supply the database password. Use
  `sslmode=verify-full` with `sslrootcert` pointing to the CA certificate from the project.
  `sslmode=require` requires encryption and skips hostname and certificate identity verification
  by default. For Supavisor session mode, use the project's SSL enforcement setting when you
  also need encryption from the pooler to PostgreSQL. These connection modes preserve the
  session settings used for application timeouts.
  [Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)
  [Supabase SSL enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement)

For example, with PostgreSQL client tools on PATH and a local administrator named `postgres`,
create the role and database once. Choose a password when prompted.

```powershell
createuser -h 127.0.0.1 -U postgres --pwprompt ngapsense
createdb -h 127.0.0.1 -U postgres -O ngapsense ngapsense
```

### Database and HTTP timeouts

| Timeout | Scope |
| --- | --- |
| PostgreSQL connect, 3 s | Establishing a new connection, per host. |
| SQLAlchemy pool, 5 s | Waiting for a connection slot from the app's pool. |
| PostgreSQL statement, 5 s | One SQL statement on the server. |
| PostgreSQL lock, 2 s | Each wait for a PostgreSQL lock, within the statement limit. |
| Streamlit HTTP client, 7 s | Blocking HTTP socket operations, including waiting for a response. |

SQLAlchemy applies the two server settings to each new PostgreSQL connection and checks
pooled connections before reuse. These limits operate at different layers. A transaction can
execute multiple statements, and an established connection with stalled network I/O can
still block the MQTT network thread. During that wait, new messages, MQTT keepalive and
shutdown can be delayed. Failed transactions are dropped with no application retry or
durable queue. While the broker is down, REST can continue serving stored data if PostgreSQL
is available. While PostgreSQL is down, FastAPI liveness and broker health are independent
of database health.

### Configure FastAPI MQTT

FastAPI always starts MQTT ingestion. The built-in defaults match the Wokwi firmware; no
MQTT entries are needed in `.env` for the demo. Set a different `DEVICE_ID` in `firmware/config.h`
for each station; there is no backend device list to edit. If you change the broker or topic root,
match the firmware in the root `.env` or in the FastAPI process environment (which takes precedence).

| Setting | Local use |
| --- | --- |
| `MQTT_HOST` | Defaults to `broker.emqx.io`. Use the hostname or IP without a scheme or port. |
| `MQTT_PORT` | Defaults to `1883`. Set the broker's TLS port explicitly when using TLS. |
| `MQTT_USERNAME`, `MQTT_PASSWORD` | Optional broker credentials. A password requires a username. |
| `MQTT_TLS` | Defaults to `false`. Set `true` to use TLS with standard certificate and hostname verification. |
| `MQTT_TOPIC_ROOT` | Defaults to `ngapsense`. Match the firmware root. Use letters, digits, `_`, `-`, or `.` in each slash-delimited segment. |

On a public broker, another publisher can create a station or impersonate one by publishing under
the same topic root. Use a project-specific `MQTT_TOPIC_ROOT` matched by `TOPIC_ROOT` in the firmware
to avoid accidental collisions during simulation. The root is not authentication. For real deployments,
use a private broker with authentication, TLS, and per-device topic permissions.

### Initialize a new database once

Run these commands when setting up a new NgậpSense database.

```powershell
uv sync --locked
uv run --directory backend python -m app.db.init_db
```

`init_db` runs SQLAlchemy `create_all()` for missing tables. Schema upgrades and imports from
older separate telemetry tables require a separate migration. To preserve historical rows,
back up the source and import readings with their original station, timestamp and metadata.
Represent old independent readings as partial rows and verify them before switching databases.
For new development work, an empty database avoids conflicts with an existing schema.

### Start FastAPI and Streamlit

```powershell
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
15 s old. A null measurement is displayed as unavailable. The station list provides the overview
and online count. The detail panel labels connectivity confirmed by the status API with its
fetch time. If the detail request fails, the panel identifies the latest station-list summary
and marks detailed sensor health unavailable. During an outage the table and KPI label saved
connection states as last known. Telemetry and alert errors are handled independently of the
selected station's status request.

The dashboard checks MQTT health with the station-list poll and labels a cached result with the
time of the last successful check. A disconnected broker has its own label. A database error
comes from the station REST API responses. The detail panel labels `status_at` as the last
live status received by the backend. It can be newer than some of the sensor fields carried
forward from earlier messages. When both sensors fail, the most recent telemetry record still
has its original timestamp and values, while later heartbeats report sensor diagnostics.

### Enable SMTP water-level alerts

1. On an existing database, run `uv run --directory backend python -m app.db.init_db`
   before starting the updated backend. This adds `water_alert_rules` without deleting data.
2. For Gmail, enable 2-Step Verification and create an app password. Set these three values
   in the root `.env` or pass them in the FastAPI process environment:

   ```dotenv
   SMTP_USERNAME=sender@gmail.com
   SMTP_PASSWORD=your_app_password
   SMTP_TO=recipient@example.com
   ```

   The backend defaults to `smtp.gmail.com:587` (STARTTLS) and uses `SMTP_USERNAME` as the sender.
   For another provider, override `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` (use `ssl` for implicit TLS),
   and `SMTP_FROM` as needed. SMTP settings are held in backend memory, not written to PostgreSQL.
   Keep `.env` private if you use it. Restart FastAPI after changing settings. The threshold-setting API does not have
   authentication yet; keep the app local or behind access controls, and use a trusted MQTT broker.
3. In Streamlit, open **Thông báo**, select a station, enable **Bật ngưỡng cảnh báo**, enter the
   threshold in cm, and click **Lưu ngưỡng**. Only new live MQTT measurements are evaluated.

The first valid measurement strictly above the threshold records a warning and queues an email.
Later measurements above the same threshold do not repeat it until a valid reading is at or below
the threshold. A missing water reading does not reset this state. Changing the threshold starts a
new evaluation on the next measurement. The browser can be closed; FastAPI must stay running.
Thresholds and warnings remain in PostgreSQL if SMTP is unconfigured or fails. SMTP uses an in-memory queue and does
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

### Run a live demo alongside FastAPI

From the repository root, open a separate terminal and run this command while FastAPI is up.
The simulator reads the same `DATABASE_URL` as the backend and writes simulated readings
directly to PostgreSQL. Run it with a development database whose tables have already been created.

```powershell
uv run --directory backend python -m app.db.live_demo
```

The default is 12 stations and one sample per station every 5 s. The tool reuses its existing
`demo-esp32-*` stations tagged `demo-sim`, then creates random IDs if more are needed. It appends
to their history and keeps their cumulative rain and uptime on restart. Select a demo station in
Streamlit and use **Làm mới lịch sử** to reload the selected window. Press Ctrl+C to stop the
simulator and mark its stations offline. Saved telemetry remains available. Only one live demo
process can run per database.

Use `--stations 3 --seconds 30` after the module name for a shorter three-station run. If another
simulator is still updating the same demo stations, wait for it to finish before starting one.

### Clear the development database

Stop the live simulator and any MQTT ingestion writing to the target database. From the repository
root, preview the database target and row counts first, then run the second command to clear it.

```powershell
uv run --directory backend python -m app.db.reset_db
uv run --directory backend python -m app.db.reset_db --confirm
```

The confirmed command permanently clears the NgapSense `stations`, `telemetry`, `alerts` and
`users` tables in the default schema, including device history and user accounts. It resets their
generated IDs, keeps the table definitions and leaves other tables in place. To populate the
database again, start `app.db.live_demo` or resume MQTT ingestion.

## Testing and next steps

### Check firmware messages with Wokwi and the MQTT listener

From the repository root, run `uv run python firmware/bundle.py`. Use
`firmware/dist/wokwi_sketch.ino` as the sketch in an ESP32 Wokwi project, along with
`firmware/diagram.json` and `firmware/libraries.txt`. Choose a distinct `DEVICE_ID` for each
station before bundling. Keep the broker and topic root the same for all stations and FastAPI.
`firmware/diagram.json` and `firmware/libraries.txt`. Choose a unique `DEVICE_ID` for your run
on the public broker before bundling. Add that ID to the FastAPI
allowlist and enable MQTT in the root `.env` before starting the API.

After `uv sync --locked`, run `uv run python -u backend/mqtt_listener.py`. To override the
listener defaults, use `backend/.env.example` as a template for `backend/.env` and match
the broker, topic root and `MQTT_DEVICE_ID` to `firmware/config.h`. The listener can run on its own.
Start the simulation and watch `ngapsense/{device_id}/telemetry` and
`ngapsense/{device_id}/status`.

- Check the 5 s telemetry cadence and the 30 s heartbeat using `uptime_ms`. With no rain
  after boot, both rain fields are zero. Press the rain button once to see about 0.28 mm
  added and 16.76 mm/h for 60 s after the tip.
- Change the simulated distance between readings and verify the water level changes. Set the
  distance to 120 cm to read zero water. Run a test diagram with ECHO disconnected to get
  `water_level: null` while rain is available.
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
test with real services, initialize a dedicated test PostgreSQL database, configure a unique MQTT
topic root, and publish a live online status, full telemetry, telemetry with `water_level: null`,
and an offline status to that device's topics. Check the stored rows, REST latest and history, rain
values in Streamlit, and the offline status. With FastAPI still running, stop the test PostgreSQL
instance and check `/health` (**200**) and `/health/db` (**503**). Publish during the outage, then
start PostgreSQL and check that `/health/db` returns **200** and a new publish is stored. If you
control the test broker, restart it and check that `/health/mqtt` returns **200** again and both
subscriptions receive new messages.
The default suite includes SQLite, fake MQTT callbacks, loopback connection checks and Streamlit
AppTest. For PostgreSQL timeout, rollback and REST recovery checks, point to the directory with
the server executables. The tests initialize and stop a disposable cluster on loopback.

```powershell
$env:NGAPSENSE_TEST_POSTGRES_BIN = 'C:/path/to/postgresql/bin'
uv run pytest -q backend/tests/test_postgresql_integration.py
```

For a real-service smoke test, initialize a dedicated test PostgreSQL instance and run FastAPI
with a broker you control and a unique allowlisted device ID. Check for the SUBACK in the backend
log. Publish live status, full telemetry and each partial reading, then check PostgreSQL,
`latest`, `status`, `history`, and the Streamlit table and charts. Send an online heartbeat
with both sensors reporting `ERROR` and pause telemetry. Verify that station online, sensor
diagnostics and the last stored reading remain distinct.

Stop only the test database and publish telemetry and a heartbeat. Check `/health` (**200**) and
`/health/db` (**503**). Start PostgreSQL again, publish new messages and verify storage resumes.
Restart the test broker and check `/health/mqtt`, both subscription results and a new telemetry
record. A retained online replay preserves the previous heartbeat. A station times out after
90 s without live heartbeat even if telemetry continues. Verify Last Will by dropping a test
publisher connection without sending MQTT DISCONNECT.

### Verification for this stabilization pass

- PostgreSQL 17.12 on loopback verified statement and lock timeouts, rollback and REST recovery.
  A separate live run used Aedes 0.51.3 and Paho test publishers to verify ingestion, partial
  readings, both sensor errors, database and broker recovery, SUBACK after reconnect, retained
  replay, the 90 s heartbeat timeout and live and retained Last Will. Streamlit AppTest checked
  the dashboard against the live FastAPI endpoints.
- Firmware `0.2.0` compiled for ESP32. Wokwi and physical sensors still need an end-to-end run.
  Supabase connection settings follow its documentation and still need a live project check.

Administrator login, demo controls, chatbot queries, and
forecast integration remain planned.
