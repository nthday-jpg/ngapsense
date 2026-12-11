from datetime import datetime, timedelta
from itertools import pairwise

from constants import TELEMETRY_CHART_GAP


def rainfall_buckets(
    readings: list[dict], start: datetime, end: datetime,
) -> tuple[timedelta, list[float | None]]:
    duration = end - start
    minutes = 1 if duration <= timedelta(hours=1) else 5 if duration <= timedelta(hours=6) else 15
    step = timedelta(minutes=minutes)
    count, remainder = divmod(duration, step)
    totals: list[float | None] = [None] * (count + bool(remainder))

    samples = [(datetime.fromisoformat(row["timestamp"]), row["rain_mm"], row["uptime_ms"]) for row in readings]
    samples.sort(key=lambda sample: sample[0])
    for (left, before, previous_uptime), (right, after, uptime) in pairwise(samples):
        if left < start or right > end or not timedelta(0) < right - left <= TELEMETRY_CHART_GAP:
            continue
        if before is None or after is None or after < before:
            continue
        if uptime is not None and previous_uptime is not None and uptime < previous_uptime:
            continue

        # Assign the entire increment to the ending reading, including the right boundary.
        bucket = (right - start - timedelta.resolution) // step
        totals[bucket] = (totals[bucket] or 0.0) + (after - before)
    return step, totals
