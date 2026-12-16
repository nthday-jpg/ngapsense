"""Feed simulated water and rain readings into the configured NgapSense database."""

import argparse
import math
import random
from collections import deque
from datetime import UTC, datetime, timedelta
from itertools import chain
from time import monotonic, sleep
from uuid import uuid4

from sqlalchemy import Connection, func, insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX
from app.db.session import get_engine
from app.models.tables import Station, Telemetry
from app.services.stations import latest_reading
from app.services.water_alerts import evaluate_reading

DEMO_LOCK = int.from_bytes(b"NGAPDEMO", "big")
SAMPLE_SECONDS = 5
HISTORY_WINDOW = timedelta(hours=6)
RAIN_TIP_MM = 0.2794
RAIN_WINDOW = timedelta(seconds=60)


class DemoStation:
    def __init__(self, device_id: str, previous: Telemetry | None) -> None:
        self.device_id = device_id
        self.rng = random.Random(device_id)
        self.baseline = self.rng.uniform(18, 60)
        self.water = self.baseline if previous is None or previous.water_level is None else previous.water_level
        self.rssi = self.rng.randint(-75, -45)
        self.rain_period = self.rng.uniform(240, 620)
        self.rain_peak = self.rng.uniform(22, 68)
        self.rain_phase = self.rng.uniform(0, math.tau)
        self.uptime_ms = (previous.uptime_ms or 0) if previous else 0
        self.rain_mm = (previous.rain_mm or 0.0) if previous else 0.0
        self.pending_tips = 0.0
        self.recent_tips: deque[tuple[datetime, int]] = deque()

    def sample(self, now: datetime) -> dict:
        self.uptime_ms += SAMPLE_SECONDS * 1000
        phase = math.tau * self.uptime_ms / (1000 * self.rain_period) + self.rain_phase
        rain_intensity = self.rain_peak * max(0.0, math.sin(phase) - 0.15)
        self.pending_tips += rain_intensity * SAMPLE_SECONDS / (3600 * RAIN_TIP_MM)
        tips = int(self.pending_tips)
        self.pending_tips -= tips
        if tips:
            self.rain_mm += RAIN_TIP_MM * tips
            self.recent_tips.append((now, tips))
        while self.recent_tips and self.recent_tips[0][0] <= now - RAIN_WINDOW:
            self.recent_tips.popleft()
        recent_count = sum(count for _, count in self.recent_tips)

        runoff = max(0.0, math.sin(phase - 0.8)) * self.rain_peak * 0.45
        target = self.baseline + runoff + 2.0 * math.sin(phase / 2)
        self.water = max(0.0, self.water + 0.08 * (target - self.water) + self.rng.gauss(0, 0.15))
        return {
            "device_id": self.device_id,
            "timestamp": now,
            "water_level": round(self.water, 2),
            "rain_mm": round(self.rain_mm, 4),
            "rain_rate": round(3600 * RAIN_TIP_MM * recent_count / RAIN_WINDOW.total_seconds(), 4),
            "rssi": self.rssi + self.rng.randint(-3, 3),
            "uptime_ms": self.uptime_ms,
        }


def load_demo_stations(db: Session, count: int) -> list[DemoStation]:
    device_ids = db.scalars(
        select(Station.device_id).where(Station.device_id.startswith(DEMO_PREFIX))
        .order_by(Station.device_id).limit(count)
    ).all()
    profiles = [DemoStation(device_id, latest_reading(db, device_id)) for device_id in device_ids]
    for _ in range(count - len(profiles)):
        device_id = f"{DEMO_PREFIX}{uuid4().hex[:10]}"
        db.add(Station(device_id=device_id))
        profiles.append(DemoStation(device_id, None))
    return profiles


def backfill_history(db: Session, profiles: list[DemoStation], now: datetime) -> int:
    start = now - HISTORY_WINDOW
    interval = timedelta(seconds=SAMPLE_SECONDS)
    stored = 0
    for index, profile in enumerate(profiles):
        readings = db.scalars(
            select(Telemetry)
            .where(Telemetry.device_id == profile.device_id, Telemetry.timestamp.between(start, now))
            .order_by(Telemetry.timestamp, Telemetry.id)
        ).all()
        previous = None
        next_sample = start
        rows = []
        for reading in chain(readings, (None,)):
            boundary = now if reading is None else reading.timestamp
            last_missing = boundary - interval
            if next_sample <= last_missing:
                simulation = DemoStation(profile.device_id, previous) if readings else profile
                while next_sample <= last_missing:
                    rows.append(simulation.sample(next_sample))
                    next_sample += interval
                if reading is None:
                    profiles[index] = simulation
            previous = reading
            next_sample = boundary + interval
        if rows:
            db.execute(insert(Telemetry), rows)
            stored += len(rows)
    return stored


def write_samples(db: Session, profiles: list[DemoStation], now: datetime) -> None:
    for profile in profiles:
        row = profile.sample(now)
        station = db.get_one(Station, profile.device_id)
        station.last_seen_at = now
        db.add(Telemetry(**row))
        evaluate_reading(db, profile.device_id, row["water_level"], now)


def run_demo(connection: Connection, count: int, seconds: int | None) -> None:
    with connection.begin():
        if not connection.scalar(select(func.pg_try_advisory_lock(DEMO_LOCK))):
            raise RuntimeError("A live NgapSense simulator is already running for this database.")

    try:
        with Session(connection) as db, db.begin():
            profiles = load_demo_stations(db, count)
            stored = backfill_history(db, profiles, datetime.now(UTC))
        print(f"{stored} historical readings added for {count} demo stations.", flush=True)
        next_sample = monotonic()
        deadline = next_sample + seconds if seconds is not None else math.inf
        while next_sample < deadline:
            sleep(max(0.0, next_sample - monotonic()))
            now = datetime.now(UTC)
            with Session(connection) as db, db.begin():
                write_samples(db, profiles, now)
            print(f"{now.isoformat(timespec='seconds')} · {count} readings stored", flush=True)
            next_sample = max(next_sample + SAMPLE_SECONDS, monotonic())
        sleep(max(0.0, deadline - monotonic()))
    finally:
        if not connection.invalidated:
            with connection.begin():
                connection.execute(select(func.pg_advisory_unlock(DEMO_LOCK)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", type=int, default=12, help="Number of demo stations (default 12).")
    parser.add_argument("--seconds", type=int, help="Stop after this many seconds. Runs until Ctrl+C by default.")
    args = parser.parse_args()
    if args.stations < 1 or (args.seconds is not None and args.seconds < 1):
        parser.error("--stations and --seconds must be positive")

    try:
        with get_engine().connect() as connection:
            run_demo(connection, args.stations, args.seconds)
    except KeyboardInterrupt:
        print("Live demo stopped.", flush=True)
    except SQLAlchemyError:
        raise SystemExit("Could not feed demo data. Check PostgreSQL access and that the tables are initialized.") from None
    except RuntimeError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
