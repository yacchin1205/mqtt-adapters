import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mqttadapters import hue, opeco


class OpecoTests(unittest.TestCase):
    def test_pending_request_receives_answer_in_status_and_survives_restart(self):
        mcp = mock.Mock()
        mcp.call.side_effect = [
            {'session_id': 'session', 'device_group_count': 1},
            {'request_id': 'request', 'choices': [{'id': 'yes', 'label': '対応した'},
                                                    {'id': 'no', 'label': 'キャンセル'}]},
            {'responses': [{'type': 'dismiss', 'requestId': 'request'},
                           {'type': 'response', 'requestId': 'other', 'optionId': 'yes'},
                           {'type': 'response', 'requestId': 'request', 'optionId': 'yes'}]},
            {'session_id': 'session', 'device_group_count': 1},
            {'closed': True},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'requests.json'
            session = opeco.Session(mcp, 'Home', path)
            session.connect()
            event = {'kind': 'registration', 'bridge': 'bridge', 'attempt': 'attempt',
                     'message': 'Press button'}
            self.assertIsNone(session.handle(event)['choice'])
            self.assertIsNone(session.handle(event)['choice'])
            session.handle({'kind': 'status', 'message': 'Nature Remo started'})
            session = opeco.Session(mcp, 'Home', path)
            session.connect()
            self.assertEqual(session.handle(event)['choice'], '対応した')
            session.handle({'kind': 'clear', 'bridge': 'bridge'})
            self.assertFalse(session.pending)
            self.assertEqual([call.args[0] for call in mcp.call.call_args_list],
                             ['session_create', 'request', 'status', 'session_create', 'request_close'])

    def test_unpaired_session_does_not_send_events(self):
        mcp = mock.Mock()
        mcp.call.return_value = {'session_id': 'session', 'device_group_count': 0}
        session = opeco.Session(mcp, 'Home')
        session.connect()
        self.assertFalse(session.handle({'kind': 'status', 'message': 'started'})['ready'])
        mcp.call.assert_called_once_with('session_create', title='Home')

    def test_hue_retries_registration_after_user_confirmation(self):
        device = mock.Mock(udn='uuid:bridge')
        notifier = mock.Mock()
        notifier.wait_registration.return_value = True
        bridge = hue.HueBridge(mock.Mock(), device, opeco=notifier)
        registered = mock.Mock()
        registered.connect.side_effect = bridge.inactivate
        with mock.patch.object(hue, 'Bridge', side_effect=[
                hue.PhueRegistrationException(101, 'link button not pressed'), registered]) as factory:
            bridge.run()
        self.assertEqual(factory.call_count, 2)
        notifier.wait_registration.assert_called_once()
        notifier.clear.assert_called_once_with('uuid:bridge')

    def test_registration_cancel_does_not_retry(self):
        notifier = mock.Mock()
        notifier.wait_registration.return_value = False
        bridge = hue.HueBridge(mock.Mock(), mock.Mock(udn='uuid:bridge'), opeco=notifier)
        with mock.patch.object(hue, 'Bridge', side_effect=hue.PhueRegistrationException(101, 'link button')) as factory:
            bridge.run()
        factory.assert_called_once()
        notifier.clear.assert_not_called()


if __name__ == '__main__':
    unittest.main()
