"""Feed fixed demo stations without sending device commands or email."""

import argparse
from datetime import UTC, datetime, timedelta
from math import sin
from time import monotonic, sleep

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX
from app.db.session import get_engine
from app.models.tables import Telemetry
from app.schemas import TelemetryPayload
from app.services.ingestion import get_or_create_station, store_reading

SAMPLE_SECONDS = 5
HISTORY_SAMPLES = 2 * 60 * 60 // SAMPLE_SECONDS
DEMO_IDS = tuple(f"{DEMO_PREFIX}{number:02}" for number in range(1, 13))
RAIN_TIP_MM = 0.2794


def sample(number: int, tick: int) -> TelemetryPayload:
    period = 9 + 4 * number
    rain_delta = RAIN_TIP_MM if tick % period == 0 else 0.0
    baseline_cm = 24 + 6 * (number % 4)
    return TelemetryPayload(
        water_level=round(baseline_cm + 22 * sin(tick / 50 + number), 2),
        rain_mm=tick // period * RAIN_TIP_MM,
        rain_delta_mm=rain_delta,
        rain_rate=rain_delta * 3600 / SAMPLE_SECONDS,
        uptime_ms=tick * SAMPLE_SECONDS * 1000,
    )


def seed_history(engine: Engine, device_ids: tuple[str, ...], now: datetime) -> None:
    with Session(engine) as db, db.begin():
        for number, device_id in enumerate(device_ids):
            station = get_or_create_station(db, device_id)
            if db.scalar(select(Telemetry.id).where(Telemetry.device_id == device_id).limit(1)) is not None:
                continue
            for tick in range(1, HISTORY_SAMPLES + 1):
                timestamp = now - timedelta(seconds=(HISTORY_SAMPLES + 1 - tick) * SAMPLE_SECONDS)
                store_reading(db, station, sample(number, tick), timestamp)


def run_demo(engine: Engine, device_ids: tuple[str, ...], seconds: int | None = None) -> None:
    seed_history(engine, device_ids, datetime.now(UTC))
    deadline = monotonic() + seconds if seconds is not None else float("inf")
    tick = HISTORY_SAMPLES + 1
    started = monotonic()
    while started < deadline:
        now = datetime.now(UTC)
        with Session(engine) as db, db.begin():
            for number, device_id in enumerate(device_ids):
                station = get_or_create_station(db, device_id)
                store_reading(db, station, sample(number, tick), now)
        print(f"{now.isoformat(timespec='seconds')} · {len(device_ids)} readings stored", flush=True)
        tick += 1
        sleep(max(0, min(started + SAMPLE_SECONDS, deadline) - monotonic()))
        started = monotonic()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=int, choices=range(1, len(DEMO_IDS) + 1), default=len(DEMO_IDS))
    parser.add_argument("--seconds", type=int, help="Run until Ctrl+C if omitted.")
    args = parser.parse_args()
    try:
        run_demo(get_engine(), DEMO_IDS[:args.stations], args.seconds)
    except KeyboardInterrupt:
        print("Live demo stopped.")


if __name__ == "__main__":
    main()
