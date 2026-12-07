"""Pro 出口：链接解析、配置生成、端口分配与「当前出口」映射（纯逻辑，不装内核）。"""
import asyncio
import base64
import json
import unittest

from app import proxy_kernel as px
from test_backend import load_backend


VLESS = ("vless://11111111-2222-3333-4444-555555555555@jp.example.com:443"
         "?encryption=none&security=reality&sni=www.cloudflare.com&fp=chrome&pbk=PUBKEY&sid=ab12"
         "&type=tcp&flow=xtls-rprx-vision#%E6%97%A5%E6%9C%AC")
VMESS_JSON = {"v": "2", "ps": "美国 VMess", "add": "us.example.com", "port": "8443",
              "id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "aid": "0", "scy": "auto",
              "net": "ws", "type": "none", "host": "us.example.com", "path": "/ws",
              "tls": "tls", "sni": "us.example.com"}
VMESS = "vmess://" + base64.b64encode(json.dumps(VMESS_JSON).encode()).decode()


class ParseTests(unittest.TestCase):
    def test_parse_vless_with_reality(self):
        node = px.parse_link(VLESS)
        self.assertEqual(node["protocol"], "vless")
        self.assertEqual(node["host"], "jp.example.com")
        self.assertEqual(node["port"], 443)
        self.assertEqual(node["security"], "reality")
        self.assertEqual(node["pbk"], "PUBKEY")
        self.assertEqual(node["flow"], "xtls-rprx-vision")
        self.assertIn("日本", node["name"])

    def test_parse_vmess(self):
        node = px.parse_link(VMESS)
        self.assertEqual(node["protocol"], "vmess")
        self.assertEqual(node["host"], "us.example.com")
        self.assertEqual(node["port"], 8443)
        self.assertEqual(node["network"], "ws")
        self.assertEqual(node["security"], "tls")

    def test_rejects_unknown_scheme(self):
        for link in ("", "ss://abc", "trojan://y:443", "vless://", "ssr://abc", "foo://bar"):
            with self.assertRaises(ValueError):
                px.parse_link(link)

    def test_parse_trojan(self):
        node = px.parse_link("trojan://pw%40x@tj.example.com:8443?sni=tj.example.com&type=ws&path=%2Ftr#TROJAN%20A")
        self.assertEqual(node["protocol"], "trojan")
        self.assertEqual(node["password"], "pw@x")
        self.assertEqual(node["port"], 8443)
        self.assertEqual(node["security"], "tls")
        self.assertEqual(node["network"], "ws")
        self.assertEqual(node["ws_path"], "/tr")
        self.assertIn("TROJAN", node["name"])

    def test_parse_ss_sip002_and_legacy(self):
        sip = px.parse_link("ss://YWVzLTEyOC1nY206cHcx@1.2.3.4:8388#SS%20A")
        self.assertEqual(sip["protocol"], "ss")
        self.assertEqual(sip["cipher"], "aes-128-gcm")
        self.assertEqual(sip["password"], "pw1")
        self.assertEqual(sip["port"], 8388)
        raw = base64.urlsafe_b64encode(b"chacha20-ietf-poly1305:pw2@5.6.7.8:8389").decode().rstrip("=")
        legacy = px.parse_link("ss://" + raw + "#SS%20B")
        self.assertEqual((legacy["host"], legacy["port"]), ("5.6.7.8", 8389))
        self.assertEqual(legacy["cipher"], "chacha20-ietf-poly1305")

    def test_parse_hysteria_family(self):
        hy2 = px.parse_link("hysteria2://token@hy.example.com:443?sni=hy.example.com&obfs=salamander&obfs-password=ob#HY2")
        self.assertEqual(hy2["protocol"], "hysteria2")
        self.assertEqual(hy2["password"], "token")
        self.assertEqual(hy2["obfs"], "salamander")
        hy1 = px.parse_link("hysteria://hy1.example.com:443?auth=a1&peer=hy1.example.com&upmbps=30&downmbps=60#HY1")
        self.assertEqual(hy1["protocol"], "hysteria")
        self.assertEqual(hy1["password"], "a1")
        self.assertEqual(hy1["up_mbps"], 30)

    def test_parse_tuic(self):
        node = px.parse_link("tuic://uuid-1:pw@tu.example.com:443?sni=tu.example.com&congestion_control=bbr#TUIC")
        self.assertEqual(node["protocol"], "tuic")
        self.assertEqual(node["uuid"], "uuid-1")
        self.assertEqual(node["password"], "pw")
        self.assertEqual(node["congestion_control"], "bbr")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.nodes = [dict(px.parse_link(VLESS), id="p1", local_port=20001),
                      dict(px.parse_link(VMESS), id="p2", local_port=20002)]

    def test_xray_config_maps_each_inbound_to_its_outbound(self):
        cfg = px.build_xray_config(self.nodes)
        self.assertEqual([i["port"] for i in cfg["inbounds"]], [20001, 20002])
        self.assertTrue(all(i["listen"] == "127.0.0.1" for i in cfg["inbounds"]))
        tags = [o["tag"] for o in cfg["outbounds"]]
        self.assertIn("out-p1", tags)
        self.assertIn("out-p2", tags)
        rules = {r["inboundTag"][0]: r["outboundTag"] for r in cfg["routing"]["rules"]}
        self.assertEqual(rules["in-p1"], "out-p1")
        self.assertEqual(rules["in-p2"], "out-p2")
        vless = next(o for o in cfg["outbounds"] if o["tag"] == "out-p1")
        self.assertEqual(vless["streamSettings"]["security"], "reality")
        self.assertEqual(vless["streamSettings"]["realitySettings"]["publicKey"], "PUBKEY")
        vmess = next(o for o in cfg["outbounds"] if o["tag"] == "out-p2")
        self.assertEqual(vmess["streamSettings"]["network"], "ws")
        self.assertEqual(vmess["streamSettings"]["wsSettings"]["path"], "/ws")
        self.assertEqual(vmess["streamSettings"]["tlsSettings"]["serverName"], "us.example.com")

    def test_singbox_config_has_socks_inbounds_and_route(self):
        cfg = px.build_singbox_config(self.nodes)
        self.assertEqual([i["listen_port"] for i in cfg["inbounds"]], [20001, 20002])
        self.assertTrue(all(i["type"] == "socks" for i in cfg["inbounds"]))
        outs = {o["tag"]: o for o in cfg["outbounds"]}
        self.assertEqual(outs["out-p1"]["type"], "vless")
        self.assertEqual(outs["out-p1"]["flow"], "xtls-rprx-vision")
        self.assertEqual(outs["out-p1"]["tls"]["reality"]["public_key"], "PUBKEY")
        self.assertEqual(outs["out-p2"]["transport"]["path"], "/ws")
        rules = {r["inbound"][0]: r["outbound"] for r in cfg["route"]["rules"]}
        self.assertEqual(rules["in-p2"], "out-p2")


