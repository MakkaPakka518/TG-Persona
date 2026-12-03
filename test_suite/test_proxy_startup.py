"""更新重启时先拉起 Pro 内核，再恢复 TG 会话，避免客户端被固化成直连。"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_backend import load_backend


class ProxyStartupTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def tearDown(self):
        self.b['conn'].close()

    def test_starts_kernel_when_active_node_is_pro(self):
        calls = []
        statuses = [{'running': False}, {'running': True, 'ports': [{'id': 'pro:1', 'port': 10801}]}]
        with patch.dict(self.b, {
            'proxy_pro_nodes': lambda: [{'id': 'pro:1'}],
            'proxy_active_id': lambda: 'pro:1',
            'proxy_pro_kernel': lambda: 'xray',
            'proxy_label': lambda: 'Pro 节点',
        }), patch.object(self.b['proxy_kernel'], 'kernel_status', side_effect=statuses), \
             patch.object(self.b['proxy_kernel'], 'detect_kernels', return_value={'xray': True}), \
             patch.object(self.b['proxy_kernel'], 'apply_nodes', return_value={'running': True}):
            self.b['proxy_pro_apply'] = lambda force=False: (calls.append(force), {'running': True})[1]
            with patch('socket.create_connection') as connect:
                self.assertTrue(self.b['_startup_proxy_kernel']())
                connect.assert_called_once_with(('127.0.0.1', 10801), timeout=0.5)
        self.assertEqual(calls, [True])

    def test_skips_when_active_node_is_not_pro(self):
        with patch.dict(self.b, {
            'proxy_pro_nodes': lambda: [{'id': 'pro:1'}],
            'proxy_active_id': lambda: 'node-1',
            'proxy_per_account_on': lambda: False,
        }), patch.object(self.b['proxy_kernel'], 'apply_nodes') as apply:
            self.assertFalse(self.b['_startup_proxy_kernel']())
            apply.assert_not_called()

    def test_skips_when_no_pro_nodes(self):
        with patch.dict(self.b, {'proxy_pro_nodes': lambda: []}), \
             patch.object(self.b['proxy_kernel'], 'apply_nodes') as apply:
            self.assertFalse(self.b['_startup_proxy_kernel']())
            apply.assert_not_called()

    def test_startup_calls_kernel_before_restoring_accounts(self):
        source = (Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8')
        kernel = source.index('run_in_executor(None, _startup_proxy_kernel)')
        restore = source.index('await asyncio.gather(*(restore(runtime)')
        self.assertLess(kernel, restore)


class ProxyRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    def tearDown(self):
        self.b['conn'].close()

    async def test_reconnects_direct_client_when_proxy_is_ready(self):
        client = SimpleNamespace(_proxy=None, disconnect=AsyncMock())
        runtime = SimpleNamespace(id='a', client=client, tg_state={'phase': 'ready'})
        ensure = AsyncMock()
        with patch.dict(self.b, {'get_runtime': lambda: runtime,
                                 'tg_proxy': lambda _id=None: {'proxy_type': 'socks5', 'addr': '127.0.0.1', 'port': 10801},
                                 'ensure_client': ensure}):
            await self.b['_health_check_once']()
        client.disconnect.assert_awaited_once()
        ensure.assert_awaited_once()
        self.assertIsNone(runtime.client)

    async def test_keeps_client_that_already_uses_proxy(self):
        client = SimpleNamespace(_proxy={'proxy_type': 'socks5'}, disconnect=AsyncMock())
        runtime = SimpleNamespace(id='a', client=client, tg_state={'phase': 'ready'})
        ensure = AsyncMock()
        with patch.dict(self.b, {'get_runtime': lambda: runtime,
                                 'tg_proxy': lambda _id=None: {'proxy_type': 'socks5'},
                                 'ensure_client': ensure}):
            await self.b['_health_check_once']()
        client.disconnect.assert_not_awaited()
        ensure.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
