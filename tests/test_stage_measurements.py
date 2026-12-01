import json
import unittest
from unittest.mock import MagicMock, patch

import experiment_service as service
from filter_and_peaks import compute_quality_metrics
from stage_measurements import serialize_measurements


def recording(kind):
    return {
        "index": 1,
        "kind": kind,
        "quality_label": "good",
        "duration_seconds": 25,
        "fps": 30,
        "signal_start_sec": 3,
        "signal": [0.0, 0.2],
        "peaks": [0.5, 1.25],
    }


class StageMeasurementsTests(unittest.TestCase):
    def test_unaccepted_measurements_fail_before_writing(self):
        invalid = recording("count") | {"quality_label": "bad"}
        with patch.object(service, "get_connection") as connection:
            with self.assertRaises(ValueError):
                service.save_assessment(
                    client_install_id="test-install", trial_id=1, phase="pre",
                    heartbeat_score=71, questionnaire_score=82, measurements=[invalid],
                )
        connection.assert_not_called()

    def test_stage_upserts_bind_scores_and_signals_in_same_statement(self):
        cases = [
            (service.save_assessment,
             {"phase": "pre", "heartbeat_score": 71, "questionnaire_score": 82},
             "Assessments", "count"),
            (service.save_session, {"session_number": 1, "score": 75},
             "Sessions", "training"),
        ]
        for save, params, table, kind in cases:
            with self.subTest(table=table):
                connection = MagicMock()
                cursor = connection.__enter__.return_value.cursor.return_value
                with (
                    patch.object(service, "get_connection", return_value=connection),
                    patch.object(service, "_assert_trial_owned", return_value=2),
                    patch.object(service, "_load_progress", return_value={"trial_id": 1}),
                ):
                    self.assertEqual(save(
                        client_install_id="test-install", trial_id=1,
                        measurements=[recording(kind)], **params,
                    ), {"trial_id": 1})
                sql, *values = cursor.execute.call_args_list[0].args
                self.assertIn(f"MERGE {table}", sql)
                self.assertIn("MeasurementsJson = ?", sql)
                self.assertEqual(sql.count("?"), len(values))
                self.assertEqual(values[2], 71 if table == "Assessments" else 75)
                payloads = [json.loads(v) for v in values
                            if isinstance(v, str) and v.startswith("[")]
                self.assertEqual(payloads, [[recording(kind)], [recording(kind)]])

    def test_accepts_empty_and_absent_legacy_measurement_lists(self):
        options = {"kinds": ("training",), "max_index": 2}
        self.assertIsNone(serialize_measurements(None, **options))
        self.assertEqual(serialize_measurements([], **options), "[]")

    def test_new_video_response_has_metadata_without_legacy_vitals(self):
        args = ([3.5, 4.25, 5.0], 26, 30, 640, 480)
        metadata = compute_quality_metrics(*args, include_vitals=False)
        self.assertEqual(metadata["peaks_count"], 3)
        self.assertEqual(metadata["fps"], 30)
        for field in ("mean_hr_bpm", "ibi_cv", "rmssd"):
            self.assertNotIn(field, metadata)
        self.assertEqual(compute_quality_metrics(*args)["mean_hr_bpm"], 80)
