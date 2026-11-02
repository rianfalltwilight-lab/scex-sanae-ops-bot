"""Quoted log files must belong to the current QQ group before being selected."""
import unittest
from unittest import mock

from tests.test_fusion_integration import FusionCase, bridge


class LogFileScopeTests(FusionCase):
    FILE = {'type': 'file', 'data': {'file': 'crash-fixture.txt',
                                    'file_id': '/fixture-log', 'file_size': '120'}}

    def quoted(self, **fields):
        return dict(message=[self.FILE], user_id=10003, sender={'card': 'FixtureMember'},
                    time=1700000000, **fields)

    def select(self, quoted):
        event = self.event(f'[CQ:reply,id=700][CQ:at,qq={bridge.SANAE_QQ}] 看看这份日志')
        with mock.patch.object(bridge._LOG_ACTIONS, 'call', return_value=quoted) as call:
            row = bridge._log_file_request(event, event['raw_message'], 1001, '10001', True)
        call.assert_called_once_with('get_msg', {'message_id': 700})
        return row

    def test_current_group_file_is_selected_for_integer_or_string_group_id(self):
        for group_id in (1001, '1001'):
            with self.subTest(group_id=group_id):
                row = self.select(self.quoted(message_type='group', group_id=group_id))
                self.assertEqual('/fixture-log', row['file_id'])
                self.assertEqual('700', row['message_id'])

    def test_other_group_file_is_not_selected(self):
        self.assertIsNone(self.select(self.quoted(message_type='group', group_id=2002)))

    def test_file_with_no_verified_group_is_not_selected(self):
        self.assertIsNone(self.select(self.quoted(message_type='group')))

    def test_private_message_file_is_not_selected(self):
        self.assertIsNone(self.select(self.quoted(message_type='private')))
        self.assertIsNone(self.select(self.quoted(message_type='private', group_id=1001)))


if __name__ == '__main__':
    unittest.main()
