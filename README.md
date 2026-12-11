# NgậpSense — IoT Water Level Monitoring & Flood Warning System

NgậpSense monitors water level and rainfall from an ESP32. The firmware supports Wokwi with
an HC-SR04, a pushbutton representing a tipping-bucket rain gauge, and a locally controlled servo.
FastAPI stores MQTT data in PostgreSQL. Streamlit displays live readings, station and sensor
status, historical charts, and per-station water warnings.

## Architecture

```mermaid
flowchart LR
  ESP[ESP32 or Wokwi] --> Broker[MQTT broker]
  Broker --> API[FastAPI]
  Broker --> Debug[Optional debug listener]
  UI[Streamlit] --> API
  API --> DB[(PostgreSQL)]
  Demo[Live demo] --> DB
  API --> SMTP[Optional SMTP worker]
```

## MQTT contract

Topics are relative to `{root}/{device_id}/`. The defaults in `firmware/config.h` use
`broker.emqx.io:1883`, root `ngapsense`, and device ID `esp32-01-7f3a9c`.

| Suffix | Firmware behavior |
| --- | --- |
| `telemetry` | One unified water and rainfall sample every 5 s while connected and at least one measurement is valid. QoS 0, non-retained. |
| `status` | Retained QoS 0 online announcement and sensor-health heartbeat at connect and every 30 s. The broker publishes the retained QoS 1 Last Will `{"online":false}`. |
| `cmd` and `cmd/ack` | Firmware receives commands at QoS 0, logs them and returns `{"result":"received"}` at QoS 0. The ACK confirms message receipt only. The local servo operates through its button. |
| `alert` | Reserved. Water threshold warnings go to PostgreSQL and optional SMTP. |

Example telemetry:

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

- Water is measured in cm. The latest water read supplies `water_level`. An invalid reading gives
  `null`. The rainfall counter `rain_mm` accumulates 0.2794 mm per tip since boot. `rain_rate`
  expresses the tips in the trailing minute in mm/h. A diagnosed rain sensor fault gives `null`
  for both rain fields. A valid zero stays zero.
- FastAPI checks the exact topic structure and device ID before validating a UTF-8 JSON object up
  to 4 KiB. IDs use 1–128 ASCII letters, digits, `_`, `-`, or `.`. The standalone IDs `.`
  and `..` are invalid. A supplied payload ID must match the topic. The three measurement fields
  must be present, with at least one finite, nonnegative sensor reading and both rain fields
  either null or numeric. Pydantic parses the JSON directly. For duplicate keys, the last
  value is used. Extra fields are ignored. Optional telemetry `rssi` and `uptime_ms` follow
  PostgreSQL integer and bigint bounds.
- FastAPI automatically creates a station on its first valid live telemetry or accepted status
  and records the callback receipt time in UTC. Status requires a boolean `online` and can carry
  `fw`, `rssi`, `uptime_ms`, and `sensors.water_level` or `sensors.rain`. Absent or null
  metadata leaves stored values intact. A live online status renews the 90 s heartbeat
  timeout. A retained online replay can fill missing metadata
  while leaving connectivity and heartbeat untouched. Offline status clears online state and
  preserves the last heartbeat. Retained telemetry replays are discarded.
- Sensor health describes the diagnostics available to firmware. Water reports `DEGRADED`
  before the first valid read or after one or two failed reads, and `ERROR` after three failures
  or over 15 s without a valid reading. Rain reports `ERROR` for a contact held LOW for five
  minutes. An open or disconnected rain switch can look like dry weather. `HEALTHY` means
  that the current diagnostic found no fault.

FastAPI always starts one asynchronous Paho MQTT network client. After each successful CONNACK,
it sends one subscription request with `{root}/+/telemetry` at QoS 0 and `{root}/+/status`
at QoS 1. It validates the matching SUBACK message ID and both topic results. A failed send
or rejected topic is logged. Broker connectivity stays true if subscription setup fails, and
the next successful connection triggers a fresh subscription. Enable INFO logging for
`app.mqtt` to see successful connection and SUBACK events. Use one FastAPI worker per topic
root and database to avoid duplicate ingestion.

Ingestion runs synchronously on the Paho network thread, with one atomic transaction per accepted
message. Database errors roll back that transaction. QoS 0 and the absence of a durable ingest
queue allow dropped messages during outages. MQTT 3.1.1 can clear the retain flag on live
forwarding, so publishers must send telemetry as non-retained.

## Database schema

