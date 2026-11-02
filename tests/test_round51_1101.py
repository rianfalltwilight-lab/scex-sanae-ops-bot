"""Offline regression with synthetic identities, messages, and server fixtures."""
import unittest
from unittest import mock

from tests import test_qq_interact_1027 as qq_tests
from tests.test_fusion_integration import bridge, s
import legacy_mslx_control as control

GID, SLE, LOLI, ADMIN = qq_tests.GID, qq_tests.SLE, qq_tests.LOLI, qq_tests.ADMIN
PACKAGE = '2002'
ROLES = dict(qq_tests.ROLES, **{PACKAGE: 'member'})


class BotAdminMuteTests(qq_tests.Base):
    def bot_admins(self, *uids):
        qq = self.make(roles=ROLES, members=[row for row in qq_tests.MEMBERS if str(row['user_id']) != ADMIN]
                       + [{'user_id': int(PACKAGE), 'card': 'FixtureAdmin'}])
        qq.bot_admin = lambda uid: uid in uids
        return qq

    def test_a_bot_admin_without_a_qq_title_can_order_a_mute(self):
        qq = self.bot_admins(PACKAGE)
        self.assertEqual('已禁言 自称群主的成员（QQ 2904）29 分钟。',
                         qq.run('group_mute', {'target': '29', 'minutes': 29}, GID, PACKAGE))
        self.assertEqual([('mute', GID, LOLI, 29 * 60)], self.qq.calls)
        row = self.audit_rows()[0]
        self.assertEqual(('mute', PACKAGE, 'bot-admin'), (row['action'], row['requester'], row['via']))

    def test_qq_admins_are_not_marked_and_members_still_refused(self):
        qq = self.bot_admins(PACKAGE)
        qq.run('group_mute', {'target': SLE}, GID, qq_tests.OWNER)
        self.assertNotIn('via', self.audit_rows()[0])
        self.assertEqual('拒绝：只有群主、管理员和机器人管理员能让我禁言群友。',
                         qq.run('group_mute', {'target': LOLI}, GID, SLE))
        self.assertEqual(1, len(self.qq.calls))

    def test_the_other_limits_stay(self):
        qq = self.bot_admins(PACKAGE)
        self.assertEqual('FixtureOwner 是群主或管理员，禁言不了。',
                         qq.run('group_mute', {'target': qq_tests.OWNER}, GID, PACKAGE))
        not_admin = self.make(roles=dict(ROLES, **{qq_tests.BOT: 'member'}))
        not_admin.bot_admin = lambda uid: uid == PACKAGE
        self.assertEqual('这个群里我不是管理员，禁言群友不了。', not_admin.run('group_mute', {'target': LOLI}, GID, PACKAGE))

    def test_recall_and_essence_still_need_a_qq_title(self):
        qq = self.bot_admins(PACKAGE)
        self.assertEqual('拒绝：只有群主和管理员能让我撤回消息。',
                         qq.run('recall_message', {}, GID, PACKAGE, turn={'reply_id': '555'}))

    def test_a_bot_admin_sees_who_is_muted(self):
        qq = self.bot_admins(PACKAGE)
        rows = [{'uin': LOLI, 'cardName': '自称群主的成员', 'shutUpTime': self.now[0] + 600}]
        with mock.patch.object(self.qq, 'call', return_value=rows):
            self.assertIn('本群现在有 1 人被禁言', qq.group_info(GID, 'muted', None, requester=PACKAGE))
            self.assertIn('别人的禁言情况只给', qq.group_info(GID, 'muted', None, requester=SLE))

    def test_the_bridge_uses_qq_admins_json(self):
        with mock.patch.object(bridge, 'OWNERS', {'111'}), mock.patch.object(bridge, 'ADMINS', {PACKAGE}):
            self.assertTrue(bridge.QQ_INTERACT.bot_admin(PACKAGE))
            self.assertTrue(bridge.QQ_INTERACT.bot_admin(111))
            self.assertFalse(bridge.QQ_INTERACT.bot_admin(SLE))

    def test_her_instructions_say_so(self):
        self.assertIn('群主、管理员和机器人管理员', s.GROUP_MUTE['function']['description'])


class RepeatedPictureAskTests(unittest.TestCase):
    def test_the_judge_rule(self):
        rules = s.FUN_MUTE_JUDGE_SYSTEM
        self.assertIn('又接着要，也算 adult（反复索要），180', rules)
        self.assertIn('同一个人第一次点名要某类人物或角色的图', rules)


class RestartReasonTests(unittest.TestCase):
    def test_both_paths_failing_is_named(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            audit = Path(temp) / 'fleet-actions.jsonl'
            audit.write_text('', encoding='utf-8')
            audit.write_text(json.dumps({'action': 'stop', 'success': False, 'result':
                'Legacy console failed (无法连接到远程服务器); RCON fallback failed (Timed out connecting to RCON).'},
                ensure_ascii=False) + '\n', encoding='utf-8')
            self.assertEqual('停服阶段出错：连不上 Mac 上的 MSLX 控制台，改用 RCON 也没成功，停服前的公告和存档命令没发出去，所以没有停服',
                             control.failure_reason(0, audit))


if __name__ == '__main__':
    unittest.main()
