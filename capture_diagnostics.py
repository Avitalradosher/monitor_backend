"""Opt-in summary statistics for comparing recording pipelines."""

import math

import numpy as np


def finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return round(number, 6) if math.isfinite(number) else None


def frame_timing(timestamps_ms):
    if len(timestamps_ms) < 2:
        return {"timestamps_usable": False}
    timestamps = np.asarray(timestamps_ms, dtype=float)
    if not np.isfinite(timestamps).all():
        return {"timestamps_usable": False}
    intervals = np.diff(timestamps)
    if (intervals < 0).any() or not (intervals > 0).any():
        return {"timestamps_usable": False}
    positive = intervals[intervals > 0]
    median = float(np.median(positive))
    span = float(timestamps[-1] - timestamps[0])
    return {
        "timestamps_usable": True,
        "first_frame_ms": finite(timestamps[0]),
        "last_frame_ms": finite(timestamps[-1]),
        "frame_timestamp_span_sec": finite(span / 1000),
        "duration_estimated_from_timestamps_sec": finite((span + median) / 1000),
        "timestamp_fps": finite((len(timestamps) - 1) * 1000 / span),
        "frame_interval_p50_ms": finite(median),
        "frame_interval_p95_ms": finite(np.percentile(positive, 95)),
        "frame_interval_max_ms": finite(np.max(positive)),
        "duplicate_timestamps": int((intervals == 0).sum()),
    }
