"""CF 验证签到（小程序 + Turnstile）：配置与载荷的纯逻辑，不联网、不起浏览器。"""
import json
import unittest

import cf_signin
from test_backend import load_backend


class CfConfigTests(unittest.TestCase):
    def test_defaults_fill_missing_fields(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertEqual(row['bot'], '@Levildebot')
        self.assertEqual(row['start_cmd'], '/start')
        self.assertEqual(row['btn_kw'], '签到')
        self.assertEqual(row['confirm'], '立即签到')
        self.assertIn('签到成功', row['success_kw'])
        self.assertEqual(row['name'], 'Levildebot')
        self.assertEqual(len(row['id']), 10)

    def test_bot_username_normalized_and_validated(self):
        self.assertEqual(cf_signin.normalize_target({'bot': 'Levildebot'})['bot'], '@Levildebot')
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '  '})
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '@ab'})
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '@lev ildebot'})

    def test_blank_button_texts_fall_back_to_defaults(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'btn_kw': '  ', 'confirm': ''})
        self.assertEqual(row['btn_kw'], '签到')
        self.assertEqual(row['confirm'], '立即签到')

    def test_existing_id_is_kept(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'}, existing_id='abc123')
        self.assertEqual(row['id'], 'abc123')

    def test_load_targets_drops_garbage(self):
        blob = json.dumps([
            {'id': 'a1', 'name': '好', 'bot': '@goodbot'},
            {'id': 'a2', 'bot': 'bad name'},
            'not-a-dict',
            {'id': 'a3', 'bot': '@anotherbot'},
        ], ensure_ascii=False)
        rows = cf_signin.load_targets(blob)
        self.assertEqual([row['id'] for row in rows], ['a1', 'a3'])
        self.assertEqual(cf_signin.load_targets('{oops'), [])
        self.assertEqual(cf_signin.load_targets(None), [])

    def test_load_targets_caps_count(self):
        rows = [{'id': 'x%d' % i, 'bot': '@bot%d' % i} for i in range(cf_signin.MAX_TARGETS + 5)]
        self.assertEqual(len(cf_signin.load_targets(json.dumps(rows))), cf_signin.MAX_TARGETS)

    def test_upsert_replaces_or_appends(self):
        first = cf_signin.normalize_target({'bot': '@onebot'}, existing_id='id1')
        second = cf_signin.normalize_target({'bot': '@twobot'}, existing_id='id2')
        rows = cf_signin.upsert_target([first], second)
        self.assertEqual([row['id'] for row in rows], ['id1', 'id2'])
        renamed = dict(first, name='改过')
        rows = cf_signin.upsert_target(rows, renamed)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['name'] for row in rows if row['id'] == 'id1'], ['改过'])

    def test_upsert_respects_max(self):
        rows = [cf_signin.normalize_target({'bot': '@bot%d' % i}, existing_id='x%d' % i)
                for i in range(cf_signin.MAX_TARGETS)]
        extra = cf_signin.normalize_target({'bot': '@extra'}, existing_id='new')
        with self.assertRaises(ValueError):
            cf_signin.upsert_target(rows, extra)

    def test_drop_target(self):
        rows = [{'id': 'a', 'bot': '@a'}, {'id': 'b', 'bot': '@b'}]
        self.assertEqual([row['id'] for row in cf_signin.drop_target(rows, 'a')], ['b'])
        self.assertEqual(len(rows), 2)  # 不改原列表

    def test_split_accepts_chinese_and_pipe(self):
        self.assertEqual(cf_signin._split('签到成功,今日已签到|已签到'), ['签到成功', '今日已签到', '已签到'])
        self.assertEqual(cf_signin._split('  '), [])

    def test_proxy_mapping(self):
        self.assertIsNone(cf_signin._proxy_of(None))
        node = cf_signin._proxy_of({'type': 'socks5', 'host': '127.0.0.1', 'port': 23001})
        self.assertEqual(node, {'server': 'socks5://127.0.0.1:23001'})
        node = cf_signin._proxy_of({'type': 'http', 'host': '1.2.3.4', 'port': 8080,
                                    'user': 'u', 'pass': 'p'})
        self.assertEqual(node['server'], 'http://1.2.3.4:8080')
        self.assertEqual((node['username'], node['password']), ('u', 'p'))

    def test_preset_is_levilde(self):
        preset = cf_signin.PRESETS[0]
        self.assertEqual(preset['target']['bot'], '@Levildebot')
        self.assertEqual(preset['target']['confirm'], '立即签到')
        self.assertTrue(cf_signin.normalize_target(preset['target'])['id'])

    def test_env_status_shape(self):
        env = cf_signin.env_status()
        self.assertEqual(set(env), {'chromium', 'playwright', 'xvfb'})
        self.assertIsInstance(env['playwright'], bool)
        self.assertIsInstance(env['xvfb'], bool)


class CfPayloadTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def test_store_and_payload(self):
        self.b['set_setting']('cf_targets', '[]')
        self.b['set_setting']('cf_last', '{}')
        row = cf_signin.normalize_target({'name': 'Levilde', 'bot': '@Levildebot'}, existing_id='t1')
        self.b['_cf_store']([row])
        payload = self.b['_cf_payload']()
        self.assertEqual([item['id'] for item in payload['targets']], ['t1'])
        self.assertIn('env', payload)
        self.assertIn('presets', payload)
        self.assertFalse(payload['busy'])

    def test_payload_maps_shot_names_to_urls(self):
        self.b['set_setting']('cf_targets', '[]')
        self.b['set_setting']('cf_last', json.dumps({
            't1': {'ts': 1764540000, 'ok': True, 'text': '签到成功', 'shots': ['cf-20261130-005012-1-open.png']}
        }))
        payload = self.b['_cf_payload']()
        self.assertEqual(payload['last']['t1']['shot_urls'],
                         ['/api/cf/shot/cf-20261130-005012-1-open.png'])

    def test_broken_last_json_does_not_crash(self):
        self.b['set_setting']('cf_last', 'not json')
        self.assertEqual(self.b['_cf_last'](), {})


if __name__ == '__main__':
    unittest.main()