| Table | Purpose |
| --- | --- |
| `stations` | Device identity, live heartbeat and status timestamps, connectivity flag, firmware and sensor metadata. |
| `telemetry` | One time series per station, with a generated bigint ID, UTC receipt time, nullable water and rain fields, RSSI, and uptime. |
| `alerts` | Persisted station warnings with level, water level, and event time. |
| `water_alert_rules` | Per-station threshold in cm and the current above-threshold state. Required even when SMTP is unconfigured. |
| `users` | Username and password hash for planned provisioned accounts. |

## REST API

FastAPI exposes OpenAPI at `/docs`. The development API is unauthenticated.

| Endpoint | Response |
| --- | --- |
| `GET /health` | HTTP 200 with `{"status":"ok"}` once FastAPI is running. |
| `GET /health/mqtt` | HTTP 200 while the broker connection is up. `{"connected":true,"subscribed":false}` indicates pending or unsuccessful subscription. `subscribed` becomes true after the broker accepts both topics and resets on each connection. HTTP 503 returns `{"connected":false,"subscribed":false}`. Successful subscription confirms broker acceptance only. |
| `GET /health/db` | `SELECT 1` returns HTTP 200 with `{"database":"connected"}`. A temporary failure returns HTTP 503 with `{"database":"unavailable"}`. This checks query availability only. |
| `GET /dashboard` | All stations ordered by device ID, each with status and its latest unified `reading` or `null`. |
| `GET /alerts` | Up to 100 recent events across all stations, ordered by timestamp and ID descending. |
| `GET /stations` | Station IDs, online state, and nullable last heartbeat. |
| `GET /stations/{device_id}/status` | Station connectivity, firmware, RSSI, uptime, sensor status and last live status receipt time. |
| `GET /stations/{device_id}/latest` | Latest unified reading by timestamp and ID. `reading` is `null` until the first reading. |
| `GET /stations/{device_id}/history` | Unified readings in ascending timestamp and ID order for the inclusive UTC time window. |
| `GET /stations/{device_id}/alerts` | Up to 100 recent alert events, newest first. |
| `GET /stations/{device_id}/water-alert` | `threshold_cm` and `email_configured`. |
| `PUT /stations/{device_id}/water-alert` | Unauthenticated. Saves `{"threshold_cm":30}` or disables the rule with `{"threshold_cm":null}`. |

A dashboard station has the same fields as `GET /stations/{device_id}/status` plus
`reading`, whose shape is the same as in the station's latest response.

```json
{
  "items": [{
    "device_id": "esp32-01-7f3a9c",
    "online": true,
    "last_heartbeat_at": "2026-12-11T10:00:00Z",
    "fw": "0.2.0",
    "uptime_ms": 120000,
    "rssi": -55,
    "sensors": {"water_level": "HEALTHY", "rain": "HEALTHY"},
    "timestamp": "2026-12-11T10:00:00Z",
    "reading": {
      "timestamp": "2026-12-11T10:00:05Z",
      "water_level": null,
      "rain_mm": 0,
      "rain_rate": 0,
      "rssi": -55,
      "uptime_ms": 125000
    }
  }]
}
```

The outer `timestamp` records the last live status message. The reading timestamp records
the telemetry receipt time. A `LEFT JOIN LATERAL` reads at most one telemetry row per station
using the station/timestamp/ID index. Stations without telemetry stay in the snapshot.

History takes timezone-aware `start` and `end` query parameters up to 24 hours apart.
For example, use `start=2026-12-06T01:00:00Z&end=2026-12-06T02:00:00Z`. Latest and history
preserve recorded nulls and zeros. A known offline station can still return telemetry.
Missing stations return HTTP 404 and invalid history or alert settings return HTTP 422.

## Configuration

Install uv and use Python 3.13+. Copy the root `.env.example` to `.env` on first setup and
fill in the connection URL. FastAPI, Streamlit and the debug listener share this file.
Process environment values take precedence.

| Setting | Value or default |
| --- | --- |
| `DATABASE_URL` | Required `postgresql+psycopg://user:password@host:5432/dbname`. Percent-encode reserved characters in the password. |
| `MQTT_HOST`, `MQTT_PORT` | Default `broker.emqx.io` and `1883`. Supply the broker's TLS port when needed. |
| `MQTT_TOPIC_ROOT` | Default `ngapsense`. Give each team its own root and match firmware `TOPIC_ROOT`. Use letters, digits, `_`, `-`, or `.` in each nonempty slash-delimited segment. Give each ESP32 a distinct firmware `DEVICE_ID`. |
| `MQTT_TLS`, `MQTT_USERNAME`, `MQTT_PASSWORD` | TLS defaults to false. Set `true` for certificate and hostname verification. A password requires a username. |
| `MQTT_DEVICE_ID` | Optional debug listener filter. Match the firmware device ID you want to inspect. Defaults to `esp32-01-7f3a9c`. |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_TO` | Optional SMTP credentials and recipient. See water alerts below. |
| `API_BASE_URL` | Streamlit defaults to `http://127.0.0.1:8000`. |

