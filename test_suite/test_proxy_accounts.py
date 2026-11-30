"""按账号分配出口：开关、映射、失效回退（纯逻辑，无网络）。"""
import json
import unittest

from test_backend import load_backend


class PerAccountProxyTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()
        self.b['set_setting']('proxy_nodes', json.dumps([
            {'id': 'hk', 'name': '香港', 'type': 'socks5', 'host': '1.1.1.1', 'port': 1080},
            {'id': 'us', 'name': '美国', 'type': 'http', 'host': '2.2.2.2', 'port': 8080},
        ], ensure_ascii=False))
        self.b['set_setting']('proxy_active', 'hk')

    def _per(self, enabled, mapping):
        self.b['set_setting']('proxy_per_account', '1' if enabled else '0')
        self.b['set_setting']('proxy_account_nodes', json.dumps(mapping, ensure_ascii=False))

    def test_off_by_default_keeps_global(self):
        self._per(False, {'a1': 'us'})
        self.assertFalse(self.b['proxy_per_account_on']())
        self.assertEqual(self.b['proxy_for_account']('a1')['id'], 'hk')
        self.assertEqual(self.b['tg_proxy']('a1')['addr'], '1.1.1.1')

    def test_enabled_routes_each_account(self):
        self._per(True, {'a1': 'us', 'a2': 'hk'})
        self.assertTrue(self.b['proxy_per_account_on']())
        self.assertEqual(self.b['proxy_for_account']('a1')['id'], 'us')
        self.assertEqual(self.b['tg_proxy']('a1')['proxy_type'], 'http')
        self.assertEqual(self.b['proxy_for_account']('a2')['id'], 'hk')
        self.assertEqual(self.b['proxy_for_account']('a3')['id'], 'hk')  # 未分配跟随全局

    def test_multiple_accounts_can_share_one_node(self):
        self._per(True, {'a1': 'us', 'a2': 'us'})
        self.assertEqual(self.b['proxy_for_account']('a1')['port'], 8080)
        self.assertEqual(self.b['proxy_for_account']('a2')['port'], 8080)

    def test_turning_off_keeps_mapping_but_ignores_it(self):
        self._per(True, {'a1': 'us'})
        self._per(False, {'a1': 'us'})
        self.assertEqual(self.b['proxy_account_nodes']().get('a1'), 'us')
        self.assertEqual(self.b['proxy_for_account']('a1')['id'], 'hk')

    def test_deleted_node_falls_back_to_global(self):
        self._per(True, {'a1': 'gone'})
        self.assertEqual(self.b['proxy_for_account']('a1')['id'], 'hk')

    def test_pro_node_maps_to_local_socks(self):
        self.b['proxy_pro_nodes'] = lambda: [{'id': 'p1', 'name': 'JP', 'local_port': 23001,
                                             'link': 'vless://x', 'protocol': 'vless',
                                             'host': 'jp.example.com', 'port': 443}]
        self.b['proxy_pro_running'] = lambda: True
        self._per(True, {'a1': 'pro:p1'})
        node = self.b['proxy_for_account']('a1')
        self.assertEqual(node['host'], '127.0.0.1')
        self.assertEqual(node['port'], 23001)
        self.assertEqual(self.b['tg_proxy']('a1')['port'], 23001)

    def test_pro_node_ignored_when_kernel_down(self):
        self.b['proxy_pro_nodes'] = lambda: [{'id': 'p1', 'name': 'JP', 'local_port': 23001}]
        self.b['proxy_pro_running'] = lambda: False
        self._per(True, {'a1': 'pro:p1'})
        self.assertEqual(self.b['proxy_for_account']('a1')['id'], 'hk')

    def test_global_caller_without_account_id_stays_global(self):
        self._per(True, {'a1': 'us'})
        self.assertEqual(self.b['tg_proxy']()['addr'], '1.1.1.1')
