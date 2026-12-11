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
| `status` | Retained online announcement and sensor-health heartbeat at connect and every 30 s. The broker publishes the retained QoS 1 Last Will `{"online":false}`. |
| `cmd` and `cmd/ack` | Firmware logs the command and acknowledges receipt at QoS 0. The local servo operates through its button. |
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
| `GET /health/mqtt` | HTTP 200 with `{"connected":true}` when the broker connection is up, or HTTP 503 with `{"connected":false}`. SUBACK and PostgreSQL health are checked separately. |
| `GET /health/db` | HTTP 200 with `{"database":"connected"}` when the required tables are visible. HTTP 503 gives `database: unavailable` for a temporary PostgreSQL failure or `database: schema_incomplete` with missing tables and the initialization command. |
| `GET /stations` | Station IDs, online state, and nullable last heartbeat. |
| `GET /stations/{device_id}/status` | Station connectivity, firmware, RSSI, uptime, sensor status and last live status receipt time. |
| `GET /stations/{device_id}/latest` | Latest unified reading by timestamp and ID. `reading` is `null` until the first reading. |
| `GET /stations/{device_id}/history` | Unified readings in ascending timestamp and ID order for the inclusive UTC time window. |
| `GET /stations/{device_id}/alerts` | Up to 100 recent alert events, newest first. |
| `GET /stations/{device_id}/water-alert` | `threshold_cm` and `email_configured`. |
| `PUT /stations/{device_id}/water-alert` | Saves `{"threshold_cm":30}` or disables the rule with `{"threshold_cm":null}`. |

History takes timezone-aware `start` and `end` query parameters up to 24 hours apart.
For example, use `start=2026-12-06T01:00:00Z&end=2026-12-06T02:00:00Z`. Latest and history
preserve recorded nulls and zeros. A known offline station can still return telemetry.
Missing stations return HTTP 404 and invalid history or alert settings return HTTP 422.

## Configuration

Install uv and use Python 3.13+. Copy the root `.env.example` to `.env` on first setup and
fill in the connection URL. Process environment values take precedence.

| Setting | Value or default |
| --- | --- |
| `DATABASE_URL` | Required `postgresql+psycopg://user:password@host:5432/dbname`. Percent-encode reserved characters in the password. |
| `MQTT_HOST`, `MQTT_PORT` | Default `broker.emqx.io` and `1883`. Supply the broker's TLS port when needed. |
| `MQTT_TOPIC_ROOT` | Default `ngapsense`. Match firmware `TOPIC_ROOT`. Use letters, digits, `_`, `-`, or `.` in each nonempty slash-delimited segment. |
| `MQTT_TLS`, `MQTT_USERNAME`, `MQTT_PASSWORD` | TLS defaults to false. Set `true` for certificate and hostname verification. A password requires a username. |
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

On a public broker, anyone who can publish under the same root can create or impersonate a
station. Choose a team-specific root to avoid collisions. Authentication and authorization
require broker credentials and topic permissions. Use a private broker with TLS for private data.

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

Open `http://localhost:8501`. REST can start with valid configuration during a broker or
PostgreSQL outage. Dashboard live readings refresh every 5 s and the station list and MQTT
health about every 30 s. Cached connectivity and broker status show the last successful check.
A failed status request leaves valid telemetry available. Sensor health and station online state
come from backend data. A confirmed database outage pauses the live station requests until the
next station-list check while broker health remains available.

Historical charts use Vietnam time (UTC+7) and preserve nulls. Rainfall bars sum observed
changes between consecutive valid counter readings. Gaps, null intervals, and resets are excluded.
A measured zero means the available adjacent readings showed no increase.

## Wokwi and the debug listener

1. Set a distinct `DEVICE_ID` for each station and match the broker and topic root in
   `firmware/config.h` and backend configuration.
2. Run `uv run python firmware/bundle.py`. Load `firmware/dist/wokwi_sketch.ino`,
   `firmware/diagram.json`, and `firmware/libraries.txt` in an ESP32 Wokwi project.
3. Optionally copy `backend/.env.example` to `backend/.env` and run
   `uv run python -u backend/mqtt_listener.py`. The listener uses that file and
   `MQTT_DEVICE_ID` to print status and telemetry for one device. It runs independently
   and verifies delivery to the listener. Check FastAPI or PostgreSQL to verify ingestion.
4. Start Wokwi. Check the 5 s telemetry, 30 s heartbeat and water readings. A simulated rain tip
   adds about 0.28 mm. In Wokwi, click the green **Servo** button or press **S** to toggle
   between 0° and 90°. The servo runs locally over Wi-Fi or broker outages.

## Water alerts and SMTP

In **Thông báo**, select a station, enable **Bật ngưỡng cảnh báo**, set the threshold in cm
and save. A valid reading strictly above the threshold creates one warning. Readings at or below
the threshold rearm the warning. Null water readings leave the rule state alone. Changing the
threshold rearms the rule. Disabling the threshold removes the rule while keeping alert history.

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
and database outages. Mock SMTP in an automated test.

### Post-merge verification

- Pytest collected and passed 282 tests with the isolated PostgreSQL tests enabled. PostgreSQL
  17.12 verified upgrades with preserved telemetry, statement and lock timeouts, rollback,
  48-station demo batches, and the reset preview and restriction checks.
- FastAPI, Aedes 0.51.3, test MQTT publishers and PostgreSQL on loopback verified discovery,
  malformed payload rejection, nullable readings, alert delivery to a mock worker, recovery
  after broker and database outages, retained replays, the 90 s expiry and Last Will.
- Streamlit AppTest used the live REST API for thresholds, cached station state during a
  database outage, broker status and history. A 12-station live demo created a PostgreSQL
  warning, then marked those stations offline when it stopped.
- The bundled firmware compiled for ESP32 with Arduino ESP32 core 4.0.0, PubSubClient 2.8
  and ESP32Servo 6.0.0. Runtime verification used synthetic MQTT publishers. Wokwi,
  physical hardware, an interactive browser, Supabase and actual SMTP delivery remain untested.

## Current limitations and planned features

Administrator login, remote actuator controls, chatbot queries, and forecast integration are
planned. The scikit-learn prototype in `AI/` is standalone. Quality of service, public broker
access, raw sensor diagnostics, and best-effort email limit deployment use. Validate hardware,
broker ACLs and the chosen database connection mode in the target environment.
