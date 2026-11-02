"""Offline regression with synthetic identities, messages, and server fixtures."""
import threading
import time
import unittest
from unittest import mock
import rcon_client
import world_status
from tests import test_round37_1029 as r37
from tests import test_reply_guards as guards
s = guards.s

MIXED = ('FixturePlayerC has the following entity data: [-123.58d, 64.87d, 456.20d]\n'
         'There are 6 of a max of 20 players online: Alice, FixturePlayerC, FixturePlayerD')


class RconTests(unittest.TestCase):
    def test_a_stray_position_line_is_dropped(self):
        self.assertEqual('There are 6 of a max of 20 players online: Alice, FixturePlayerC, FixturePlayerD',
                         rcon_client.clean_output('list', MIXED))
        self.assertEqual(MIXED, rcon_client.clean_output('data get entity FixturePlayerC Pos', MIXED))
        self.assertEqual('Set the time to 1000', rcon_client.clean_output('time set day', 'Set the time to 1000'))

    def test_commands_to_one_server_never_overlap(self):
        running, overlaps = [0], []
        guard = threading.Lock()

        def slow(self, command):
            with guard:
                running[0] += 1
                overlaps.append(running[0])
            time.sleep(0.05)
            with guard:
                running[0] -= 1
            return MIXED
        clients = [rcon_client.RconClient('192.0.2.1', 25575, 'x') for _ in range(4)]
        with mock.patch.object(rcon_client.RconClient, '_exec', slow):
            results = []
            threads = [threading.Thread(target=lambda c=c: results.append(c.exec('list'))) for c in clients]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual([1, 1, 1, 1], overlaps)
        self.assertTrue(all(not r.startswith('FixturePlayerC has') for r in results))


class WrapUpTests(guards.OfflineCase):
    SERVER = {'id': 'legacy', 'prefix': '[怀旧]'}

    @staticmethod
    def tool_reply(name, args):
        import json
        return {'choices': [{'message': {'content': '', 'tool_calls': [
            {'id': 'c1', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}}],
            'usage': {}}

    def run_turn(self, wrap_up, replies):
        payloads = []
        clock = [1000.0]

        def post(payload, **kwargs):
            payloads.append(dict(payload))
            return replies.pop(0)

        def execute(*args, **kwargs):
            # Simulate tool latency without relying on the platform clock's resolution.
            clock[0] += 2.0
            return 'TPS 18.6，MSPT 54 ms'

        with mock.patch.object(s, 'WRAP_UP_SECONDS', wrap_up), \
                mock.patch.object(s.time, 'monotonic', side_effect=lambda: clock[0]), \
                mock.patch.object(s, '_text_post', side_effect=post), \
                mock.patch.object(s, 'execute_tool', side_effect=execute):
            answer, _usage, used = s.run_agent('服务器现在卡吗', 'u', True, 'g', selected_server=self.SERVER,
                                               explicit_server=True)
        return answer, payloads

    def test_a_long_read_only_turn_answers_from_what_it_has(self):
        answer, payloads = self.run_turn(1, [self.tool_reply('server_world', {'topic': 'lag'}),
                                             guards.model_reply('现在 TPS 18.6，有一点掉刻')])
        self.assertEqual('现在 TPS 18.6，有一点掉刻', answer)
        self.assertEqual(2, len(payloads))
        self.assertEqual('none', payloads[-1].get('tool_choice'))

    def test_a_quick_turn_is_left_alone(self):
        answer, payloads = self.run_turn(600, [self.tool_reply('server_world', {'topic': 'lag'}),
                                               self.tool_reply('server_trends', {'window': '6h'}),
                                               guards.model_reply('现在 TPS 18.6')])
        self.assertEqual('现在 TPS 18.6', answer)
        self.assertEqual(3, len(payloads))
        self.assertNotEqual('none', payloads[-1].get('tool_choice'))



BEFORE = ('Block Entities by Type\n 1. dysoncubeproject:multiblock_structure 1280\n 2. minecraft:sculk_sensor 1279\n'
          ' 3. create:fluid_tank 907\n 4. enderio:conduit 842\n')
AFTER = ('Block Entities by Type\n 1. minecraft:sculk_sensor 4022\n 2. dysoncubeproject:multiblock_structure 1280\n'
         ' 3. minecraft:sculk_catalyst 1011\n 4. enderio:conduit 917\n')


class BlockChangeTests(unittest.TestCase):
    """10-29 21:35 -> 22:36: sculk sensors 1279 -> 4022 and 1011 sculk catalysts appeared."""

    def test_the_jump_is_named(self):
        previous = world_status.block_counts(world_status.parse_statistics(BEFORE), now=1793281000)
        line = world_status.block_changes(world_status.parse_statistics(AFTER), previous, now=1793284600)
        self.assertEqual('比上次提醒（21:36）多：minecraft:sculk_sensor 1279→4022、'
                         'minecraft:sculk_catalyst 1011（上次不在前列）', line)
        self.assertEqual('', world_status.block_changes(world_status.parse_statistics(BEFORE), previous,
                                                        now=1793284600))
        self.assertEqual('', world_status.block_changes(world_status.parse_statistics(AFTER), previous,
                                                        now=1793281000 + 13 * 3600))   # too old to compare
        self.assertEqual('', world_status.block_changes(world_status.parse_statistics(AFTER), None))

    def test_the_second_alert_carries_the_change(self):
        harness = r37.SustainedWatchTests('test_the_monitor_sends_one_sustained_alert')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        monitor = harness.monitor
        monitor.LAG_ALERT_GROUPS = (2105,)
        monitor.LAG_ALERT_REPEAT = 0
        replies = {'statistics block-entities byType': BEFORE}
        rcon = mock.Mock(side_effect=lambda server, command: replies.get(command, ''))
        sent = []
        with mock.patch.object(monitor, 'query_server', rcon):
            for i in range(25):
                text = monitor._lag_watch(r37.sample(i, 12.0))
                if text:
                    sent.append(text)
                    replies['statistics block-entities byType'] = AFTER
        self.assertGreaterEqual(len(sent), 2)
        self.assertNotIn('比上次提醒', sent[0])
        self.assertIn('minecraft:sculk_sensor 1279→4022', sent[1])

if __name__ == '__main__':
    unittest.main()
