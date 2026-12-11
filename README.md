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
  either null or numeric. Duplicate JSON keys are rejected at every depth. Extra fields are
  ignored. Optional telemetry `rssi` and `uptime_ms` follow PostgreSQL integer and bigint bounds.
- FastAPI automatically creates a station on its first valid live telemetry or accepted status
  and records the callback receipt time in UTC. Status requires a boolean `online` and can carry
  `fw`, `rssi`, `uptime_ms`, and `sensors.water_level` or `sensors.rain`. A live online
  status renews the 90 s heartbeat timeout. A retained online replay can fill missing metadata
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
| `GET /health/db` | HTTP 200 with `{"database":"connected"}` when the required application tables exist. HTTP 503 gives `database: unavailable` for a temporary PostgreSQL failure or `database: schema_incomplete` with `missing_tables` and the initialization command in `detail`. |
| `GET /stations` | Station IDs, online state, and nullable last heartbeat. |
| `GET /stations/{device_id}/status` | Station connectivity, firmware, RSSI, uptime, sensor status and last live status receipt time. |
| `GET /stations/{device_id}/latest` | Latest unified reading by timestamp and ID. `reading` is `null` until the first reading. |
| `GET /stations/{device_id}/history` | Unified readings in ascending timestamp and ID order for the inclusive UTC time window. |
| `GET /stations/{device_id}/alerts` | Up to 100 recent alert events, newest first. |
| `GET /stations/{device_id}/water-alert` | `threshold_cm` and `email_configured`. |
| `PUT /stations/{device_id}/water-alert` | Unauthenticated. Saves `{"threshold_cm":30}` or disables the rule with `{"threshold_cm":null}`. |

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
connection or the session pooler and configure TLS certificate verification. PostgreSQL session
settings depend on the pooler mode. Validate the settings on the connection method you deploy.
[Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)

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

## Start FastAPI and Streamlit

Run these in separate terminals from the repository root.

```powershell
uv run uvicorn app.main:app --app-dir backend --workers 1 --port 8000
```

```powershell
uv run streamlit run frontend/app.py --server.port 8501
```

Open `http://localhost:8501`. With valid configuration, REST starts during broker or PostgreSQL
outages. Streamlit targets one latest-reading request per station and one selected-station status
request every 5 s. The station list, PostgreSQL health, MQTT health, and recent alerts normally
refresh about every 30 s. **Làm mới dữ liệu** refreshes all live groups and health checks.
Changing the selected station fetches its status immediately. History keeps its own
station, range and refresh controls.

The dashboard uses the most recently fetched connectivity result for each station. A newer
status response replaces the list summary across the KPI, table, filters and station details.
The table and detail show the source and fetch time, including cached results. FastAPI computes
connectivity from heartbeat and status. Partial request failures preserve successful results and
mark previously loaded readings or alerts shown from cache.

The header displays PostgreSQL and MQTT separately. Database health can report ready, temporarily
unavailable, reachable with missing tables, or unchecked. A failed check labels the last result as
cached and shows its time. A confirmed outage pauses live station requests while broker health can
still refresh. If the schema is incomplete, the header shows the missing tables and the manual
`init_db` command. Queries for intact tables can continue. Schema health checks for required
tables on the search path.

Historical charts use Vietnam time (UTC+7) and preserve nulls. Rainfall compares adjacent counter
readings inside the selected window, excluding null rain readings, gaps over 15 s, counter decreases,
uptime decreases, and non-increasing timestamps. Buckets start at the selected range start and use
1, 5 or 15 minutes depending on the range. Coverage is the duration of valid reading intervals
intersecting a bucket divided by its actual length, including a shorter final bucket. A bucket
can be complete, partial, or missing. A hatched bar or open circle marks partial coverage. A
solid dot marks complete coverage with zero increase. A grey cross marks missing data.