Start an installed PostgreSQL service and create a development database, or use an existing
PostgreSQL instance. Use a role with access to the intended schema. For Supabase, use the direct
connection or the session pooler and configure TLS certificate verification. The backend sets
session timeouts after connecting because Supavisor can ignore startup timeout options.
[Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)
[Supabase session timeouts](https://supabase.com/docs/guides/database/postgres/timeouts)

PostgreSQL uses a 3 s connection timeout, a 5 s SQLAlchemy pool wait, a 5 s server-side
statement timeout and a 2 s server-side lock timeout. SQLSTATE `57014` and `55P03` on REST
map to HTTP 503. Limits apply at their respective layers. Multiple statements in a transaction
or a network stall can take longer. Streamlit uses a 7 s HTTP socket timeout.

A team-specific topic root reduces accidental collisions. It provides no authentication.
With the default public broker and wildcard discovery, the application cannot verify station
identity. Unauthorized publishers can create stations, impersonate existing IDs, and forge
telemetry that triggers false alerts. A real deployment requires broker authentication, TLS and
topic ACLs scoped to each device. Restrict API access until authentication and authorization
cover REST operations, including changes to water alert rules.

Keep real credentials in an ignored local `.env` or process secrets. The backend keeps SMTP
credentials server-side and exposes only `email_configured` with the alert threshold.
Database failure logs use safe error types and SQLSTATE instead of connection strings.

## Initialize or upgrade the database

Run both commands from the repository root before starting a new or upgraded backend.

```powershell
uv sync --locked
uv run --directory backend python -m app.db.init_db
```

On an existing unified telemetry database, the second command adds missing tables such as
`water_alert_rules` and preserves telemetry, users and other rows. It is safe to rerun.
SQLAlchemy `create_all()` creates missing tables. Changes to an existing table's structure
require a migration. Upgrading from older separate sensor tables requires a data migration
into unified telemetry. FastAPI startup leaves schema changes to the initialization command.
During ingestion, a missing table rolls back the message and logs the initialization command.

## Start FastAPI and Streamlit

Run these in separate terminals from the repository root.

```powershell
uv run uvicorn app.main:app --app-dir backend --workers 1 --port 8000
```

```powershell
uv run streamlit run frontend/app.py --server.port 8501
```

Open `http://localhost:8501`. With valid configuration, FastAPI can start during database or
broker outages. Streamlit uses one `/dashboard` request every 5 s. Every 30 s it also calls
`/alerts`, `/health/db` and `/health/mqtt`. **Làm mới dữ liệu** refreshes those four requests.
Station selection uses the dashboard snapshot. History loads for the initial view, when its
station or time range changes, and on **Làm mới lịch sử**. Alert settings load when their
station changes or on **Tải lại cấu hình**.

When a dashboard request fails, Streamlit shows the last successful snapshot with its load
time and labels the displayed connectivity as the last known state. Alert history preserves
its own last successful result. The header shows the latest checks of PostgreSQL query
availability and MQTT broker and subscription status.

History uses Vietnam time (UTC+7). The water chart breaks at null readings and gaps over
15 s. Rainfall uses differences between consecutive counters within the selected window.
It discards pairs with null rain, a decreased counter or uptime, a non-increasing timestamp,
or a gap over 15 s. The chart uses 1, 5 or 15 minute buckets from the start of the selected
range. An increase belongs to the bucket containing the ending reading, with exact boundaries
assigned to the preceding bucket. Empty buckets have no valid pair. A dot at zero means the
observed pairs recorded zero increase. The displayed total sums the valid pairs and may
understate actual rainfall. The charts use the recorded readings without interpolation.

## Wokwi and the debug listener

1. Set a distinct `DEVICE_ID` for each station and match the broker and topic root in
   `firmware/config.h` and backend configuration.
2. Run `uv run python firmware/bundle.py`. Load `firmware/dist/wokwi_sketch.ino`,
   `firmware/diagram.json`, and `firmware/libraries.txt` in an ESP32 Wokwi project.
3. Optionally set `MQTT_DEVICE_ID` in the root `.env` and run
   `uv run python -u backend/mqtt_listener.py`. The listener prints status and telemetry
   for that device. It runs independently
   and verifies delivery to the listener. Check FastAPI or PostgreSQL to verify ingestion.
4. Start Wokwi. Change the HC-SR04 distance and check the recorded water level. Press **R** to
   simulate rain tips, each adding about 0.28 mm. Check MQTT telemetry and status, then confirm
   the readings in REST latest/history and Streamlit. Press **S** or click the green **Servo**
   button to toggle between 0° and 180°. Repeat with Wi-Fi or MQTT unavailable to exercise
   the local servo task.

Firmware `0.2.0` uses GPIO 5 for HC-SR04 TRIG, GPIO 18 for ECHO, GPIO 23 for the rain
interrupt, GPIO 25 for servo PWM, and GPIO 26 for the servo button. The sensor loop reads every
1 s, publishes telemetry every 5 s and reports health every 30 s while connected. PubSubClient
uses a 320-byte packet buffer, which includes the topic and MQTT headers. If the build rejects
a longer topic root or ID, shorten them or size the buffer for the new topic length.

## Water alerts and SMTP

In **Thông báo**, select a station, enable **Bật ngưỡng cảnh báo**, set the threshold in cm
and save. A valid reading strictly above the threshold creates one warning. Readings at or below
the threshold rearm the warning. Null water readings leave the rule state alone. Changing the
threshold rearms the rule. Disabling the threshold removes the rule while keeping alert history.
Sensor noise around the threshold can create repeated events as readings alternate above and
at or below the threshold. The rule has no hysteresis or cooldown.

Telemetry, the threshold state, and the warning commit together. For live MQTT, an SMTP worker
can receive the warning after commit. PostgreSQL is the authoritative alert history. SMTP
configuration indicates eligibility to send. Verify delivery separately.

For Gmail, use an app password. With `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_TO` set,
the default is Gmail STARTTLS at `smtp.gmail.com:587` and the username is used as the sender.
For another provider, configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and `SMTP_SECURITY`
(`starttls` or `ssl`). Restart FastAPI after changing its environment. SMTP uses a bounded
in-memory queue and a socket timeout. Failed or dropped emails are logged. Pending emails may
be lost when the process stops. Existing PostgreSQL alerts remain available.

## Live demo

```powershell
uv run --directory backend python -m app.db.live_demo
```

The simulator writes to the configured development database. By default it samples 12 stations
every 5 s and updates their heartbeats every 30 s. It reuses its own `demo-esp32-*` stations
tagged `demo-sim` and preserves their telemetry and accumulated rain on restart. An advisory
lock allows one simulator per database. Use `--stations 3 --seconds 30` for a shorter run.
On normal stop or Ctrl+C it marks its stations offline.

The demo uses the same threshold evaluation and can write warning events for its stations.
MQTT transport and real SMTP delivery are outside the simulator's scope. Use Wokwi or a test
MQTT publisher to exercise the complete ingestion pipeline.

## Reset a development database

Stop the simulator and all ingestion processes writing to the target. Preview the host,
database, schema and row counts before running the optional confirmed reset.

```powershell
uv run --directory backend python -m app.db.reset_db
uv run --directory backend python -m app.db.reset_db --confirm
```

Confirmation clears the five application tables in the target schema, including **user accounts
and water alert rules**, and restarts generated IDs. It preserves table definitions and
unrelated tables. External foreign keys can prevent the reset. The reset advisory lock coordinates
with the live demo. MQTT ingestion processes must be stopped separately.

## Testing

```powershell
uv sync --locked
uv run pytest --collect-only -q
uv run pytest -q
git diff --check
git status --short
```

Unit and AppTest fixtures isolate application configuration and replace MQTT and SMTP clients
as needed. To exercise PostgreSQL, point to the server binaries. The fixture starts a disposable
loopback cluster and creates separate test databases in it.

```powershell
$env:NGAPSENSE_TEST_POSTGRES_BIN = 'C:/path/to/postgresql/bin'
uv run pytest -q
```

Use a separate loopback broker and database for a service smoke test. Verify both SUBACK results,
new station discovery, live and retained status, alert deduplication, and recovery after broker
and database outages. Mock SMTP and check that the alert row is visible from another transaction
when the mail worker dispatches it. Use a real SMTP recipient only with explicit test authorization.

Open Streamlit against a disposable development database and exercise table selection,
Online and Offline filters, the history charts, manual refresh, and the warning threshold
form. Stop and restart the test database or API to check the last successful snapshot and
recovery. Check broker subscription and PostgreSQL availability independently.
To verify the timeouts on the deployment connection, run `SHOW statement_timeout` and
`SHOW lock_timeout` through an application session. Use a test SMTP recipient only with
explicit authorization.

## Current limitations and planned features

Administrator login, remote actuator controls, chatbot queries, and forecast integration are
planned. The scikit-learn prototype in `AI/` is standalone. Production deployment requires
authenticated and authorized REST access and MQTT identity and access controls. Before enabling
remote control, define command authorization per device and verify actuator execution and
safe local behavior during network loss. The current ACK reports message receipt only.
