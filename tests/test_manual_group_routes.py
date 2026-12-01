import os
import unittest
from unittest.mock import patch

from flask import Flask
import experiment_routes as routes


class ResearchAdminRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(routes.experiment_bp, url_prefix='/data')
        self.client = app.test_client()

    def test_legacy_profile_request_cannot_change_assignment(self):
        with patch.object(routes, 'is_db_configured', return_value=True), patch.object(
            routes, 'update_participant_profile', return_value={'training_mode': 'audio'}
        ) as update:
            response = self.client.patch('/data/participants/me', json={
                'client_install_id': 'qa-install', 'training_mode': 'audio'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['training_mode'], 'audio')
        self.assertEqual(update.call_args.args, ('qa-install',))
        self.assertNotIn('training_mode', update.call_args.kwargs)

    def test_activation_requires_correct_password_and_committed_mark(self):
        with patch.object(routes, 'is_db_configured', return_value=True), patch.dict(
            os.environ, {'RESEARCH_ADMIN_PASSWORD': 'test-password'}
        ), patch.object(routes, 'mark_research_admin') as mark:
            url = '/data/research-admin/activate'
            payload = {'client_install_id': 'qa-install', 'password': 'incorrect'}
            self.assertEqual(self.client.post(url, json=payload).status_code, 401)
            mark.assert_not_called()
            payload['password'] = 'test-password'
            mark.side_effect = RuntimeError('commit failed')
            with self.assertLogs(routes.logger, level='ERROR'):
                self.assertEqual(self.client.post(url, json=payload).status_code, 500)
            mark.side_effect = None
            for _ in range(2):
                response = self.client.post(url, json=payload)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json, {'is_research_admin': True})
            self.assertEqual(mark.call_count, 3)
            self.assertTrue(all(call.args == ('qa-install',) for call in mark.call_args_list))