class PortTests(unittest.TestCase):
    def setUp(self):
        self._orig = px._port_free
        px._port_free = lambda port: port % 10 != 0  # 末位 0 的端口当作“被占用”

    def tearDown(self):
        px._port_free = self._orig

    def test_ports_unique_in_range_and_stable(self):
        class Rng:
            def __init__(self): self.seq = iter([20010, 20010, 20005, 20001])
            def randint(self, a, b): return next(self.seq)
        nodes = [{"id": "a"}, {"id": "b"}]
        px.allocate_ports(nodes, rng=Rng())
        ports = [n["local_port"] for n in nodes]
        self.assertEqual(ports, [20005, 20001])
        self.assertEqual(len(set(ports)), 2)
        self.assertTrue(all(px.PORT_MIN <= p <= px.PORT_MAX for p in ports))
        self.assertNotIn(20010, ports)  # 被占用要跳过
        # 已有合法端口再次分配时保持不变
        again = px.allocate_ports([{"id": "a", "local_port": ports[0]}, {"id": "b", "local_port": ports[1]}], rng=Rng())
        self.assertEqual([n["local_port"] for n in again], ports)


class MainIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()
        self.b['set_setting']('proxy_pro_nodes', json.dumps([
            {"id": "p1", "name": "日本", "link": VLESS, "local_port": 20011}], ensure_ascii=False))

    def test_pro_nodes_parsed(self):
        nodes = self.b['proxy_pro_nodes']()
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0]["protocol"], "vless")

    def test_pro_active_without_kernel_is_direct(self):
        self.b['set_setting']('proxy_active', 'pro:p1')
        self.assertIsNone(self.b['proxy_active_node']())
        self.assertIsNone(self.b['tg_proxy']())

    def test_pro_active_maps_to_local_socks(self):
        self.b['set_setting']('proxy_active', 'pro:p1')
        self.b['proxy_pro_running'] = lambda: True
        node = self.b['proxy_active_node']()
        self.assertEqual(node["host"], "127.0.0.1")
        self.assertEqual(node["port"], 20011)
        proxy = self.b['tg_proxy']()
        self.assertEqual(proxy["addr"], "127.0.0.1")
        self.assertEqual(proxy["type"] if "type" in proxy else proxy["proxy_type"], "socks5")

    def test_unknown_pro_active_falls_back_to_direct(self):
        self.b['set_setting']('proxy_active', 'pro:nope')
        self.b['proxy_pro_running'] = lambda: True
        self.assertIsNone(self.b['proxy_active_node']())

    def test_add_node_when_panel_omits_existing_link(self):
        """面板列表不返回 link，再保存时应按 id 从服务端补回，不能报「链接为空」。"""
        self.b['proxy_pro_apply'] = lambda *args, **kwargs: None
        result = asyncio.run(self.b['save_proxy_pro_nodes']({
            'nodes': [
                {'id': 'p1', 'name': '日本', 'link': '', 'local_port': 20011},
                {'id': '', 'name': '美国 VMess', 'link': VMESS, 'local_port': 0},
            ]}))
        self.assertEqual(len(result['nodes']), 2)
        raw = json.loads(self.b['get_setting']('proxy_pro_nodes'))
        self.assertEqual(raw[0]['link'], VLESS)
        self.assertEqual(raw[1]['link'], VMESS)


