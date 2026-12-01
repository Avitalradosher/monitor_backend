"""Research group allocation and admin marking; no live database is used."""
import unittest
from unittest.mock import MagicMock, patch

import experiment_service as service


class ResearchGroupTests(unittest.TestCase):
    def connection(self, rows):
        context = MagicMock()
        cursor = context.__enter__.return_value.cursor.return_value
        cursor.fetchone.side_effect = rows
        return context, cursor

    def test_new_install_can_receive_either_arm(self):
        for condition, mode in [('real', 'ppg'), ('control', 'audio')]:
            with self.subTest(condition=condition):
                context, cursor = self.connection([None, (42,), (9,), ('P001', condition)])
                with patch.object(service, 'get_connection', return_value=context), patch.object(
                    service, '_next_participant_code', return_value='P001'
                ), patch.object(service, 'choice', return_value=condition) as assign:
                    result = service.bootstrap_participant('new-install')
                assign.assert_called_once_with(('real', 'control'))
                inserts = [call.args for call in cursor.execute.call_args_list
                           if 'INSERT INTO Participants' in call.args[0]]
                self.assertEqual(inserts[0][1:], ('new-install', 'P001', condition))
                self.assertEqual(result['training_mode'], mode)

    def test_existing_control_assignment_is_restored(self):
        context, cursor = self.connection([(42,)])
        saved = {'training_mode': 'audio', 'trial_id': 9}
        with patch.object(service, 'get_connection', return_value=context), patch.object(
            service, '_load_progress', return_value=saved
        ):
            self.assertEqual(service.bootstrap_participant('existing-install'), saved)
        self.assertFalse(any('INSERT' in call.args[0] for call in cursor.execute.call_args_list))

    def test_admin_marking_is_repeatable_for_the_same_participant(self):
        context, cursor = self.connection([(42,), (42,)])
        with patch.object(service, 'get_connection', return_value=context):
            service.mark_research_admin('existing-install')
            service.mark_research_admin('existing-install')
        self.assertEqual(context.__exit__.call_count, 2)
        for call in cursor.execute.call_args_list:
            self.assertIn('SET IsResearchAdmin = 1', call.args[0])
            self.assertEqual(call.args[1:], ('existing-install',))

    def test_old_profile_request_does_not_change_group(self):
        context, cursor = self.connection([(42,)])
        with patch.object(service, 'get_connection', return_value=context), patch.object(
            service, '_load_progress', return_value={'training_mode': 'audio'}
        ):
            service.update_participant_profile('install', phone='0500000000')
        self.assertFalse(any('SET Condition' in call.args[0] for call in cursor.execute.call_args_list))


if __name__ == '__main__':
    unittest.main()
