"""Bark 通知图标：按最近访问的公网域名生成绝对地址，不写死域名。"""
import asyncio
from types import SimpleNamespace
import unittest

from test_backend import load_backend


class BarkIconTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.b['_trusted_ip'] = lambda host: True

    def tearDown(self):
        self.b['conn'].close()

    def request(self, host='tg.example.com', scheme='http', forwarded_host='', forwarded_proto='',
                peer='127.0.0.1', path='/', origin='', referer='', cf_visitor=''):
        headers = {'host': host}
        if forwarded_host:
            headers['x-forwarded-host'] = forwarded_host
        if forwarded_proto:
            headers['x-forwarded-proto'] = forwarded_proto
        if origin:
            headers['origin'] = origin
        if referer:
            headers['referer'] = referer
        if cf_visitor:
            headers['cf-visitor'] = cf_visitor
        return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer),
                               scope={'scheme': scheme}, url=SimpleNamespace(path=path))

    def test_host_normalization_accepts_domains_and_ports(self):
        n = self.b['_normalize_public_host']
        for value, expected in (('tg.example.com', 'tg.example.com'),
                                ('TG.example.com:443', 'tg.example.com:443'),
                                ('1.2.3.4:8090', '1.2.3.4:8090'),
                                ('[2001:db8::1]:8443', '[2001:db8::1]:8443')):
            with self.subTest(value=value):
                self.assertEqual(n(value), expected)
        for bad in ('evil.com/path', 'user@host', 'host:99999', 'a b', '', '1.2.3.4.5'):
            with self.subTest(bad=bad):
                self.assertEqual(n(bad), '')

    def test_forwarded_headers_are_used_only_from_trusted_proxy(self):
        b = self.b
        self.assertEqual(b['_public_base_from_request'](self.request(forwarded_host='tg.example.com', forwarded_proto='https')),
                         'https://tg.example.com')
        self.b['_trusted_ip'] = lambda host: False
        self.assertEqual(b['_public_base_from_request'](self.request(peer='203.0.113.9', forwarded_host='evil.example', forwarded_proto='https')),
                         'http://tg.example.com')
        # 回环对端（本机反代 / cloudflared）即使没配 TRUSTED_PROXIES 也信任转发协议
        self.assertEqual(b['_public_base_from_request'](self.request(forwarded_proto='https')),
                         'https://tg.example.com')

    def test_origin_header_wins_over_rewritten_host(self):
        b = self.b
        # Cloudflare Tunnel 回源时 Host 可能是源站主机名，Origin 才是用户实际访问的域名
        req = self.request(host='luv.example.com:8090', origin='https://tg.example.com')
        self.assertEqual(b['_public_base_from_request'](req), 'https://tg.example.com')
        req = self.request(host='luv.example.com:8090', referer='https://tg.example.com/index.html')
        self.assertEqual(b['_public_base_from_request'](req), 'https://tg.example.com')
        # 非可信对端不采信 Origin
        b['_trusted_ip'] = lambda host: False
        req = self.request(peer='203.0.113.9', origin='https://evil.example')
        self.assertEqual(b['_public_base_from_request'](req), 'http://tg.example.com')

    def test_cf_visitor_scheme_marks_https(self):
        req = self.request(host='tg.example.com', cf_visitor='{"scheme":"https"}')
        self.assertEqual(self.b['_public_base_from_request'](req), 'https://tg.example.com')

    def test_http_request_cannot_downgrade_recorded_https(self):
        b = self.b
        b['set_setting']('panel_public_base', 'https://tg.example.com')
        b['remember_public_base'](self.request(host='luv.example.com:8090'))
        self.assertEqual(b['get_setting']('panel_public_base'), 'https://tg.example.com')

    def test_private_host_is_ignored(self):
        self.assertEqual(self.b['_public_base_from_request'](self.request(host='192.168.1.8:8090')), '')
        self.assertEqual(self.b['_public_base_from_request'](self.request(host='127.0.0.1:8090')), '')
        self.assertEqual(self.b['_public_base_from_request'](self.request(host='[::1]:8090')), '')

    def test_ipv6_public_host_and_mapped_loopback_proxy(self):
        b = self.b
        # 双栈监听下 IPv4 回环也可能是 ::ffff:127.0.0.1，应继续信任本机反代头。
        req = self.request(host='[2606:4700:4700::1111]:8090', peer='::ffff:127.0.0.1')
        self.assertEqual(b['_public_base_from_request'](req), 'http://[2606:4700:4700::1111]:8090')
        req = self.request(host='worker.internal:8090', peer='::ffff:127.0.0.1',
                           forwarded_host='[2606:4700:4700::1111]', forwarded_proto='https')
        self.assertEqual(b['_public_base_from_request'](req), 'https://[2606:4700:4700::1111]')

    async def test_remember_base_and_bark_icon(self):
        b = self.b
        req = self.request(forwarded_host='tg.example.com', forwarded_proto='https')
        b['remember_public_base'](req)
        self.assertEqual(b['get_setting']('panel_public_base'), 'https://tg.example.com')
        self.assertEqual(b['bark_icon_url'](), 'https://tg.example.com/icon-192.png')

    def test_send_notify_source_passes_icon_param(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8')
        block = source[source.index('async def _send_bark_notify'):source.index('async def _send_tg_notify')]
        self.assertIn('icon = bark_icon_url()', block)
        self.assertIn('payload["icon"] = icon', block)
        self.assertIn('json=payload', block)
        self.assertNotIn('quote(text)', block)


if __name__ == '__main__':
    unittest.main()
