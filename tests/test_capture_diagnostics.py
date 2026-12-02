import unittest

from capture_diagnostics import frame_timing, illumination_windows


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


    def test_illumination_uses_video_time_and_groups_pixel_summaries(self):
        windows = illumination_windows(
            [230, 240, 250, 200, 220], [.1, .3, .8, 0, .2],
            [100, 200, 400, 5200, 5900], 24, timestamps_usable=True,
        )
        self.assertEqual([window['start_sec'] for window in windows], [0, .25, 5])
        self.assertEqual(windows[0]['frames'], 2)
        self.assertEqual(windows[0]['red_mean'], 235)
        self.assertEqual(windows[0]['red_std'], 5)
        self.assertEqual(windows[0]['red_near_ceiling_fraction'], .2)

    def test_illumination_can_use_decoded_frame_rate(self):
        windows = illumination_windows([100, 120], [0, .2], [0, 0], 4,
                                       timestamps_usable=False)
        self.assertEqual([window['start_sec'] for window in windows], [0, .25])