if __name__ == '__main__':
    unittest.main()


class KernalRuntimeTests(unittest.TestCase):
    """用假内核脚本验证「生成配置 → 起进程 → 停进程」的流程，不下载任何东西。"""

    def setUp(self):
        import os, tempfile, stat
        from pathlib import Path
        self.tmp = Path(tempfile.mkdtemp())
        bin_path = px._paths(self.tmp, "xray")["bin"]
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        bin_path.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "version" ]; then echo "Xray 1.8.24"; exit 0; fi\n'
            'if [ "$1" = "run" ]; then echo started; sleep 30; fi\n', encoding="utf-8")
        bin_path.chmod(0o755)
        self.base = self.tmp
        self.addCleanup(px.stop_kernel)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_detect_own_kernel(self):
        found = px.detect_kernels(self.base)
        self.assertIn("xray", found)
        self.assertEqual(found["xray"]["version"], "1.8.24")
        self.assertTrue(found["xray"]["own"])

    def test_apply_writes_config_and_starts(self):
        node = dict(px.parse_link(VLESS), id="p1", local_port=21001)
        status = px.apply_nodes(self.base, "xray", [node])
        self.assertTrue(status["running"])
        conf = px._paths(self.base, "xray")["conf"]
        self.assertTrue(conf.is_file())
        cfg = json.loads(conf.read_text(encoding="utf-8"))
        self.assertEqual(cfg["inbounds"][0]["port"], 21001)
        # 二次应用同样内容不应重启
        pid = status["pid"]
        again = px.apply_nodes(self.base, "xray", [node])
        self.assertEqual(again["pid"], pid)
        px.stop_kernel()
        self.assertFalse(px.kernel_status(self.base, detail=False)["running"])

    def test_empty_nodes_stops_kernel(self):
        node = dict(px.parse_link(VLESS), id="p1", local_port=21002)
        self.assertTrue(px.apply_nodes(self.base, "xray", [node])["running"])
        self.assertFalse(px.apply_nodes(self.base, "xray", [])["running"])


