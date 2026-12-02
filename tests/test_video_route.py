"""Video API contract tests, without a camera, SQL connection or ML runtime."""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from flask import Flask


class VideoRouteTests(unittest.TestCase):
    def setUp(self):
        self.saved_paths = []
        self.video = types.ModuleType('video_edit')

        def frames(path, *, diagnostics=None):
            if diagnostics is not None:
                diagnostics["reported_fps"] = 30.0
            self.saved_paths.append(path)
            self.assertTrue(Path(path).exists())
            return 30.0, [1.0] * 390, 13.0, 640, 480

        self.video.process_video_frames = Mock(side_effect=frames)
        self.signal = types.ModuleType('filter_and_peaks')
        methods = {
            'denoise_ppg': ([0.1] * 300, [0.1] * 300),
            'stable_signal_duration_sec': 10.0,
            'find_peaks': [1.0, 2.0],
            'peaks_local_to_video': [4.0, 5.0],
            'peaks_video_to_local': [1.0, 2.0],
            'compute_quality_metrics': {'peaks_count': 2, 'mean_hr_bpm': 60.0},
            'build_fake_peaks': [1.1, 2.1],
        }
        for name, result in methods.items():
            setattr(self.signal, name, Mock(return_value=result))
        self.signal.SIGNAL_START_OFFSET_SEC = 3.0
        self.timing = types.ModuleType('session_timing')
        self.timing.parse_recording_started_at = Mock(return_value=None)
        self.timing.build_peak_window_metadata = Mock(return_value={
            'peak_window_start_sec': 3.5, 'peak_window_end_sec': 12.5,
        })
        self.ml = types.ModuleType('ppg_quality.classifier')
        self.ml.classify_signal_windows = Mock(return_value={
            'quality_label': 'bad', 'quality_prob_good': 0.1,
            'quality_prob_bad': 0.9, 'quality_windows': [{'label': 'bad'}],
            'quality_bad_windows': 1, 'quality_allowed_bad_windows': 0,
        })
        spec = importlib.util.spec_from_file_location(
            'video_route_under_test', Path(__file__).resolve().parents[1] / 'video_route.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {
            'video_edit': self.video, 'filter_and_peaks': self.signal,
            'session_timing': self.timing, 'ppg_quality.classifier': self.ml,
        }):
            sys.modules.pop('video_service', None)
            spec.loader.exec_module(module)
        app = Flask(__name__)
        module.setup_video_route(app)
        self.client = app.test_client()

    def upload(self, **fields):
        return self.client.post('/process_video', data={
            'video': (io.BytesIO(b'video fixture'), 'clip.mp4'),
            'recording_started_at': '2026-09-08T10:00:00Z',
            **fields,
        })

    def test_ml_bad_label_preserves_signal_response_and_cleans_upload(self):
        response = self.upload()
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data['quality_label'], 'bad')
        self.assertEqual(data['real_peaks'], [1.0, 2.0])
        self.assertEqual(data['fake_peaks'], [1.1, 2.1])
        self.assertEqual(len(data['signal']), 300)
        self.assertEqual(data['signal_start_sec'], 3.0)
        self.assertEqual(data['signal_end_sec'], 13.0)
        self.assertNotIn('not_reading', data)
        self.ml.classify_signal_windows.assert_called_once()
        self.assertTrue(all(not Path(p).exists() for p in self.saved_paths))

    def test_cues_filter_peaks_and_ml_input_to_counted_interval(self):
        self.timing.build_peak_window_metadata.return_value = {
            'peak_window_start_sec': 4.5, 'peak_window_end_sec': 10.5,
        }
        response = self.upload(counting_start_sec='4.5', counting_end_sec='10.5')
        self.assertEqual(response.status_code, 200)
        self.signal.peaks_video_to_local.assert_called_once_with([5.0])
        self.assertEqual(len(self.signal.find_peaks.call_args.args[0]), 300)
        self.assertEqual(response.get_json()['quality']['duration_sec'], 6.0)
        args = self.ml.classify_signal_windows.call_args.kwargs
        self.assertEqual(len(args['signal']), 180)
        self.assertEqual(args['duration_sec'], 6.0)
        self.assertEqual(response.get_json()['quality_window_origin_sec'], 4.5)

    def test_tail_trim_only_changes_input_to_peak_detection(self):
        for end, expected_detector_samples in [(12.0, 285), (12.8, 294)]:
            with self.subTest(end=end):
                self.signal.find_peaks.reset_mock()
                self.ml.classify_signal_windows.reset_mock()
                self.timing.build_peak_window_metadata.return_value = {
                    'peak_window_start_sec': 3.5, 'peak_window_end_sec': end,
                }
                response = self.upload(
                    counting_start_sec='3.5', counting_end_sec=str(end),
                    trim_peak_detection_tail='true',
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.get_json()['signal']), 300)
                detector_signal = self.signal.find_peaks.call_args.args[0]
                self.assertEqual(len(detector_signal), expected_detector_samples)
                quality_signal = self.ml.classify_signal_windows.call_args.kwargs['signal']
                self.assertEqual(len(quality_signal), round((end - 3.5) * 30))

    def test_invalid_cue_interval_is_client_error_and_cleans_upload(self):
        self.timing.build_peak_window_metadata.side_effect = ValueError('Invalid cue interval')
        self.assertEqual(self.upload(counting_start_sec='1').status_code, 400)
        self.ml.classify_signal_windows.assert_not_called()
        self.assertTrue(all(not Path(p).exists() for p in self.saved_paths))

    def test_diagnostics_separates_quality_and_timing_rejections(self):
        fields = {
            'counting_start_sec': '3.5',
            'counting_end_sec': '13.04',
        }
        with (
            patch.dict(os.environ, {'CAPTURE_DIAGNOSTICS': 'true'}),
            self.assertLogs('video_route_under_test', level='INFO') as captured,
        ):
            self.assertEqual(self.upload(**fields).status_code, 200)
            self.timing.build_peak_window_metadata.side_effect = ValueError('Invalid cue interval')
            self.assertEqual(self.upload(**fields).status_code, 400)
        first, second = [json.loads(r.getMessage().split(' ', 1)[1])
                         for r in captured.records]
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(first['outcome'], 'quality_rejected')
        self.assertEqual(first['quality_windows'], [{'label': 'bad'}])
        self.assertEqual(first['processed_samples'], 300)
        self.assertEqual(first['samples_before_window'], 15)
        self.assertEqual(first['samples_after_window'], 15)
        self.assertEqual(second['outcome'], 'timing_rejected')
        self.assertEqual(second['end_margin_sec'], -0.04)
        self.assertEqual(second['reported_fps'], 30)
        self.assertNotIn('quality_label', second)
        self.assertNotIn('signal', first)

    def test_diagnostics_disabled_does_not_collect_frame_timestamps(self):
        with patch.dict(os.environ, {'CAPTURE_DIAGNOSTICS': 'false'}):
            self.assertEqual(self.upload().status_code, 200)
        self.assertNotIn('diagnostics', self.video.process_video_frames.call_args.kwargs)

    def test_new_client_can_skip_derived_vitals(self):
        self.assertEqual(self.upload(include_vitals='false').status_code, 200)
        self.assertIs(
            self.signal.compute_quality_metrics.call_args.kwargs['include_vitals'],
            False,
        )

    def test_good_label_is_returned(self):
        self.ml.classify_signal_windows.return_value.update(
            quality_label='good', quality_prob_good=0.9, quality_prob_bad=0.1)
        self.assertEqual(self.upload().get_json()['quality_label'], 'good')

    def test_missing_upload_is_client_error(self):
        self.assertEqual(self.client.post('/process_video').status_code, 400)
        self.ml.classify_signal_windows.assert_not_called()

    def test_processing_failure_is_server_error_and_cleans_upload(self):
        self.ml.classify_signal_windows.side_effect = RuntimeError('model unavailable')
        response = self.upload()
        self.assertEqual(response.status_code, 500)
        self.assertTrue(response.get_json()['server_error'])
        self.assertTrue(all(not Path(p).exists() for p in self.saved_paths))


if __name__ == '__main__':
    unittest.main()
