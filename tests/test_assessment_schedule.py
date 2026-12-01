import unittest
from unittest.mock import MagicMock, patch

import experiment_service as service


class AssessmentScheduleTests(unittest.TestCase):
    def build_slots(self, duration):
        return [
            {
                "trail_step": step,
                "local_wall_time": "2026-12-01T10:00",
                "scheduled_at_utc": "2026-12-01T08:00:00Z",
                "duration_minutes": duration if step in (1, 10) else 2,
            }
            for step in range(1, 11)
        ]

    def test_supports_new_default_and_legacy_assessment_durations(self):
        for duration in (None, 5, 7):
            with self.subTest(duration=duration):
                connection = MagicMock()
                cursor = connection.__enter__.return_value.cursor.return_value
                with (
                    patch.object(service, "get_connection", return_value=connection),
                    patch.object(service, "_assert_trial_owned", return_value=2),
                    patch.object(service, "_load_progress", return_value={"trial_id": 1}),
                ):
                    service.replace_session_schedule(
                        client_install_id="test-install", trial_id=1,
                        slots=self.build_slots(duration),
                    )
                saved = [
                    call.args[5] for call in cursor.execute.call_args_list
                    if "INSERT INTO SessionSchedules" in call.args[0]
                ]
                self.assertEqual(saved, [duration or 5, *([2] * 8), duration or 5])

    def test_rejects_training_duration_for_an_assessment(self):
        with patch.object(service, "get_connection") as connection:
            with self.assertRaises(ValueError):
                service.replace_session_schedule(
                    client_install_id="test-install", trial_id=1,
                    slots=self.build_slots(2),
                )
        connection.assert_not_called()