class SubscriptionTests(unittest.TestCase):
    def test_ua_presets(self):
        self.assertIn("clash.meta", px.ua_for("clash-meta"))
        self.assertEqual(px.ua_for("shadowrocket"), "Shadowrocket/2.2.20")
        self.assertEqual(px.ua_for("custom", "MyUA/1.0"), "MyUA/1.0")
        self.assertTrue(px.ua_for("nope"))  # 未知预设回落默认

    def test_base64_link_list(self):
        body = base64.b64encode((VLESS + "\n" + VMESS + "\n").encode()).decode()
        nodes = px.parse_subscription_text(body)
        self.assertEqual([n["protocol"] for n in nodes], ["vless", "vmess"])
        self.assertTrue(all(n["supported"] for n in nodes))
        self.assertTrue(all("local_port" not in n for n in nodes))  # 候选不占端口

    def test_plain_list_marks_unsupported(self):
        body = "vless://" + "a" * 8 + "-1111-2222-3333-" + "b" * 12 + "@h.example.com:443?encryption=none&security=tls#A\n" \
               "trojan://pw@t.example.com:443?sni=t.example.com#T\nss://YWVzLTEyOC1nY206cHc@1.2.3.4:8388#S\n" \
               "ssr://c2VydmVyOjgzODg6b3JpZ2luOmFlcy0yNTYtY2ZiOnBsYWluOmNHRnpjdw\n" \
               "hysteria2://tok@hy.example.com:443#H\n"
        nodes = px.parse_subscription_text(body)
        self.assertEqual(len(nodes), 5)
        self.assertEqual([n["supported"] for n in nodes], [True, True, True, False, True])
        self.assertEqual(nodes[1]["protocol"], "trojan")
        self.assertEqual(nodes[3]["protocol"], "ssr")
        self.assertIn("移除", nodes[3]["note"])
        self.assertEqual(nodes[4]["kernels"], ["sing-box"])

    def test_protocol_matrix(self):
        self.assertEqual(px.protocol_kernels("hysteria2"), ["sing-box"])
        self.assertEqual(px.protocol_kernels("trojan"), ["xray", "sing-box"])
        self.assertEqual(px.protocol_kernels("ssr"), [])
        self.assertTrue(px.protocol_supported("ss", "xray"))
        self.assertFalse(px.protocol_supported("hysteria2", "xray"))

    def test_clash_yaml(self):
        text = """
proxies:
  - name: 日本 WS
    type: vless
    server: jp.example.com
    port: 443
    uuid: 11111111-2222-3333-4444-555555555555
    network: ws
    tls: true
    servername: jp.example.com
    ws-opts:
      path: /ray
      headers:
        Host: jp.example.com
  - name: 美国 VM
    type: vmess
    server: us.example.com
    port: 8443
    uuid: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee
    alterId: 0
    cipher: auto
    network: ws
    tls: true
    ws-opts:
      path: /ws
  - name: 备用 SS
    type: ss
    server: ss.example.com
    port: 8388
    cipher: aes-128-gcm
    password: pw
"""
        nodes = px.parse_clash_proxies(text)
        self.assertEqual([n["protocol"] for n in nodes], ["vless", "vmess", "ss"])
        self.assertTrue(all(n["supported"] for n in nodes))
        self.assertEqual(px.parse_link(nodes[2]["link"])["cipher"], "aes-128-gcm")
        parsed = px.parse_link(nodes[0]["link"])
        self.assertEqual(parsed["host"], "jp.example.com")
        self.assertEqual(parsed["network"], "ws")
        self.assertEqual(parsed["ws_path"], "/ray")
        self.assertEqual(parsed["security"], "tls")
        vm = px.parse_link(nodes[1]["link"])
        self.assertEqual(vm["host"], "us.example.com")
        self.assertEqual(vm["port"], 8443)

    def test_subscription_text_with_bom(self):
        nodes = px.parse_subscription_text("\ufeff" + VLESS)
        self.assertEqual(len(nodes), 1)


