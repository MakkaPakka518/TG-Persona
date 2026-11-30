"""出口 IP：节点增删改、当前选中与 Telethon 代理参数（纯逻辑，无网络）。"""
import json
import unittest

from test_backend import load_backend


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def _save(self, nodes, active=""):
        self.b['set_setting']('proxy_nodes', json.dumps(nodes, ensure_ascii=False))
        self.b['set_setting']('proxy_active', active)

    def test_default_is_direct(self):
        self.assertEqual(self.b['proxy_nodes'](), [])
        self.assertIsNone(self.b['proxy_active_node']())
        self.assertIsNone(self.b['tg_proxy']())
        self.assertIn('本机 IP', self.b['proxy_label']())

    def test_node_list_roundtrip_and_type_fallback(self):
        self._save([{'id': 'n1', 'name': '香港', 'type': 'socks5', 'host': '1.2.3.4', 'port': '1080'},
                    {'id': 'n2', 'name': '美国', 'type': 'weird', 'host': 'proxy.example.com', 'port': 9050}])
        nodes = self.b['proxy_nodes']()
        self.assertEqual([n['id'] for n in nodes], ['n1', 'n2'])
        self.assertEqual(nodes[1]['type'], 'socks5')
        self.assertEqual(nodes[1]['port'], 9050)

    def test_bad_port_or_missing_port_is_dropped(self):
        self._save([{'id': 'n1', 'host': '1.2.3.4', 'port': '99999'},
                    {'id': 'n2', 'host': '1.2.3.4'},
                    {'id': 'n3', 'host': '1.2.3.4', 'port': '1080'}])
        self.assertEqual([n['id'] for n in self.b['proxy_nodes']()], ['n3'])

    def test_active_node_drives_telethon_proxy(self):
        self._save([{'id': 'n1', 'name': 'HK', 'type': 'socks5', 'host': '1.2.3.4', 'port': '1080',
                     'user': 'u', 'pass': 'p'}], active='n1')
        node = self.b['proxy_active_node']()
        self.assertEqual(node['id'], 'n1')
        proxy = self.b['tg_proxy']()
        self.assertEqual(proxy['proxy_type'], 'socks5')
        self.assertEqual(proxy['addr'], '1.2.3.4')
        self.assertEqual(proxy['port'], 1080)
        self.assertEqual(proxy['username'], 'u')
        self.assertEqual(proxy['password'], 'p')
        self.assertIn('HK', self.b['proxy_label']())

    def test_active_empty_means_local_ip(self):
        self._save([{'id': 'n1', 'host': '1.2.3.4', 'port': '1080'}], active='')
        self.assertIsNone(self.b['proxy_active_node']())
        self.assertIsNone(self.b['tg_proxy']())

    def test_missing_active_id_falls_back_to_direct(self):
        self._save([{'id': 'n1', 'host': '1.2.3.4', 'port': '1080'}], active='deleted')
        self.assertIsNone(self.b['proxy_active_node']())
        self.assertIsNone(self.b['tg_proxy']())

    def test_node_without_auth_has_no_credentials(self):
        self._save([{'id': 'n1', 'host': '1.2.3.4', 'port': '1080'}], active='n1')
        proxy = self.b['tg_proxy']()
        self.assertNotIn('username', proxy)

    def test_clean_node_validates_and_keeps_password(self):
        previous = {'id': 'n1', 'pass': 'old-secret'}
        node = self.b['_clean_proxy_node']({'id': 'n1', 'name': 'HK', 'type': 'http', 'host': '1.2.3.4',
                                            'port': '8080', 'user': 'u', 'pass': ''}, previous)
        self.assertEqual(node['pass'], 'old-secret')  # 留空沿用旧密码
        self.assertEqual(node['type'], 'http')
        with self.assertRaises(Exception):
            self.b['_clean_proxy_node']({'host': '1.2.3.4', 'port': '70000'})
        with self.assertRaises(Exception):
            self.b['_clean_proxy_node']({'host': 'has space', 'port': '1080'})
        with self.assertRaises(Exception):
            self.b['_clean_proxy_node']({'host': '1.2.3.4', 'port': '1080', 'type': 'ftp'})

    def test_proxy_url_builder(self):
        node = {'type': 'socks5', 'host': '1.2.3.4', 'port': 1080, 'user': 'u', 'pass': 'p@ss'}
        self.assertEqual(self.b['proxy_url'](node), 'socks5://u:p%40ss@1.2.3.4:1080')


if __name__ == '__main__':
    unittest.main()
