from datetime import UTC, datetime, timedelta

import pytest

START = datetime(2026, 12, 7, 6, tzinfo=UTC)


def test_buckets_assign_increment_at_end_keep_observed_zero_and_clip_range(api, sample_reading):
    from utils.rainfall import rainfall_buckets

    # The first pair ends on a boundary. The next two samples straddle the final partial bucket.
    readings = [
        sample_reading("06:00:50", rain_mm=10), sample_reading("06:01:00", rain_mm=10.5),
        sample_reading("06:02:58", rain_mm=10.5), sample_reading("06:03:02", rain_mm=10.5),
        sample_reading("06:03:08", rain_mm=11),
    ]
    assert rainfall_buckets(readings, START, START + timedelta(minutes=3, seconds=5)) == (
        timedelta(minutes=1), [0.5, None, None, 0.0],
    )


@pytest.mark.parametrize(("offset", "first_rain", "last_rain", "uptime"), [
    (0, 10, 11, 100_000), (16, 10, 11, 100_000), (5, 10, 9, 100_000),
    (5, 10, 11, 99_999), (5, None, 11, 100_000), (5, 10, None, 100_000),
])
def test_invalid_pairs_leave_bucket_empty(api, sample_reading, offset, first_rain, last_rain, uptime):
    from utils.rainfall import rainfall_buckets

    readings = [sample_reading("06:00:00", rain_mm=first_rain),
                sample_reading(f"06:00:{offset:02}", rain_mm=last_rain) | {"uptime_ms": uptime}]
    assert rainfall_buckets(readings, START, START + timedelta(minutes=1))[1] == [None]


def test_null_measurement_breaks_adjacency_and_large_uptime_keeps_precision(api, sample_reading):
    from utils.rainfall import rainfall_buckets

    readings = [
        sample_reading("06:00:00", rain_mm=10), sample_reading("06:00:05"),
        sample_reading("06:00:10", rain_mm=11) | {"uptime_ms": 2**63 - 1},
        sample_reading("06:00:15", rain_mm=12) | {"uptime_ms": 2**63 - 2},
    ]
    assert rainfall_buckets(readings, START, START + timedelta(minutes=1))[1] == [None]