class MultiProtocolConfigTests(unittest.TestCase):
    LINKS = {
        "trojan": "trojan://pw@tj.example.com:443?sni=tj.example.com#TJ",
        "ss": "ss://YWVzLTEyOC1nY206cHc@1.2.3.4:8388#SS",
        "hysteria2": "hysteria2://tok@hy.example.com:443?sni=hy.example.com#H2",
        "hysteria": "hysteria://hy1.example.com:443?auth=a1&peer=hy1.example.com&upmbps=30&downmbps=60#H1",
        "tuic": "tuic://uuid-1:pw@tu.example.com:443?sni=tu.example.com#TU",
    }

    def _nodes(self, *protos):
        return [dict(px.parse_link(self.LINKS[p]), id="n_" + p, local_port=20100 + i)
                for i, p in enumerate(protos)]

    def test_xray_builds_trojan_and_ss(self):
        cfg = px.build_xray_config(self._nodes("trojan", "ss"))
        trojan = next(o for o in cfg["outbounds"] if o["tag"] == "out-n_trojan")
        self.assertEqual(trojan["protocol"], "trojan")
        self.assertEqual(trojan["settings"]["servers"][0]["password"], "pw")
        self.assertEqual(trojan["streamSettings"]["tlsSettings"]["serverName"], "tj.example.com")
        ss = next(o for o in cfg["outbounds"] if o["tag"] == "out-n_ss")
        self.assertEqual(ss["protocol"], "shadowsocks")
        self.assertEqual(ss["settings"]["servers"][0]["method"], "aes-128-gcm")

    def test_xray_refuses_hysteria(self):
        with self.assertRaises(ValueError):
            px.build_xray_config(self._nodes("hysteria2"))

    def test_singbox_builds_every_supported_protocol(self):
        cfg = px.build_singbox_config(self._nodes(*self.LINKS.keys()))
        by_tag = {o["tag"]: o for o in cfg["outbounds"]}
        self.assertEqual(by_tag["out-n_trojan"]["password"], "pw")
        self.assertEqual(by_tag["out-n_ss"]["type"], "shadowsocks")
        self.assertEqual(by_tag["out-n_ss"]["method"], "aes-128-gcm")
        self.assertEqual(by_tag["out-n_hysteria2"]["type"], "hysteria2")
        self.assertEqual(by_tag["out-n_hysteria2"]["password"], "tok")
        self.assertEqual(by_tag["out-n_hysteria"]["type"], "hysteria")
        self.assertEqual(by_tag["out-n_hysteria"]["auth_str"], "a1")
        self.assertEqual(by_tag["out-n_hysteria"]["up_mbps"], 30)
        self.assertEqual(by_tag["out-n_tuic"]["type"], "tuic")
        self.assertEqual(by_tag["out-n_tuic"]["uuid"], "uuid-1")
        self.assertEqual(by_tag["out-n_tuic"]["tls"]["alpn"], ["h3"])

    def test_nodes_for_flavor_drops_what_kernel_cannot_run(self):
        nodes = self._nodes("trojan", "hysteria2", "tuic")
        kept, skipped = px.nodes_for_flavor("xray", nodes)
        self.assertEqual([n["id"] for n in kept], ["n_trojan"])
        self.assertEqual(len(skipped), 2)
        kept2, skipped2 = px.nodes_for_flavor("sing-box", nodes)
        self.assertEqual(len(kept2), 3)
        self.assertEqual(skipped2, [])

    def test_clash_converts_trojan_ss_hysteria2_tuic(self):
        text = """
proxies:
  - {name: TJ, type: trojan, server: tj.example.com, port: 443, password: pw, sni: tj.example.com}
  - {name: SS, type: ss, server: 1.2.3.4, port: 8388, cipher: aes-128-gcm, password: pw}
  - {name: H2, type: hysteria2, server: hy.example.com, port: 443, password: tok, sni: hy.example.com}
  - {name: TU, type: tuic, server: tu.example.com, port: 443, uuid: u1, password: pw, sni: tu.example.com}
"""
        nodes = px.parse_clash_proxies(text)
        self.assertEqual([n["protocol"] for n in nodes], ["trojan", "ss", "hysteria2", "tuic"])
        self.assertTrue(all(n["supported"] for n in nodes))
        self.assertEqual(px.parse_link(nodes[0]["link"])["password"], "pw")
        self.assertEqual(px.parse_link(nodes[2]["link"])["protocol"], "hysteria2")
        self.assertEqual(px.parse_link(nodes[3]["link"])["uuid"], "u1")
