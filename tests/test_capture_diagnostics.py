import unittest

from capture_diagnostics import frame_timing


class CaptureDiagnosticsTests(unittest.TestCase):
    def test_reports_nonuniform_frame_interval(self):
        result = frame_timing([0, 32, 65, 130])
        self.assertEqual(result["frame_interval_p50_ms"], 33)
        self.assertEqual(result["frame_interval_max_ms"], 65)
        self.assertEqual(result["frame_timestamp_span_sec"], 0.13)
        self.assertEqual(result["duration_estimated_from_timestamps_sec"], 0.163)

    def test_all_zero_or_nonmonotonic_timestamps_are_reported_as_unusable(self):
        for timestamps in ([0, 0, 0], [0, 30, 20], [0, float("nan")]):
            with self.subTest(timestamps=timestamps):
                self.assertEqual(frame_timing(timestamps), {"timestamps_usable": False})