Each increment goes to the bucket containing the ending reading, with a reading at an exact
boundary assigned to the preceding bucket. Only coverage is split across boundaries. No
interpolation or time-weighted rain allocation is performed. This timestamp convention cannot
locate the actual rainfall inside a measurement interval. The chart shows recorded increases and
coverage for each bucket and for the full range. With partial coverage, the total describes only
the observed intervals.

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

Open Streamlit in a browser. Select a station in the table, exercise Online and Offline filters,
and check that the KPI and station details follow the same status. Verify the 5 s live refresh,
independent history controls, partial and missing rainfall marks, and the alert threshold form.
In an isolated database, start with a required table missing and verify that the dashboard shows
the table name while displaying data from intact tables. Use the initialization command and
manually refresh to verify recovery. Test broker readiness independently from database health.

For a Supabase smoke test, use an authorized development or test database with the direct
connection or session pooler and TLS certificate verification. Initialize the schema and verify
`SHOW statement_timeout` and `SHOW lock_timeout` through an application connection. Confirm
ingestion, latest and history results, and alert rule transactions with a test device. Leave
existing Supabase data intact.

### Stabilization verification

- Pytest collected 306 cases. The default run passed 301, with five opt-in PostgreSQL
  cases run separately on the isolated cluster.
- PostgreSQL 17.12 on loopback verified missing-table detection, initialization with preserved
  telemetry, statement and lock timeouts, rollback and recovery, 48-station demo batches, and
  reset protections in disposable test databases. Mock SMTP verified that crossing alerts were
  already committed when dispatch began.
- Chrome exercised real Streamlit table selection, filters, history and coverage, live refresh
  and the alert threshold form. FastAPI, Aedes 0.51.3, and a synthetic MQTT publisher verified
  partial SUBACK, reconnect, telemetry persistence, and the dashboard update. The dashboard
  showed the missing rule table and continued displaying telemetry until schema recovery.
- The bundle compiled for ESP32 with Arduino ESP32 core 4.0.0, PubSubClient 2.8 and ESP32Servo
  6.0.0. Wokwi execution, hardware, Supabase and real SMTP delivery remain unverified.

### Local polling measurements

Sequential HTTP calls to a loopback FastAPI process used PostgreSQL 17.12 with one reading
and one recent alert per station. The table compares the reviewed commit with normal
5 s batches after moving alerts to the 30 s cadence. Normal times are medians of seven warmed
batches. SQL entries count application statements and their cumulative execution time. The
slow trial adds a 60 ms PostgreSQL sleep per statement. Measurements exclude station list and
health requests. They describe local data and latency.

| Stations | HTTP calls | SQL statements | Normal batch (ms) | SQL time (ms) | Slow batch (s) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3 → 2 | 5 → 3 | 10.6 → 4.2 | 0.9 → 0.5 | 0.38 → 0.19 |
| 4 | 9 → 5 | 17 → 9 | 35.5 → 22.8 | 3.6 → 1.7 | 1.25 → 0.68 |
| 12 | 25 → 13 | 49 → 25 | 64.7 → 58.6 | 9.2 → 5.3 | 3.66 → 1.91 |
| 48 | 97 → 49 | 193 → 97 | 344.0 → 181.3 | 41.4 → 20.2 | 14.47 → 7.22 |

When alerts and telemetry are due together, the live workload still uses `2N + 1` HTTP calls
and `4N + 1` application statements. The 30 s station-list/health cycle adds three HTTP calls
and two application statements in healthy operation. In the single-HTTP-500 trial, other
stations still refreshed and the failed station retained its last reading with a cache mark.
The default 12-station workload stayed within the target interval in the slow trial. At 48
stations the artificial slow trial still exceeded 5 s. Supabase latency has not been measured.

## Current limitations and planned features

Administrator login, remote actuator controls, chatbot queries, and forecast integration are
planned. The scikit-learn prototype in `AI/` is standalone. Production deployment requires
authenticated and authorized REST access and MQTT identity and access controls. Before enabling
remote control, define command authorization per device and verify actuator execution and
safe local behavior during network loss. The current ACK reports message receipt only.
