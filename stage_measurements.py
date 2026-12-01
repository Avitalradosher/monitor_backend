"""Validate and serialize the accepted recordings for a completed stage."""

import json
import math


def _is_finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def serialize_measurements(measurements, *, kinds, max_index):
    if measurements is None:
        return None
    if not isinstance(measurements, list) or len(measurements) > max_index:
        raise ValueError("invalid measurements list")

    validated = []
    previous_index = 0
    for measurement in measurements:
        if not isinstance(measurement, dict):
            raise ValueError("invalid measurement")
        index = measurement.get("index")
        kind = measurement.get("kind")
        if type(index) is not int or not previous_index < index <= max_index:
            raise ValueError("measurements must have ascending round indices")
        if kind not in kinds or measurement.get("quality_label") != "good":
            raise ValueError("only accepted measurements of the stage can be saved")
        previous_index = index

        item = {"index": index, "kind": kind, "quality_label": "good"}
        for key in ("duration_seconds", "fps", "signal_start_sec"):
            value = measurement.get(key)
            if not _is_finite_number(value) or value < 0:
                raise ValueError(f"invalid measurement {key}")
            if key != "signal_start_sec" and value == 0:
                raise ValueError(f"invalid measurement {key}")
            item[key] = value

        for key in ("signal", "peaks"):
            values = measurement.get(key)
            if not isinstance(values, list) or not all(map(_is_finite_number, values)):
                raise ValueError(f"invalid measurement {key}")
            item[key] = values
        if not item["signal"]:
            raise ValueError("measurement signal is empty")

        if "peak_window_start_sec" in measurement or "peak_window_end_sec" in measurement:
            start = measurement.get("peak_window_start_sec")
            end = measurement.get("peak_window_end_sec")
            if not all(map(_is_finite_number, (start, end))) or not 0 <= start < end:
                raise ValueError("invalid measurement peak window")
            item["peak_window_start_sec"] = start
            item["peak_window_end_sec"] = end

        validated.append(item)
    return json.dumps(validated, allow_nan=False, separators=(",", ":"))
