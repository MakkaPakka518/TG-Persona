"""后端无网络回归：仅 AST 装载定义/安全常量，SQLite 仅 :memory:。
不 import main、不执行顶层 DATA/密码/Telethon 初始化、不读取环境或真实 data。
运行：python3 -m unittest discover -s test_suite -p 'test_backend.py' -v
"""
import ast
import difflib
import importlib
import importlib.util
from telethon.tl import functions as tl_functions, types as tl_types
import diagnostics
from app import ai_ops
import gzip
import asyncio
import base64
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager
from contextvars import ContextVar
import hashlib
import hmac
import itertools
import ipaddress
import io
import json
import logging
import math
import os
from pathlib import Path
from urllib.parse import quote
import random
import re
import secrets
import socket
import sqlite3
import struct
import threading
import time
from types import SimpleNamespace
from typing import Optional, List
import unittest
import tempfile
from unittest.mock import AsyncMock, Mock, patch
import uuid
import shutil
import zlib
from app import persona_store
from app import proxy_kernel
from app import persona_features
from app import emby_keepalive
from app import cf_signin
from app import cf_diag
from app import webdav_backup
from telethon.extensions import markdown as telethon_markdown
from app.account_runtime import AIRequestScheduler
from custom_workflow import (_has_extended_step, canonical_steps, canonical_trigger, group_matches, parse_steps,
                             parse_trigger, redact as redact_custom, render_template, search_pattern,
                             uses_credentials, uses_default_target, uses_trigger_context, validate_template)

SOURCE = Path(__file__).resolve().parents[1] / 'main.py'


class HTTPException(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


class Model:
    def __init__(self, **kwargs):
        self.model_fields_set = set(kwargs)
        for name in self.__annotations__:
            setattr(self, name, kwargs.get(name, getattr(type(self), name, None)))


class Response:
    def __init__(self, body, **kwargs):
        self.body, self.cookies = body, {}
        self.headers = kwargs.get('headers', {})
        self.media_type = kwargs.get('media_type')

    def set_cookie(self, name, value, **kwargs):
        self.cookies[name] = dict(value=value, **kwargs)


class RPCError(Exception):
    code = 400


class FloodWait(RPCError):
    def __init__(self, seconds):
        self.seconds = seconds


class Unauthorized(Exception):
    pass


def load_backend():
    # 只读源代码，绝不求值任何 BASE/DATA/conn/app/环境变量等顶层初始化。
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'), filename=str(SOURCE))
    safe_assignments = {'SESSION_TTL', 'CAPTCHA_TTL', 'AUTH_CACHE_MAX', 'CAPTCHA_CACHE_MAX',
                        'RL_WINDOW', 'RL_MAX', 'RL_BLOCK', 'CAPTCHA_AFTER', '_CAPTCHA_FONT', 'MAX_TEST_IMAGE', 'IMAGE_RECOGNIZE_MAX_TOKENS',
                        'CF_RETRY_GAP', 'CF_MAX_TRIES', 'CF_PREPARE_TIMEOUT', 'CF_RUN_TIMEOUT',
                        'CF_HARD_TIMEOUT', 'CF_QUEUE_WAIT', 'CF_QUEUE', 'CF_SHOT_RE',
                        '_AUTO_COLS', 'RETRY_BASE', 'GLOBAL_SETTING_KEYS', 'SETTING_KEYS', 'DEFAULTS', '_TZ_FALLBACK', '_failure_context', '_LOG_GROUPS',
                        'SIGNIN_MIN_RUN_BUDGET', 'SIGNIN_SKIP_DAY_DEFAULT_MIN', 'SIGNIN_SKIP_DAY_DEFAULT_MAX', 'SCRYPT_MAXMEM',
                        'AI_IDENTITY_GUARD', 'AI_FLOCK_CHAT_BOUNDARY', '_AI_FLOCK_TITLE_PROVOKE_RE', '_AI_FLOCK_TITLE_BAD_RE', '_AI_FLOCK_TITLE_SAFE_REPLIES', '_AI_FLOCK_TITLE_RECENT_BY_SCOPE', '_AI_IDENTITY_QUESTION_RE', '_AI_MODEL_IDENTITY_RE',
                        '_AI_MODEL_VERSION_RE', '_AI_SELF_IDENTITY_RE', '_AI_IDENTITY_SAFE_REPLIES', '_AI_IDENTITY_RECENT_BY_SCOPE',
                         'DEFAULT_SIGNIN_IMAGE_PROMPT', 'DEFAULT_MATH_IMAGE_PROMPT', 'DEFAULT_AI_FLOCK_PROMPT', 'DEFAULT_REGISTRATION_AI_FLOCK_PROMPT',
                         '_FLOCK_SKILL_DEFAULTS', 'AI_FLOCK_CONTEXT_MESSAGES', 'AI_FLOCK_MESSAGE_CHARS',
                         'AI_FLOCK_CONTEXT_CHARS', 'AI_FLOCK_SKILL_CHARS', 'AI_FLOCK_MAX_TOKENS',
                         'AI_FLOCK_BUDGET_RANGES', 'AI_FLOCK_LEARNING_MESSAGES',
                         'AI_FLOCK_LEARNING_MESSAGE_CHARS', 'AI_FLOCK_LEARNING_SKILL_CHARS',
                         'AI_FLOCK_LEARNING_MAX_TOKENS', 'AI_FLOCK_LEARNING_UNLIMITED_MAX_TOKENS',
                          'AI_FLOCK_LEARNING_RANGES', 'SKILL_MAX_BYTES', 'KNOWLEDGE_MAX_BYTES', 'AI_FLOCK_KNOWLEDGE_CHARS',
                          'AI_FLOCK_MEMORY_BLOCK_MAX_BYTES', 'AI_FLOCK_DISTILL_MAX_TOKENS', '_KNOWLEDGE_INTENT', 'AUTO_BACKUP_PREFIX', 'KNOWLEDGE_UPLOAD_PREFIX', 'FRIENDS_UPLOAD_PREFIX', 'KNOWLEDGE_UPLOAD_NAME', 'FRIENDS_UPLOAD_NAME', 'SKILL_STUDY_NAMES', 'AI_REASONING_EFFORTS', 'AI_CLIENT_PROFILES', 'AI_API_MODES', '_OWNER_AI_DEFAULTS',
                          'AI_FLOCK_PROVIDER_TIMEOUT', 'AI_FLOCK_TOTAL_TIMEOUT', 'AI_FLOCK_QUEUE_TIMEOUT', 'AI_FLOCK_PROVIDER_RETRY_AFTER', 'MIMIC_AUTO_STEP',
                          '_game_recent', '_game_last_answer', '_game_crowd_jobs', 'CROWD_NEED',
                          'MEMORY_ENTRY_MAX_CHARS', 'MEMORY_HARD_CAP_CHARS', 'MEMORY_POOL_MAX', 'SKILL_PINNED_BONUS',
                          'SKILL_FIXED_RATIO', 'SKILL_RECENT_MAX', 'SKILL_DETAIL_MAX', 'SKILL_SUMMARY_MAX',
                          'SKILL_FADING_MAX_COUNT', 'SKILL_FADING_IDLE_DAYS', 'STUDY_PER_GROUP_MAX', 'STUDY_TOTAL_MAX',
                          'TOPIC_STOP_TERMS', '_MEMORY_ID_PREFIX', '_MEMORY_STAGE_WEIGHT', '_button_ai_result',
                        '_CODE_USED_NOTICE_RE', '_CODE_MASK_CHARS', 'KNOWLEDGE_AUTO_MAX_BYTES', 'FRIENDS_MAX_BYTES',
                        'KNOWLEDGE_MAX_BYTES', 'SKILL_MAX_BYTES',
                        '_LE_REPEAT', '_LE_CATEGORY_WORDS', '_LE_NEUTRAL', '_LE_SIGNAL', '_LE_CHARS',
                        '_LE_REPLAY', '_LE_STATS', '_LE_SAMPLES', '_LE_FLUSH_AT', "PEOPLE_LINES", "PEOPLE_WHITE_LINES", "PEOPLE_BUDGET", "PEOPLE_SAMPLE_STEP", "_PEOPLE_RUNNING", "_PEOPLE_TRACE", "PEOPLE_PERSONA_SECTIONS", "PEOPLE_PERSONA_MAX_CHARS", "PEOPLE_MBTI_OK", "PEOPLE_ZODIAC_OK", "STUDY_LAYER_DETAIL_MAX", "STUDY_LAYER_SUMMARY_MAX", "STUDY_LAYER_MAX_WORK", "STUDY_LAYER_PAGE_MERGED", "RECALL_FLOOR", "RECALL_DUP_RATIO", "RECALL_STABLE_RATIO", "PEOPLE_PROFILE_PROMPT", "_POEM_PUNCT", "POEM_MASK_CHARS", "POEM_FILL_MASK_CHARS", "_poem_lines", "_poem_lock",
                        'MEMORY_STALE_DAYS', 'SENT_DEDUPE_SECONDS', 'BUBBLE_SPLIT_RATIO', '_TEMPLATE_FORMAT', '_TEMPLATE_VERSION', '_TEMPLATE_MAX_BYTES', '_TEMPLATE_ID_KEYS', '_TEMPLATE_JSON_KEYS', '_CREDENTIAL_TASK_TYPES', '_TEMPLATE_TASK_TYPES',
                        'BUBBLE_SPLIT_RATIO_AFTER_GRAB', 'BUBBLE_MAX_PARTS', 'WEB_SIGNIN_UA',
                        'CC_REGISTER_SITE', 'CC_CODE_RE', 'CC_CODE_SKIP_RE', 'CC_CODE_FRESH_RE',
                        'TEXT_CAPTCHA_PROMPT', 'TEXT_CAPTCHA_WORDS', 'TEXT_CAPTCHA_ACTION_WORDS',
                        '_REDPACKET_REPEAT_WORDS', '_REDPACKET_BLOCK_WORDS', '_REDPACKET_EXPIRED_WORDS',
                        '_REDPACKET_SUCCESS_WORDS', '_REDPACKET_HINT_WORDS', '_REDPACKET_RESULT_LABELS',
                        'EMOJI_SEQ_WORDS', '_EMOJI_CHAR_RE', '_EMOJI_SPLIT_RE', 'SESSION_PROBE_GRACE',
                        'FLOOD_GATE_MAX_WAIT', '_flood_gate', '_flood_gate_lock',
                        'NOTIFY_DIGEST_ITEMS', '_notify_digest_lock', 'AUTO_RESULT_ACTIONS',
                        'PROXY_TYPES', 'PROXY_MAX_NODES', 'DEPS_TABLE', '_SESSION_DEAD_ERRORS', '_SESSION_DUP_ERRORS', '_SESSION_ROTATE_ERRORS',
                        'GUARD_DEFAULT_BOT', 'GUARD_DEFAULT_BTN', 'GUARD_BUTTON_HINTS', 'GUARD_BUTTON_SKIP', '_SIGNIN_LOCAL_RECOGNITION_MODES', 'SESSION_BACKUP_DIR'}
    selected = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            node.decorator_list = []
            selected.append(node)
        elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) and t.id in safe_assignments for t in node.targets):
            selected.append(node)
    names = {name: globals()[name] for name in ('quote', 'ast', 'asyncio', 'base64', 'OrderedDict', 'datetime',
             'timezone', 'timedelta', 'hashlib', 'hmac', 'ipaddress', 'json', 'math', 'random', 're',
               'secrets', 'socket', 'sqlite3', 'struct', 'time', 'zlib', 'difflib', 'threading', 'gzip', 'itertools', 'ContextVar', 'importlib', 'tl_functions', 'tl_types', 'uuid', 'shutil', 'telethon_markdown', 'persona_store', 'proxy_kernel', 'persona_features', 'emby_keepalive', 'cf_signin', 'cf_diag', 'Path', 'diagnostics')}
    DATA = Path('/tmp/never-read-backend-fixture/data')
    names['DATA'] = DATA
    names.update(__file__=str(SOURCE), BaseModel=Model, Optional=Optional, List=List, Field=lambda default=None, **kw: default, Request=SimpleNamespace,
                  HTTPException=HTTPException, JSONResponse=Response, Response=Response, os=os, io=io,
                  log=Mock(), errors=SimpleNamespace(FloodWaitError=FloodWait, RPCError=RPCError,
                  AuthKeyUnregisteredError=Unauthorized), ZoneInfo=None,
                  SendReactionRequest=lambda **kw: SimpleNamespace(**kw),
                  ReactionEmoji=lambda **kw: SimpleNamespace(**kw),
                  _captcha=OrderedDict(), _login_fail=OrderedDict(), _auth_gc_at=0.0,
                  _ai_cfg={}, _ai_rr={}, _ai_usage_guard=threading.Lock(),
                  TRUSTED_PROXIES=(), BASE=SOURCE.parent, _auto_running={}, signin_plans={}, poll_last={}, auto_last_ts={},
                 _session_alerted=False, tg_state={'phase': 'ready', 'me': {'id': 1}, 'err': None},
                  _running={'paused': True}, client=SimpleNamespace(), notify_event=Mock(), send_notify=Mock())
    names.update(_has_extended_step=_has_extended_step, canonical_steps=canonical_steps, canonical_trigger=canonical_trigger,
                 group_matches=group_matches, parse_steps=parse_steps, parse_trigger=parse_trigger,
                 redact_custom=redact_custom, render_template=render_template, search_pattern=search_pattern,
                 uses_credentials=uses_credentials, uses_default_target=uses_default_target,
                 uses_trigger_context=uses_trigger_context,
                 validate_template=validate_template)
    aliases = {'db': 'conn', 'auto_tasks': '_auto_running', 'running': '_running',
               'session_alerted': '_session_alerted', 'cache': '_cache', 'dialog_cache': '_dialog_cache'}
    dict_fields = {'cache','dialog_cache','running','tg_state','hits_count','last_hit_ts','flock_buf',
                    'auto_last_ts','signin_plans','cf_runs','poll_last','auto_tasks','ai_flock_last','ai_flock_blocked','ai_knowledge_last','ai_flock_status','ai_flock_tests','ai_flock_provider_retry_at','ai_flock_frequency'}
    set_fields = {'tasks','ai_flock_busy_groups','generated_message_ids'}
    class RuntimeFixture:
        id = 'default'
        label = '测试默认账号'
        directory = Path('/tmp/never-read-backend-fixture')
        session_path = '/tmp/never-read-backend-fixture/tg'
        avatar_file = Path('/tmp/never-read-backend-fixture/avatar.jpg')
        skill_file = Path('/tmp/never-read-backend-fixture/skill.md')
        knowledge_file = Path('/tmp/never-read-backend-fixture/knowledge.md')
        study_file = Path('/tmp/never-read-backend-fixture/study.md')
        @property
        def ai_scheduler(self):
            if self._ai_scheduler is None:
                self._ai_scheduler = AIRequestScheduler()
            return self._ai_scheduler
        @property
        def ai_flock_lock(self):
            if self._ai_flock_lock is None:
                self._ai_flock_lock = asyncio.Lock()
            return self._ai_flock_lock
        @property
        def skill_lock(self):
            if self._skill_lock is None:
                self._skill_lock = asyncio.Lock()
            return self._skill_lock
        @property
        def knowledge_lock(self):
            if self._knowledge_lock is None:
                self._knowledge_lock = asyncio.Lock()
            return self._knowledge_lock
        @property
        def mimic_lock(self):
            if self._mimic_lock is None:
                self._mimic_lock = asyncio.Lock()
            return self._mimic_lock
        @property
        def ai_budget_lock(self):
            if self._ai_budget_lock is None:
                self._ai_budget_lock = asyncio.Lock()
            return self._ai_budget_lock
        def __getattr__(self, name):
            key = aliases.get(name, name)
            default = {} if name in dict_fields else set() if name in set_fields else False if name in ('handler_registered','session_alerted','closing','closed','stopping','ai_flock_busy','ai_learning_busy','ai_skill_upload_busy') else 0 if name in ('ai_flock_waiting','ai_learning_next_at') else '' if name=='tg_phone' else None
            return names.setdefault(key, default)
        def __setattr__(self, name, value):
            names[aliases.get(name, name)] = value
        def check_live(self):
            return None
        @asynccontextmanager
        async def lifecycle(self, **kwargs):
            yield self
        def spawn(self, coroutine):
            return asyncio.create_task(coroutine)
    class FixtureAccountError(Exception):
        def __init__(self, status, message):
            self.status=status
            super().__init__(message)
    runtime = RuntimeFixture()
    names.update(get_runtime=lambda:runtime, AccountError=FixtureAccountError, AIRequestScheduler=AIRequestScheduler,
                 diagnostics=diagnostics, ai_ops=ai_ops, webdav_backup=webdav_backup)
    code = compile(ast.fix_missing_locations(ast.Module(body=selected, type_ignores=[])), str(SOURCE), 'exec')
    # 禁止执行器读文件或创建真实数据库，即使未来代码引入意外初始化也立刻失败。
    with patch('builtins.open', side_effect=AssertionError('测试拒绝文件I/O')), \
         patch.object(sqlite3, 'connect', side_effect=AssertionError('测试拒绝真实SQLite连接')):
        exec(code, names)
    names['conn'] = sqlite3.connect(':memory:')
    names['conn'].row_factory = sqlite3.Row
    names['get_root_db'] = lambda: names['conn']
    names['db_init']()
    names['notify_event'], names['send_notify'] = Mock(), Mock()
    return names


def request(peer='198.51.100.1', scheme='http', **headers):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers, scope={'scheme': scheme}, cookies={})


def message(mid, text='', out=False, buttons=None, photo=None):
    return SimpleNamespace(id=mid, raw_text=text, out=out, photo=photo, media=None, buttons=buttons,
                           get_buttons=AsyncMock(return_value=buttons or []))


class BackendBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.now = datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)
        self.clock = patch.object(time, 'time', return_value=self.now.timestamp())
        self.clock_value = self.clock.start()
        self.b['now_local'] = lambda: datetime.fromtimestamp(time.time(), timezone.utc)
        self.b['client'] = SimpleNamespace(get_entity=AsyncMock(return_value='entity'),
            send_message=AsyncMock(return_value=message(100, out=True)), get_messages=AsyncMock(return_value=[]),
            download_media=AsyncMock(return_value=b'image'), is_user_authorized=AsyncMock(return_value=True),
            get_me=AsyncMock(return_value=SimpleNamespace(id=1, first_name='测试')))
        self.b['conn'].execute("INSERT INTO settings VALUES ('panel_pw_hash', ?)",
                               (self.b['hash_password']('test-password-123'),))
        self.b['conn'].commit()

    async def asyncTearDown(self):
        tasks = [t for t in self.b['_auto_running'].values() if t is not None and not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.b['conn'].close()
        self.clock.stop()

    def advance(self, seconds):
        self.clock_value.return_value += seconds

    async def create(self, **changes):
        values = dict(name='test', type='signin', target='@dummy', command='/sign', win_start='08:00', win_end='12:00')
        values.update(changes)
        result = await self.b['create_auto'](self.b['AutoIn'](**values))
        return result['id']

    def row(self, aid):
        return self.b['conn'].execute('SELECT * FROM automations WHERE id=?', (aid,)).fetchone()

    async def execute(self, aid, manual=False):
        self.assertTrue(self.b['_queue_auto'](aid, manual))
        task = self.b['_auto_running'][aid]
        await task

    async def test_sessions_strict_ttl_and_cleanup(self):
        token = self.b['create_session']('test', 'test')
        self.assertTrue(self.b['session_ok'](token))
        self.advance(self.b['SESSION_TTL'])
        self.assertFalse(self.b['session_ok'](token))
        self.assertEqual(self.b['conn'].execute('SELECT COUNT(*) FROM panel_sessions').fetchone()[0], 0)

    async def test_miniapp_failure_push_requires_both_switches(self):
        values = {'notify_on_fail': '1', 'notify_miniapp_fail': '1'}
        self.b['get_setting'] = lambda key, default=None: values.get(key, default)
        notify = Mock()
        self.b['notify_event'] = notify
        self.assertTrue(self.b['_notify_miniapp_failure']('示例站', '签到超时'))
        notify.assert_called_once_with('fail', 'MiniApp 签到 · 示例站', '签到超时')
        values['notify_on_fail'] = '0'
        notify.reset_mock()
        self.assertFalse(self.b['_notify_miniapp_failure']('示例站', '签到超时'))
        notify.assert_not_called()
        values.update(notify_on_fail='1', notify_miniapp_fail='0')
        self.assertFalse(self.b['_notify_miniapp_failure']('示例站', '签到超时'))
        notify.assert_not_called()

    async def test_sessions_reject_null_and_future(self):
        db = self.b['conn']
        db.executemany('INSERT INTO panel_sessions(token,created) VALUES (?,?)', [('null', None), ('future', int(time.time())+1)])
        db.commit()
        self.assertFalse(self.b['session_ok']('null'))
        self.assertFalse(self.b['session_ok']('future'))

    async def test_proxy_safe_default_and_trusted_chain(self):
        req = request(**{'x-forwarded-for': '192.0.2.99', 'x-forwarded-proto': 'https'})
        self.assertEqual(self.b['client_ip'](req), '198.51.100.1')
        self.assertFalse(self.b['request_https'](req))
        self.b['TRUSTED_PROXIES'] = (ipaddress.ip_network('127.0.0.1/32'), ipaddress.ip_network('10.0.0.0/8'))
        req = request('127.0.0.1', **{'x-forwarded-for': '192.0.2.99, 198.51.100.2, 10.0.0.2', 'x-forwarded-proto': 'https'})
        self.assertEqual(self.b['client_ip'](req), '198.51.100.2')
        self.assertTrue(self.b['request_https'](req))
        req.headers['x-forwarded-for'] = 'bogus, 10.0.0.2'
        self.assertEqual(self.b['client_ip'](req), '127.0.0.1')

    async def test_proxy_ipv6_chain_and_mapped_loopback(self):
        b = self.b
        b['TRUSTED_PROXIES'] = (
            ipaddress.ip_network('127.0.0.1/32'),
            ipaddress.ip_network('::1/128'),
            ipaddress.ip_network('10.0.0.0/8'),
            ipaddress.ip_network('2001:db8:1::/48'),
        )
        self.assertTrue(b['_trusted_ip']('::ffff:127.0.0.1'))
        self.assertTrue(b['_trusted_ip']('::1'))
        self.assertTrue(b['_trusted_ip']('::ffff:10.1.2.3'))
        self.assertTrue(b['_is_loopback_ip']('::ffff:127.0.0.1'))
        self.assertFalse(b['_is_loopback_ip']('::ffff:203.0.113.5'))

        # 双栈监听时 IPv4 对端可能以 IPv4-mapped 形式出现；混合 IPv4/IPv6 多层代理应回溯到最近不可信跳点。
        req = request('::ffff:127.0.0.1', **{
            'x-forwarded-for': '2001:db8::99, 198.51.100.2, 10.0.0.2',
            'x-forwarded-proto': 'https',
        })
        self.assertEqual(b['client_ip'](req), '198.51.100.2')
        self.assertTrue(b['request_https'](req))

        req = request('::1', **{
            'x-forwarded-for': '[2001:db8::10]:443, 2001:db8:1::2',
            'x-forwarded-proto': 'https',
        })
        self.assertEqual(b['client_ip'](req), '2001:db8::10')
        self.assertTrue(b['request_https'](req))

        req = request('::ffff:203.0.113.5', **{'x-forwarded-for': '10.0.0.2'})
        self.assertEqual(b['client_ip'](req), '203.0.113.5')

    async def test_default_listener_is_dual_stack_or_ipv4_fallback(self):
        sock, bind_host = self.b['_create_listen_socket'](0)
        try:
            self.assertIn(bind_host, ('::', '0.0.0.0'))
            port = sock.getsockname()[1]
            if sock.family == getattr(socket, 'AF_INET6', object()):
                self.assertEqual(sock.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY), 0)
            sock.listen(1)
            conn = socket.create_connection(('127.0.0.1', port), timeout=2)
            conn.close()
        finally:
            sock.close()
        local_sock, local_host = self.b['_create_listen_socket'](0, '127.0.0.1')
        try:
            self.assertEqual(local_host, '127.0.0.1')
            self.assertEqual(local_sock.family, socket.AF_INET)
        finally:
            local_sock.close()

    async def test_cookie_https_and_http(self):
        for scheme in ('http', 'https'):
            response = Response({})
            self.b['set_panel_cookie'](response, 'dummy', request(scheme=scheme))
            cookie = response.cookies['panel_token']
            self.assertEqual(cookie['secure'], scheme == 'https')
            self.assertTrue(cookie['httponly'])
            self.assertEqual(cookie['samesite'], 'lax')

    async def test_captcha_png_no_text_once_and_exact_ttl(self):
        result = await self.b['panel_captcha'](request())
        self.assertEqual(set(result), {'image', 'required'})
        png = base64.b64decode(result['image'].split(',')[1])
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertNotIn(b'tEXt', png)
        self.assertNotIn(b'iTXt', png)
        answer = self.b['_captcha']['198.51.100.1'][0]
        self.assertTrue(self.b['check_captcha']('198.51.100.1', answer.lower()))
        self.assertFalse(self.b['check_captcha']('198.51.100.1', answer))
        self.advance(2)
        self.b['gen_captcha']('198.51.100.1')
        answer = self.b['_captcha']['198.51.100.1'][0]
        self.advance(180)
        self.assertFalse(self.b['check_captcha']('198.51.100.1', answer))

    async def test_captcha_wrong_answer_consumes_and_refresh_rate(self):
        self.b['gen_captcha']('test')
        with self.assertRaises(HTTPException) as cm:
            self.b['gen_captcha']('test')
        self.assertEqual(cm.exception.status_code, 429)
        self.assertFalse(self.b['check_captcha']('test', 'WRONG'))
        self.assertNotIn('test', self.b['_captcha'])

    async def test_auth_caches_bounded_and_expire(self):
        self.b['AUTH_CACHE_MAX'] = 3
        for ip in ('a', 'b', 'c'):
            self.b['rl_fail'](ip)
        with self.assertRaises(HTTPException):
            self.b['rl_fail']('d')
        self.assertEqual(len(self.b['_login_fail']), 3)
        self.advance(601)
        self.b['rl_fail']('d')
        self.assertLessEqual(len(self.b['_login_fail']), 3)
        self.b['CAPTCHA_CACHE_MAX'] = 1
        self.b['gen_captcha']('d')
        with self.assertRaises(HTTPException):
            self.b['gen_captcha']('e')
        self.assertEqual(len(self.b['_captcha']), 1)

    async def test_password_change_requires_correct_original(self):
        for body in ({'password': 'new-password-456'}, {'password': 'new-password-456', 'old': 'wrong'}):
            with self.assertRaises(HTTPException) as cm:
                await self.b['change_panel_password'](body, request())
            self.assertEqual(cm.exception.status_code, 403)
        old_token = self.b['create_session']('dummy', 'dummy')
        response = await self.b['change_panel_password']({'password': 'new-password-456', 'old': 'test-password-123'}, request(scheme='https'))
        self.assertTrue(self.b['verify_password']('new-password-456'))
        self.assertFalse(self.b['session_ok'](old_token))
        self.assertTrue(response.cookies['panel_token']['secure'])

    async def test_resolve_numeric_id_and_preserve_links(self):
        for value, expected in (('-100123', -100123), ('123', 123), ('@dummy', '@dummy'), ('https://t.me/dummy', 'https://t.me/dummy')):
            await self.b['resolve_entity'](value)
            self.b['client'].get_entity.assert_awaited_with(expected)

    async def test_health_temporary_failure_not_session_revoked(self):
        self.b['SESSION_PROBE_GRACE'] = 0
        async def probe(client):
            return 'transient', 'TimeoutError', {'error': 'TimeoutError', 'message': 'slow'}
        self.b['_session_probe'] = probe
        await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'ready')
        self.assertIsNotNone(self.b['tg_state']['health_error'])
        self.b['send_notify'].assert_not_called()

    async def test_health_rpc_error_not_cached_as_revoked(self):
        self.b['SESSION_PROBE_GRACE'] = 0
        # 回归 Telethon is_user_authorized 把任意 RPCError 缓存成 False 的误判。
        async def probe(client):
            return 'transient', 'RPCError', {'error': 'RPCError', 'message': 'gateway'}
        self.b['_session_probe'] = probe
        await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'ready')
        self.assertEqual(self.b['send_notify'].call_count, 0)
        async def recover(client):
            return 'ok', SimpleNamespace(id=1), {'user_id': 1}
        self.b['_session_probe'] = recover
        await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'ready')
        self.assertEqual(self.b['session_fail_streak'], 0)

    async def test_health_explicit_unauthorized_error_rechecks_and_recovers(self):
        self.b['SESSION_PROBE_GRACE'] = 0
        # 漏报优先级低于误报：要连续 3 次确认失效才推送，前两次只记复核中。
        async def dead(client):
            return 'dead', 'AuthKeyUnregisteredError', {'error': 'AuthKeyUnregisteredError'}
        self.b['_session_probe'] = dead
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            for strike in (1, 2):
                await self.b['_health_check_once']()
                self.assertEqual(self.b['tg_state']['phase'], 'ready')
                self.assertIn('（%d/3，' % strike, self.b['tg_state']['health_error'])
            self.assertEqual(self.b['send_notify'].call_count, 0)
            await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'error')
        self.assertEqual(self.b['send_notify'].call_count, 1)
        async def alive(client):
            return 'ok', SimpleNamespace(id=1), {'user_id': 1}
        self.b['_session_probe'] = alive
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'ready')
        self.assertIsNone(self.b['tg_state']['err'])
        self.assertFalse(self.b['_session_alerted'])

    async def test_health_known_revoked_exception_vs_rpc_failure(self):
        self.b['SESSION_PROBE_GRACE'] = 0
        async def dead(client):
            return 'dead', 'AuthKeyUnregisteredError', {'error': 'AuthKeyUnregisteredError'}
        self.b['_session_probe'] = dead
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            for _ in range(3):
                await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'error')
        async def broken(client):
            return 'transient', 'RuntimeError', {'error': 'RuntimeError', 'message': 'network'}
        self.b['_session_probe'] = broken
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.b['_health_check_once']()
        self.assertEqual(self.b['send_notify'].call_count, 1)

    async def test_health_alert_is_deduped_within_six_hours(self):
        self.b['SESSION_PROBE_GRACE'] = 0
        async def dead(client):
            return 'dead', 'AuthKeyUnregisteredError', {'error': 'AuthKeyUnregisteredError'}
        self.b['_session_probe'] = dead
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            for _ in range(3):
                await self.b['_health_check_once']()
        self.assertEqual(self.b['send_notify'].call_count, 1)
        # 面板重新登录会清掉运行态标记，但 6 小时内不允许再推同一条提醒。
        self.b['_session_alerted'] = False
        self.b['session_fail_streak'] = 0
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            for _ in range(3):
                await self.b['_health_check_once']()
        self.assertEqual(self.b['send_notify'].call_count, 1)
        self.assertEqual(self.b['tg_state']['phase'], 'error')

    async def test_health_does_not_overwrite_logout_during_check(self):
        self.b['SESSION_PROBE_GRACE'] = 0
        async def probe(client):
            self.b['client'] = None
            self.b['tg_state']['phase'] = 'idle'
            return 'dead', 'AuthKeyUnregisteredError', {'error': 'AuthKeyUnregisteredError'}
        self.b['_session_probe'] = probe
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.b['_health_check_once']()
        self.assertEqual(self.b['tg_state']['phase'], 'idle')
        self.b['send_notify'].assert_not_called()

    async def test_new_keepalive_waits_interval_without_fake_success(self):
        aid = await self.create(type='keepalive', reply_text='hello', poll_interval=86400)
        a = self.row(aid)
        self.assertEqual(a['last_at'], '')
        self.assertEqual(a['last_attempt'], 0)
        self.assertEqual(a['next_run_at'], int(time.time()) + 86400)
        self.b['_keepalive_tick']()
        self.assertNotIn(aid, self.b['_auto_running'])

    async def test_keepalive_failure_short_retry_then_success_interval(self):
        aid = await self.create(type='keepalive', reply_text='hello', poll_interval=86400)
        self.b['run_keepalive'] = AsyncMock(return_value=False)
        await self.execute(aid, manual=True)
        a = self.row(aid)
        self.assertEqual(a['last_at'], '')
        self.assertEqual(a['last_attempt'], int(time.time()))
        self.assertEqual(a['next_run_at'], int(time.time())+60)
        self.assertEqual(a['retry_count'], 1)
        self.b['_keepalive_tick']()
        self.assertNotIn(aid, self.b['_auto_running'])
        self.advance(60)
        self.b['run_keepalive'].return_value = True
        self.b['_keepalive_tick']()
        await self.b['_auto_running'][aid]
        a = self.row(aid)
        self.assertEqual(a['last_at'], str(int(time.time())))
        self.assertEqual(a['next_run_at'], int(time.time())+86400)
        self.assertEqual(a['retry_count'], 0)

    async def test_keepalive_retry_exhaustion_waits_full_interval(self):
        aid = await self.create(type='keepalive', reply_text='hello', poll_interval=86400, retries=1)
        self.b['run_keepalive'] = AsyncMock(return_value=False)
        await self.execute(aid, True)
        self.advance(60)
        await self.execute(aid)
        self.assertEqual(self.row(aid)['retry_count'], 2)
        self.assertEqual(self.row(aid)['next_run_at'], int(time.time())+86400)
        self.b['_keepalive_tick']()
        self.assertNotIn(aid, self.b['_auto_running'])

    async def test_signin_only_success_marks_today_and_failure_capped(self):
        aid = await self.create(retries=1)
        self.b['signin_plans'][(aid, '2026-10-30')] = 480
        self.b['run_signin'] = AsyncMock(return_value=False)
        await self.execute(aid)
        self.assertEqual(self.row(aid)['last_at'], '')
        self.advance(60)
        self.b['_signin_tick']()
        await self.b['_auto_running'][aid]
        self.assertEqual(self.row(aid)['retry_count'], 2)
        self.advance(120)
        self.b['_signin_tick']()
        self.assertNotIn(aid, self.b['_auto_running'])
        self.b['run_signin'].return_value = True
        await self.execute(aid, manual=True)
        self.assertEqual(self.row(aid)['last_at'], '2026-10-30')
        listed = await self.b['list_autos']()
        self.assertTrue(listed['autos'][0]['signed_today'])
        self.advance(86400)
        self.assertFalse((await self.b['list_autos']())['autos'][0]['signed_today'])

    async def test_signin_never_starts_at_or_after_window_end(self):
        aid = await self.create(win_end='09:00')
        self.b['signin_plans'][(aid, '2026-10-30')] = 480
        self.b['_signin_tick']()
        self.assertNotIn(aid, self.b['_auto_running'])
        self.advance(60)
        self.b['_signin_tick']()
        self.assertNotIn(aid, self.b['_auto_running'])

    async def test_signin_crossing_window_end_still_finishes_with_min_budget(self):
        # 00:57 这类窗口末尾：旧逻辑按剩余秒数截断，直接判 unconfirmed；现在给最小预算跑完
        aid = await self.create(win_end='09:01')
        self.b['run_signin'] = AsyncMock(return_value=True)
        self.b['_signin_deadline'] = lambda *_: time.time()-1
        await self.execute(aid)
        self.assertEqual(self.row(aid)['last_status'], 'success')
        self.assertEqual(self.row(aid)['last_at'], '2026-10-30')
        self.b['run_signin'].assert_awaited_once()

    async def test_duplicate_update_and_running_conflict(self):
        aid = await self.create(type='keepalive', reply_text='hello', poll_interval=3600)
        self.b['run_keepalive'] = AsyncMock(return_value=True)
        await self.execute(aid, True)
        copied = (await self.b['duplicate_auto'](aid))['id']
        self.assertEqual(self.row(copied)['last_at'], '')
        self.assertEqual(self.row(copied)['next_run_at'], int(time.time())+3600)
        self.b['signin_plans'][(aid, '2026-10-30')] = 500
        await self.b['update_auto'](aid, self.b['AutoIn'](type='keepalive', name='test', target='@other', reply_text='hi', poll_interval=7200))
        self.assertEqual(self.row(aid)['last_at'], '')
        self.assertNotIn((aid, '2026-10-30'), self.b['signin_plans'])
        self.assertEqual(self.row(aid)['next_run_at'], int(time.time())+7200)
        self.b['_auto_running'][aid] = None
        with self.assertRaises(HTTPException) as cm:
            await self.b['update_auto'](aid, self.b['AutoIn'](name='test', target='@dummy', command='/sign'))
        self.assertEqual(cm.exception.status_code, 409)
        self.b['_auto_running'].pop(aid)

    async def test_manual_and_scheduled_execution_cannot_overlap(self):
        aid = await self.create()
        event = asyncio.Event()
        async def hold(_):
            await event.wait()
            return True
        self.b['run_signin'] = hold
        await self.b['run_auto_now'](aid)
        task = self.b['_auto_running'][aid]
        with self.assertRaises(HTTPException) as cm:
            await self.b['run_auto_now'](aid)
        self.assertEqual(cm.exception.status_code, 409)
        self.assertFalse(self.b['_queue_auto'](aid))
        event.set()
        await task
        self.assertEqual(self.row(aid)['last_status'], 'success')
        self.assertTrue(self.b['_running']['paused'])  # 监听暂停不变成自动化全局暂停

    async def test_floodwait_logged_and_backoff_honored(self):
        aid = await self.create(type='keepalive', reply_text='hello', poll_interval=86400)
        self.b['client'].send_message.side_effect = FloodWait(900)
        await self.execute(aid, True)
        a = self.row(aid)
        self.assertEqual(a['last_at'], '')
        self.assertEqual(a['next_run_at'], int(time.time())+901)
        self.assertEqual(self.b['conn'].execute('SELECT COUNT(*) FROM hits WHERE ok=0').fetchone()[0], 1)

    async def test_reply_and_button_helpers_filter_old_and_own(self):
        button = SimpleNamespace(text='签到', click=AsyncMock())
        old = message(90, 'success', buttons=[[button]])
        own = message(120, 'success', out=True, buttons=[[button]])
        fresh = message(110, 'new response')
        self.b['client'].get_messages.return_value = [own, fresh, old]
        text, reply = await self.b['_fetch_reply']('entity', min_id=100)
        self.assertEqual((text, reply.id), ('new response', 110))
        self.assertEqual(await self.b['_find_latest_buttons']('entity', min_id=100), (None, []))
        old.get_buttons.assert_not_awaited()
        own.get_buttons.assert_not_awaited()

    async def test_signin_old_success_does_not_mark_new_attempt_successful(self):
        aid = await self.create(success_kw='success')
        self.b['client'].get_messages.return_value = [message(90, 'success')]
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.execute(aid, True)
        self.assertEqual(self.row(aid)['last_at'], '')
        self.assertEqual(self.row(aid)['last_status'], 'unconfirmed')
        self.assertEqual(self.b['conn'].execute('SELECT ok FROM hits ORDER BY id DESC').fetchone()[0], 0)

    async def test_signin_new_success_marks_successful(self):
        aid = await self.create(success_kw='success')
        self.b['client'].get_messages.return_value = [message(101, 'success')]
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.execute(aid, True)
        self.assertEqual(self.row(aid)['last_at'], '2026-10-30')

    async def test_signin_old_button_not_clicked(self):
        aid = await self.create(click_btn=1)
        button = SimpleNamespace(text='签到', click=AsyncMock())
        self.b['client'].get_messages.return_value = [message(90, buttons=[[button]])]
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.execute(aid, True)
        button.click.assert_not_awaited()
        self.assertEqual(self.row(aid)['last_at'], '')

    async def test_captcha_helper_rejects_old_picture(self):
        self.b['client'].get_messages.return_value = [message(90, photo=object()), message(105, out=True, photo=object())]
        # 只跑一次检查然后超时，绝不真正等待或下载旧图。
        with patch.object(time, 'monotonic', side_effect=[0, 0, 30]), \
             patch.object(asyncio, 'sleep', new=AsyncMock()):
            self.assertEqual(await self.b['_await_signin_captcha']('entity', min_id=100), (None, None))
        self.b['client'].download_media.assert_not_awaited()

    async def test_extended_custom_branches_and_repeat(self):
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t': 'set', 'name': 'mode', 'value': 'fast'},
            {'t': 'if', 'left': '{var.mode}', 'op': 'equals', 'right': 'fast',
             'then': [{'t': 'wait', 'ms': 1}], 'else': [{'t': 'wait', 'ms': 999}]},
            {'t': 'repeat', 'times': 2, 'steps': [{'t': 'wait', 'ms': 1}]},
        ]))
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            self.assertTrue(await self.b['run_custom'](self.row(aid)))
        self.assertEqual(self.b['conn'].execute('SELECT ok FROM hits ORDER BY id DESC').fetchone()[0], 1)

    async def test_extended_nested_branch_repeat(self):
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t': 'if', 'left': 'ok', 'op': 'equals', 'right': 'ok',
             'then': [{'t': 'repeat', 'times': 2, 'steps': [{'t': 'wait', 'ms': 1}]}],
             'else': [{'t': 'wait', 'ms': 999}]},
        ]))
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            self.assertTrue(await self.b['run_custom'](self.row(aid)))
        self.assertEqual(self.b['conn'].execute('SELECT ok FROM hits ORDER BY id DESC').fetchone()[0], 1)

    async def test_extended_while_and_ai_generate(self):
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t': 'set', 'name': 'flag', 'value': '1'},
            {'t': 'while', 'left': '{var.flag}', 'op': 'truthy', 'right': '', 'max': 3,
             'steps': [{'t': 'set', 'name': 'flag', 'value': ''}]},
            {'t': 'ai_generate', 'prompt': '写一句问候', 'save': 'greeting', 'max_tokens': 128},
            {'t': 'send', 'to': 'target', 'text': '{var.greeting}', 'reply': False},
        ]))
        self.b['_call_ai_any'] = AsyncMock(return_value='你好')
        self.b['client'].get_messages.return_value = []
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            self.assertTrue(await self.b['run_custom'](self.row(aid)))
        self.b['client'].send_message.assert_awaited_once_with('entity', '你好', parse_mode=None)
        self.b['_call_ai_any'].assert_awaited_once()
        self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['max_tokens'], 128)

    async def test_custom_miniapp_open_runs_browser_steps_and_continues(self):
        aid = await self.create(type='custom', target='@holivator_bot', custom_steps=json.dumps([
            {'t': 'miniapp_open', 'bot': 'target', 'start_cmd': '/start', 'panel_kw': '',
             'btn_kw': '打开 Mini App', 'btn_chain': '', 'success_kw': '已签到',
             'timeout_ms': 450000},
            {'t': 'wait_cf'},
            {'t': 'browser_click', 'text': '签到'},
            {'t': 'browser_wait_result'},
            {'t': 'send', 'to': 'target', 'text': 'done', 'reply': False},
        ]))
        calls = []

        async def fake_run(client, target, proxy=None, shot_dir=None, dry=False, log=None):
            calls.append(target)
            self.assertEqual(target['bot'], '@holivator_bot')
            self.assertEqual([row['type'] for row in target['steps']],
                             ['wait_cf', 'click', 'wait_result'])
            self.assertEqual(target['steps'][1]['text'], '签到')
            self.assertFalse(dry)
            return {'ok': True, 'text': '已签到', 'shots': [], 'url': '', 'signed': True}

        parsed = self.b['parse_steps'](self.row(aid)['custom_steps'])
        self.assertTrue(self.b['_has_extended_step'](parsed))
        with patch.object(cf_signin, 'run_target', new=AsyncMock(side_effect=fake_run)):
            ok = await self.b['run_custom'](self.row(aid))
        self.assertTrue(ok, dict(self.b['conn'].execute('SELECT reply,detail FROM hits ORDER BY id DESC').fetchone()))
        self.assertEqual(len(calls), 1)
        self.b['client'].send_message.assert_awaited_once_with('entity', 'done', parse_mode=None)
        self.assertEqual(self.b['conn'].execute('SELECT ok FROM hits ORDER BY id DESC').fetchone()[0], 1)

    async def test_custom_miniapp_open_failure_resets_checkpoint(self):
        aid = await self.create(type='custom', target='@holivator_bot', custom_steps=json.dumps([
            {'t': 'miniapp_open', 'bot': 'target', 'btn_kw': '打开 Mini App',
             'success_kw': '已签到', 'timeout_ms': 450000},
            {'t': 'browser_click', 'text': '签到'},
            {'t': 'browser_wait_result'},
        ]))
        async def fake_run(*args, **kwargs):
            return {'ok': False, 'text': '页面停在登录/注册', 'shots': [], 'url': '', 'signed': False}
        with patch.object(cf_signin, 'run_target', new=AsyncMock(side_effect=fake_run)):
            self.assertFalse(await self.b['run_custom'](self.row(aid)))
        state = self.b['conn'].execute('SELECT state FROM workflow_checkpoints WHERE task_id=?', (aid,)).fetchone()
        self.assertNotEqual(state[0], 'pending')
        reply = self.b['conn'].execute('SELECT reply FROM hits ORDER BY id DESC').fetchone()[0]
        self.assertIn('页面停在登录/注册', reply)

    async def test_custom_send_wait_reply_does_not_use_old_success(self):
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t': 'send', 'to': 'target', 'text': '/start', 'reply': False},
            {'t': 'wait_reply', 'from': 'target', 'success': 'success', 'fail': '',
             'regex': False, 'timeout_ms': 1, 'save': ''}]))
        self.b['client'].get_messages.return_value = [message(90, 'success')]
        with patch.object(time, 'monotonic', side_effect=[0, 2]), \
             patch.object(asyncio, 'sleep', new=AsyncMock()):
            # 直接调用 worker，避免修改 monotonic 影响事件循环计时。
            self.assertFalse(await self.b['run_custom'](self.row(aid)))
        self.assertEqual(self.b['conn'].execute('SELECT ok FROM hits ORDER BY id DESC').fetchone()[0], 0)

    async def test_custom_old_captcha_not_recognized(self):
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t': 'send', 'to': 'target', 'text': '/start', 'reply': False},
            {'t': 'captcha', 'from': 'target', 'length': 4, 'send_to': 'target', 'template': ''}]))
        self.b['client'].get_messages.return_value = [message(90, photo=object())]
        self.assertFalse(await self.b['run_custom'](self.row(aid)))
        self.b['client'].download_media.assert_not_awaited()

    async def test_custom_variables_credentials_extract_and_redacted_logs(self):
        aid = await self.create(type='custom', enabled=0,
            custom_trigger=json.dumps({'mode':'group','text':'launch'}), custom_steps=json.dumps([
            {'t':'send','to':'target','text':'{credential.user}:{credential.secret}:{trigger.text}'},
            {'t':'wait_reply','from':'target','success':'token=(\\w+)','regex':True,'save':'reply'},
            {'t':'extract','from':'last.text','regex':'token=(\\w+)','group':1,'save':'token'},
            {'t':'send','to':'target','text':'saved={var.token}'},
        ]))
        self.b['set_link_credential'](aid, 'alice', 'PRIVATE-SECRET')
        reply = message(101, 'token=ABC')
        self.b['client'].get_messages.side_effect = [[], [reply]]
        self.assertTrue(await self.b['run_custom'](self.row(aid), {'text':'launch'}))
        sent = [call.args[1] for call in self.b['client'].send_message.await_args_list]
        self.assertEqual(sent, ['alice:PRIVATE-SECRET:launch', 'saved=ABC'])
        log_row = self.b['conn'].execute('SELECT reply,detail FROM hits ORDER BY id DESC').fetchone()
        self.assertNotIn('PRIVATE-SECRET', log_row['reply'] + log_row['detail'])

        with self.assertRaises(HTTPException):
            await self.create(type='custom', custom_steps=json.dumps([
                {'t':'send','to':'target','text':'{var.never_set}'}]))

        source = await self.create(type='custom', target='', custom_trigger=json.dumps({'mode':'group','text':'reply'}), custom_steps=json.dumps([
            {'t':'send','to':'source','text':'reply {trigger.sender}','reply':True}]))
        self.b['client'].send_message.reset_mock()
        self.b['client'].get_messages.side_effect = None
        self.b['client'].get_messages.return_value = []
        self.assertTrue(await self.b['run_custom'](self.row(source),
                                                   {'chat_id':'-100123','message_id':77,'sender':'bob'}))
        self.b['client'].send_message.assert_awaited_once_with('entity', 'reply bob', parse_mode=None, reply_to=77)

    async def test_custom_click_and_captcha_steps_use_fresh_messages(self):
        button = SimpleNamespace(text='Continue', click=AsyncMock())
        menu = message(101, 'menu', buttons=[[button]])
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t':'click','to':'target','text':'Continue','timeout_ms':1000}]))
        self.b['client'].get_messages.side_effect = [[], [menu], [menu]]
        self.assertTrue(await self.b['run_custom'](self.row(aid)))
        button.click.assert_awaited_once()

        picture = message(102, 'captcha', photo=object())
        captcha = await self.create(type='custom', custom_steps=json.dumps([
            {'t':'captcha','from':'target','length':4,'send_to':'target','template':'code={captcha}'}]))
        self.b['client'].get_messages.side_effect = [[], [picture]]
        self.b['recognize_image_text'] = AsyncMock(return_value='7391')
        self.b['client'].send_message.reset_mock()
        self.assertTrue(await self.b['run_custom'](self.row(captcha)))
        self.b['client'].send_message.assert_awaited_once_with('entity', 'code=7391', parse_mode=None)

    async def test_custom_click_uses_buttons_on_just_matched_reply(self):
        button = SimpleNamespace(text='Continue', click=AsyncMock())
        reply = message(101, 'choose now', buttons=[[button]])
        aid = await self.create(type='custom', custom_steps=json.dumps([
            {'t':'wait_reply','from':'target','success':'choose'},
            {'t':'click','to':'target','text':'Continue','fresh':True}]))
        self.b['client'].get_messages.side_effect = [[], [reply], [reply]]
        self.assertTrue(await self.b['run_custom'](self.row(aid)))
        button.click.assert_awaited_once()

    async def test_grabcodes_skips_someone_used_code_notice(self):
        self.b['_running']['paused'] = False
        await self.create(type='grabcodes', target='@RegBot', groups='-100666', keywords='注册码',
                          reply_text='/start {code}', name='抢注')
        text = '· 🎟️ 注册码使用 - Amazon [1388314968] 使用了 Example Server-30-Register-PRO_Y8s░░░░'
        msg = message(88, text)
        event = SimpleNamespace(message=msg, raw_text=text, id=88, chat_id=-100666, is_group=True,
                                out=False,
                                sender=SimpleNamespace(id=2, username='bot1', first_name='示例', last_name=''))
        self.b['client'].send_message.reset_mock()
        await self.b['on_auto_event'](event)
        self.b['client'].send_message.assert_not_called()

    async def test_redpacket_skips_plain_messages_without_hit_log(self):
        self.b['_running']['paused'] = False
        await self.create(type='redpacket', target='', groups='-100555', name='红包')
        msg = message(77, '普通聊天，没有红包按钮')
        event = SimpleNamespace(message=msg, raw_text=msg.raw_text, id=77, chat_id=-100555,
                                is_group=True, out=False,
                                sender=SimpleNamespace(id=1, username='u1', first_name='群友', last_name=''))
        before = self.b['conn'].execute("SELECT COUNT(*) FROM hits WHERE action='redpacket'").fetchone()[0]
        await self.b['on_auto_event'](event)
        after = self.b['conn'].execute("SELECT COUNT(*) FROM hits WHERE action='redpacket'").fetchone()[0]
        self.assertEqual(after, before)
        self.assertEqual(self.b['get_runtime']().auto_last_ts, {})

    def _redpacket_event(self, mid, chat, click_answer, data=b'red_envelope-abc'):
        button = SimpleNamespace(text='👆🏻 好運連連', data=data,
                                 click=AsyncMock(return_value=SimpleNamespace(message=click_answer)))
        rows = [[button]]
        msg = message(mid, '', buttons=rows)
        return SimpleNamespace(message=msg, raw_text='', id=mid, chat_id=chat, is_group=True, out=False,
                               get_buttons=AsyncMock(return_value=rows),
                               sender=SimpleNamespace(id=9, username='bot', first_name='红包机器人', last_name=''))

    async def test_redpacket_window_skips_outside_and_clicks_inside(self):
        self.b['_running']['paused'] = False
        await self.create(type='redpacket', target='', groups='-100560', name='定时红包',
                          keep_window=1, win_start='08:00', win_end='23:00', cooldown_unlimited=1)
        self.b['now_local'] = lambda: datetime(2026, 12, 1, 7, 59, tzinfo=timezone.utc)
        await self.b['on_auto_event'](self._redpacket_event(220, '-100560', '🧧恭喜，你领取到了'))
        self.assertEqual(self.b['conn'].execute("SELECT COUNT(*) FROM hits WHERE action='redpacket'").fetchone()[0], 0)
        self.assertEqual(self.b['get_runtime']().auto_last_ts, {})
        self.b['now_local'] = lambda: datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
        await self.b['on_auto_event'](self._redpacket_event(221, '-100560', '🧧恭喜，你领取到了'))
        row = self.b['conn'].execute("SELECT ok FROM hits WHERE action='redpacket'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 1)

    async def test_redpacket_foreign_exclusive_popup_never_replies(self):
        self.b['_running']['paused'] = False
        await self.create(type='redpacket', target='', groups='-100557', name='红包',
                          success_reply_enabled=1, success_reply_text='xxlb！', success_reply_delay=0,
                          cooldown_unlimited=1)
        for popup in ('ʕ•̫͡•ʔ 这是你的专属红包吗？', '恭喜！这是别人的专属红包，你无法领取'):
            self.b['client'].send_message.reset_mock()
            self.b['conn'].execute("DELETE FROM hits WHERE action='redpacket'")
            await self.b['on_auto_event'](self._redpacket_event(210, '-100557', popup))
            self.b['client'].send_message.assert_not_called()
            row = self.b['conn'].execute("SELECT ok,reply FROM hits WHERE action='redpacket'").fetchone()
            self.assertEqual(row[0], 0)
            self.assertIn('领不了', row[1])

    async def test_redpacket_confirmed_popup_replies(self):
        self.b['_running']['paused'] = False
        await self.create(type='redpacket', target='', groups='-100558', name='红包',
                          success_reply_enabled=1, success_reply_text='xxlb！', success_reply_delay=0)
        self.b['client'].send_message.reset_mock()
        await self.b['on_auto_event'](self._redpacket_event(
            211, '-100558', '🧧恭喜，你领取到了\n𝙈𝙖𝙠𝙠𝙖 ℙ𝕒𝕜𝕜𝕒 の 300积分'))
        sent = [str(call.args[1]) for call in self.b['client'].send_message.await_args_list if len(call.args) > 1]
        self.assertEqual(sent.count('xxlb！'), 1)
        self.assertEqual(self.b['send_notify'].call_count, 1)

    async def test_redpacket_celebrate_callback_and_lingdao_popup_reply(self):
        self.b['_running']['paused'] = False
        await self.create(type='redpacket', target='', groups='-100559', name='红包',
                          success_reply_enabled=1, success_reply_text='xxlb！', success_reply_delay=0)
        self.b['client'].send_message.reset_mock()
        await self.b['on_auto_event'](self._redpacket_event(
            212, '-100559', '🧧恭喜你，领到了30种子', data=b'celebrate:x1PL4obNrjMWRChV'))
        sent = [str(call.args[1]) for call in self.b['client'].send_message.await_args_list if len(call.args) > 1]
        self.assertEqual(sent.count('xxlb！'), 1)
        self.assertEqual(self.b['send_notify'].call_count, 1)

    async def test_custom_group_trigger_queues_button_and_start_context(self):
        self.b['_running']['paused'] = False
        self.b['conn'].execute("INSERT INTO watched_groups(chat_id,name) VALUES('-100123','fixture')")
        aid = await self.create(type='custom', target='', custom_trigger=json.dumps({
            'mode':'group','sender':'bot','logic':'all','text':'launch','button':'Register','cooldown':10}),
            custom_steps=json.dumps([{'t':'wait','ms':0}]))
        raw_button = SimpleNamespace(text='Register', url='https://t.me/example_bot?start=payload')
        msg = message(55, 'LAUNCH now')
        msg.reply_markup = SimpleNamespace(rows=[SimpleNamespace(buttons=[raw_button])])
        event = SimpleNamespace(message=msg, raw_text=msg.raw_text, id=55, chat_id=-100123,
                                is_group=True, out=False,
                                sender=SimpleNamespace(bot=True, username='announce_bot'))
        self.b['_queue_auto'] = Mock(return_value=True)
        self.b['conn'].execute("UPDATE automations SET retry_count=5,next_run_at=999,last_status='failed' WHERE id=?",(aid,));self.b['conn'].commit()
        await self.b['on_auto_event'](event)
        await self.b['get_runtime']().custom_trigger_task
        call = self.b['_queue_auto'].call_args
        self.assertEqual(call.args[0], aid)
        context = call.kwargs['trigger_context']
        self.assertEqual((context['button_text'], context['button_url']), ('Register', raw_button.url))
        self.assertEqual((context['bot'], context['payload']), ('example_bot', 'payload'))
        self.assertEqual(context['sender'], 'announce_bot')
        self.assertEqual((self.row(aid)['retry_count'],self.row(aid)['next_run_at'],self.row(aid)['last_status']),(0,0,''))

    async def test_custom_trigger_worker_serializes_without_dropping_busy_events(self):
        entered=asyncio.Event();release=asyncio.Event();seen=[]
        async def handle(event):
            seen.append(event)
            if len(seen)==1:
                entered.set();await release.wait()
        self.b['_on_custom_group_event']=handle
        first,second=object(),object();self.b['_queue_custom_trigger_event'](first);await entered.wait()
        self.b['_queue_custom_trigger_event'](second);release.set()
        await self.b['get_runtime']().custom_trigger_task
        self.assertEqual(seen,[first,second])

    async def test_custom_schedule_runs_once_and_disables(self):
        self.b['tzinfo'] = lambda: timezone.utc
        trigger = json.dumps({'mode':'schedule','at':'2026-10-30T09:00:01'})
        aid = await self.create(type='custom', target='', custom_trigger=trigger,
                                custom_steps=json.dumps([{'t':'wait','ms':0}]))
        with self.assertRaises(HTTPException):
            await self.b['run_auto_now'](aid)
        self.advance(1)
        self.b['_scheduled_register_tick']()
        await self.b['_auto_runtime_state']().auto_queue_task
        self.assertEqual((self.row(aid)['enabled'], self.row(aid)['last_status']), (0, 'success'))

    async def test_custom_schedule_floodwait_stays_enabled_for_retry(self):
        self.b['tzinfo'] = lambda: timezone.utc
        trigger = json.dumps({'mode':'schedule','at':'2026-10-30T10:00:00'})
        aid = await self.create(type='custom', target='', retries=1, custom_trigger=trigger,
                                custom_steps=json.dumps([{'t':'wait','ms':0}]))
        self.b['run_custom'] = AsyncMock(side_effect=self.b['_RetryLater'](60))
        result = await self.b['_execute_auto'](aid, False)
        self.assertTrue(result['retry'])
        self.assertEqual((self.row(aid)['enabled'], self.row(aid)['last_status']), (1, 'failed'))
        self.b['run_custom'] = AsyncMock(return_value=True);self.advance(61)
        self.b['_scheduled_register_tick']();await self.b['_auto_runtime_state']().auto_queue_task
        self.assertEqual((self.row(aid)['enabled'], self.row(aid)['last_status']), (0, 'success'))

    async def test_custom_ordinary_failure_is_not_replayed_by_delayed_retry(self):
        aid = await self.create(type='custom', retries=5,
                                custom_steps=json.dumps([{'t':'wait','ms':0}]))
        self.b['run_custom'] = AsyncMock(return_value=False)
        result = await self.b['_execute_auto'](aid, False)
        self.assertFalse(result['retry'])

    async def test_custom_credentials_gate_run_toggle_list_duplicate_and_delete(self):
        aid = await self.create(type='custom', enabled=0, custom_steps=json.dumps([
            {'t':'send','to':'target','text':'{credential.user} {credential.secret}'}]))
        with self.assertRaises(HTTPException):
            await self.b['run_auto_now'](aid)
        with self.assertRaises(HTTPException):
            await self.b['toggle_auto'](aid)
        await self.b['save_link_credential'](aid, {'user':'alice','secret':'PRIVATE'})
        await self.b['toggle_auto'](aid)
        self.assertTrue((await self.b['list_autos']())['autos'][0]['link_credential_set'])
        copied = (await self.b['duplicate_auto'](aid))['id']
        self.assertEqual(self.b['get_link_credential'](copied), {'u':'alice','s':'PRIVATE'})
        await self.b['delete_auto'](aid)
        self.assertEqual(self.b['get_link_credential'](aid), {})

    async def test_custom_trigger_variables_require_group_mode(self):
        for patch in ({'target':'source'}, {'target':'{trigger.unknown}'},
                      {'custom_steps':json.dumps([{'t':'extract','from':'source','regex':'(.)','group':1,'save':'x'}])}):
            with self.subTest(patch=patch), self.assertRaises(HTTPException):
                await self.create(type='custom', **{'custom_steps':json.dumps([{'t':'wait','ms':0}]), **patch})

    async def test_poll_records_probe_min_id_ast(self):
        node = next(n for n in ast.parse(SOURCE.read_text()).body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'poll_loop')
        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == '_fetch_reply']
        self.assertEqual(len(calls), 1)
        self.assertTrue(any(k.arg == 'min_id' and isinstance(k.value, ast.Name) and k.value.id == 'min_id' for k in calls[0].keywords))

    async def test_all_local_message_sends_use_generated_tracker(self):
        tree=ast.parse(SOURCE.read_text());parents={child:node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        direct=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr in ('send_message','reply','respond'):
                parent=node
                while parent in parents and not isinstance(parent,(ast.FunctionDef,ast.AsyncFunctionDef)):parent=parents[parent]
                direct.append(getattr(parent,'name',''))
        self.assertEqual(set(direct),{'_send_generated_message'})
        self.assertGreaterEqual(SOURCE.read_text().count('_event_generated_message(event,'),3)

    async def test_button_modes_script_ai_and_fallback(self):
        await self.b['create_ai_provider'](self.b['AIProviderInput'](
            note='按钮 AI', base='https://example.invalid/v1', key='fixture-key', model='m'))
        first = SimpleNamespace(text='普通功能', click=AsyncMock())
        wanted = SimpleNamespace(text='立即签到', click=AsyncMock())
        buttons = [[first, wanted]]
        self.b['_call_ai_any'] = AsyncMock(return_value='立即签到')
        selected = await self.b['_select_btn_mode'](buttons, '签到', mode='script')
        self.assertIs(selected, wanted)
        self.b['_call_ai_any'].assert_not_awaited()
        selected = await self.b['_select_btn_mode'](buttons, '不存在', mode='ai', hint='签到任务')
        self.assertIs(selected, wanted)
        self.b['_call_ai_any'].assert_awaited_once()
        self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['max_tokens'], 1800)
        self.b['_call_ai_any'].reset_mock()
        selected = await self.b['_select_btn_mode'](buttons, '签到', mode='fallback')
        self.assertIs(selected, wanted)
        self.b['_call_ai_any'].assert_not_awaited()
        selected = await self.b['_select_btn_mode'](buttons, '不存在', mode='fallback')
        self.assertIs(selected, wanted)
        self.b['_call_ai_any'].assert_awaited_once()
        self.b['_call_ai_any'].reset_mock()
        cache = {}
        await self.b['_select_btn_mode'](buttons, '不存在', mode='ai', ai_cache=cache)
        await self.b['_select_btn_mode'](buttons, '不存在', mode='ai', ai_cache=cache)
        self.b['_call_ai_any'].assert_awaited_once()
        self.b['_call_ai_any'] = AsyncMock(side_effect=RuntimeError('只有思考没有正文'))
        self.assertIsNone(await self.b['_select_btn_mode'](buttons, '不存在', mode='ai'))
        self.assertIn('只有思考没有正文', self.b['_button_ai_result'].get())

    async def test_replay_is_read_only_and_reports_ai_fallback(self):
        await self.b['create_ai_provider'](self.b['AIProviderInput'](
            note='按钮 AI', base='https://example.invalid/v1', key='fixture-key', model='m'))
        aid = await self.create(name='回放签到', target='@dummy', command='/sign', click_btn=1,
                                btn_text='签到', button_mode='fallback')
        button = SimpleNamespace(text='Check now', click=AsyncMock())
        replay_message = message(8, '请选择功能', buttons=[[button]])
        self.b['client'] = SimpleNamespace(get_messages=AsyncMock(return_value=[replay_message]),
                                           send_message=AsyncMock())
        self.b['resolve_entity'] = AsyncMock(return_value='entity')
        self.b['_call_ai_any'] = AsyncMock(side_effect=AssertionError('replay must not call AI'))
        result = await self.b['replay_auto'](aid)
        self.assertTrue(result['dry_run'])
        self.assertTrue(result['sources'][0]['messages'][0]['ai_needed'])
        self.assertEqual(result['sources'][0]['messages'][0]['script_match'], '')
        self.assertIn('未发送', result['notice'])
        self.b['client'].send_message.assert_not_awaited()
        button.click.assert_not_awaited()
        self.b['_call_ai_any'].assert_not_awaited()

    async def test_replay_returns_only_latest_relevant_message(self):
        """只读试运行不要把十几天前的签到回显全倒出来，只留当前那条能用的。"""
        aid = await self.create(name='回放签到', target='@dummy', command='/sign', click_btn=1,
                                btn_text='签到', button_mode='script')
        button = SimpleNamespace(text='签到', click=AsyncMock())
        history = [message(7, '当前持有 309 问币'), message(6, '恭喜获得 -1 问币'),
                   message(5, '恭喜获得 3 问币')]
        latest = message(8, '请选择功能', buttons=[[button]])
        self.b['client'] = SimpleNamespace(get_messages=AsyncMock(return_value=[latest] + history),
                                           send_message=AsyncMock())
        self.b['resolve_entity'] = AsyncMock(return_value='entity')
        result = await self.b['replay_auto'](aid)
        msgs = result['sources'][0]['messages']
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]['id'], 8)
        self.assertEqual(msgs[0]['script_match'], '签到')

    async def test_button_failure_log_keeps_real_mode(self):
        await self.b['create_ai_provider'](self.b['AIProviderInput'](
            note='按钮 AI', base='https://example.invalid/v1', key='fixture-key', model='m'))
        aid = await self.create(name='AI 签到', target='@dummy', command='/sign', click_btn=1, button_mode='ai')
        row = self.row(aid)
        self.assertFalse(self.b['_task_failure'](row, '本轮签到未找到匹配按钮'))
        detail = json.loads(self.b['conn'].execute('SELECT detail FROM hits ORDER BY id DESC').fetchone()[0])
        self.assertEqual(detail['button_mode'], 'ai')
        self.assertIn('AI 未返回', detail['button_ai_result'])

    async def test_signin_success_mask_allows_second_daily_window(self):
        aid = await self.create(name='双次签到', win_start='08:00', win_end='12:00',
                                signin_second_enabled=1, signin_second_start='13:00', signin_second_end='14:00',
                                signin_window_mode='all')
        self.b['run_signin'] = AsyncMock(return_value=True)
        await self.b['_execute_auto'](aid)
        first = self.row(aid)
        self.assertEqual((first['signin_success_mask'], first['last_status']), (1, 'success'))
        self.advance(4.5 * 3600)
        await self.b['_execute_auto'](aid)
        second = self.row(aid)
        self.assertEqual(second['signin_success_mask'], 3)
        self.assertTrue((await self.b['list_autos']())['autos'][0]['signed_today'])
        self.assertEqual(self.b['run_signin'].await_count, 2)

    async def test_signin_poem_mode_saved(self):
        aid = await self.create(signin_recognition_mode='poem', signin_image_action='reply')
        self.assertEqual(self.row(aid)['signin_recognition_mode'], 'poem')
        self.assertEqual(self.row(aid)['signin_image_action'], 'reply')

    async def test_poem_text_ai_fallback_filters_buttons(self):
        raw = ("请依次点击下方按钮补全诗句：\n\n有熊有罴，有猫有虎，庆既令░，韩░燕誉。\n\n"
               "出自：佚名《韩奕》")
        self.b['_call_ai_any'] = AsyncMock(return_value='居姞')
        result = await self.b['recognize_poem_text'](raw, ['惘', '姞', '居'], None)
        self.assertEqual(result['answers'], ['居', '姞'])
        self.assertEqual(result['channel'], 'ai')

    async def test_poem_text_partial_corpus_goes_ai(self):
        raw = ('请依次点击下方按钮补全诗句：\n\n银░秋光冷画屏，轻罗小░扑流萤。\n\n'
               '出自：杜牧《秋夕》')
        self.b['_call_ai_any'] = AsyncMock(return_value='烛扇')
        result = await self.b['recognize_poem_text'](
            raw, ['千', '更', '扇', '一', '里', '烛', '上', '穷'], None)
        self.assertEqual(result['answers'], ['烛', '扇'])
        self.assertEqual(result['channel'], 'ai')

    async def test_poem_text_uses_corpus_without_ai(self):
        raw = '请依次点击下方按钮补全诗句：\n\n月落乌░霜满天\n\n出自：张继《枫桥夜泊》'
        self.b['_call_ai_any'] = AsyncMock(side_effect=AssertionError('不该调用 AI'))
        result = await self.b['recognize_poem_text'](raw, ['时', '啼', '帆', '火'], None)
        self.assertEqual(result['answers'][0], '啼')

    def test_poem_text_message_extract(self):
        raw = ("🌸 防机器签到验证 🌸\n\n请依次点击下方按钮补全诗句：\n\n"
               "有熊有罴，有猫有虎，庆既令░，韩░燕誉。\n\n出自：佚名《韩奕》")
        self.assertTrue(self.b['_poem_text_message'](raw))
        self.assertFalse(self.b['_poem_text_message']("欢迎使用，请选择您要使用的功能"))
        text = self.b['_poem_extract_text'](raw)
        self.assertEqual(text, '有熊有罴，有猫有虎，庆既令░，韩░燕誉')
        self.assertNotIn('出自', text)

    def test_poem_fill_solver_reads_missing_chars(self):
        answers, detail = self.b['_poem_solve_fill']('月落乌 霜满天，江枫渔 对愁眠')
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], '啼')
        self.assertTrue(detail)
        answers, _ = self.b['_poem_solve_fill']('月落乌啼霜满天')
        self.assertEqual(answers, [])

    async def test_db_migration_adds_attempt_and_preserves_legacy_success(self):
        aid = await self.create()
        self.b['conn'].execute('UPDATE automations SET last_at=?,last_status=? WHERE id=?', ('2026-10-30', 'running', aid))
        self.b['conn'].commit()
        self.b['db_init']()
        a = self.row(aid)
        self.assertEqual(a['last_at'], '2026-10-30')
        self.assertEqual(a['last_status'], 'interrupted')
        self.assertEqual(a['last_attempt'], 0)
        self.assertIn('next_run_at', a.keys())
        self.assertIn('signin_recognition_mode', a.keys())
        self.assertIn('signin_image_prompt', a.keys())
        self.assertIn('signin_image_action', a.keys())
        self.assertIn('button_mode', a.keys())
        self.assertIn('popup_success_kw', a.keys())
        self.assertIn('popup_fail_kw', a.keys())
        self.assertIn('signin_independent', a.keys())
        self.assertIn('signin_second_enabled', a.keys())
        self.assertIn('signin_second_start', a.keys())
        self.assertIn('signin_second_end', a.keys())
        self.assertIn('signin_success_mask', a.keys())
        self.assertIn('signin_attempt_slot', a.keys())


if __name__ == '__main__':
    unittest.main()

class DepsBackendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    async def test_deps_missing_only_lists_absent_modules(self):
        self.b['dep_available'] = lambda module: module != 'qrcode'
        rows = self.b['deps_missing']()
        self.assertEqual([row['module'] for row in rows], ['qrcode'])
        self.assertEqual(rows[0]['package'], 'qrcode[pil]>=7.4')
        self.assertEqual(rows[0]['label'], '扫码登录二维码')
        self.b['dep_available'] = lambda module: False
        rows = self.b['deps_missing'](['qrcode', 'PIL', 'qrcode'])
        self.assertEqual([row['module'] for row in rows], ['qrcode', 'PIL'])
        self.assertEqual(rows[0]['package'], rows[1]['package'])
        self.assertEqual(self.b['deps_missing'](['unknown-module']), [])
        self.b['dep_available'] = lambda module: True
        self.assertEqual(self.b['deps_missing'](), [])

    async def test_deps_install_state_tracks_detached_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            paths = {'log': base / 'install.log', 'exit': base / 'install.exit',
                     'job': base / 'install.json'}
            self.b['deps_paths'] = lambda: paths
            self.assertEqual(self.b['deps_install_state']()['state'], 'idle')
            paths['job'].write_text(json.dumps({'pid': 999999999, 'started': int(time.time()),
                                                'specs': ['qrcode[pil]>=7.4']}), encoding='utf-8')
            state = self.b['deps_install_state']()
            self.assertEqual(state['state'], 'failed')
            self.assertEqual(state['specs'], ['qrcode[pil]>=7.4'])
            paths['exit'].write_text('0\n', encoding='utf-8')
            state = self.b['deps_install_state']()
            self.assertEqual(state['state'], 'done')
            self.assertEqual(state['exit_code'], 0)
            paths['exit'].write_text('2\n', encoding='utf-8')
            paths['log'].write_text('boom', encoding='utf-8')
            state = self.b['deps_install_state']()
            self.assertEqual(state['state'], 'failed')
            self.assertEqual(state['exit_code'], 2)
            self.assertEqual(state['log_tail'], 'boom')

    async def test_deps_table_matches_requirements(self):
        req = (SOURCE.parent / 'requirements.txt').read_text(encoding='utf-8')
        for module, spec, label in self.b['DEPS_TABLE']:
            self.assertTrue(label, module)
            self.assertIn(spec, req, spec)

    async def test_qr_without_dependency_points_to_self_install(self):
        self.b['qrcode'] = None
        with self.assertRaises(HTTPException) as ctx:
            self.b['qr_png_data_url']('tg://login?token=abc')
        self.assertIn('安装依赖', str(ctx.exception.detail))
        self.assertNotIn('Traceback', str(ctx.exception.detail))

class _ProbeError(Exception):
    pass


def _error_named(name):
    return type(name, (_ProbeError,), {})


class FakeProbeClient:
    def __init__(self, error=None, users=None, connected=True):
        self.error = error
        self.users = users
        self._connected = connected
        self.calls = 0

    def is_connected(self):
        return self._connected

    async def connect(self):
        self._connected = True

    async def disconnect(self):
        self._connected = False

    async def __call__(self, request):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return SimpleNamespace(users=self.users or [])


class SessionRotateTests(unittest.IsolatedAsyncioTestCase):
    """整机迁移后旧 session 被 Telegram 作废：要能自动备份重置，而不是一直报会话被接管。"""

    def setUp(self):
        self.b = load_backend()

    def _runtime(self, directory, status='duplicated', error='AuthKeyDuplicatedError'):
        return SimpleNamespace(id='acc1', label='测试号', directory=str(directory), client=None,
                               tg_state={'phase': 'error', 'phone': '', 'me': None, 'err': 'x'},
                               session_probe={'status': status, 'error': error})

    async def test_reset_backs_up_and_removes_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self._runtime(tmp)
            (Path(tmp) / 'tg.session').write_bytes(b'OLD')
            (Path(tmp) / 'tg.session-journal').write_bytes(b'J')
            backup = await self.b['_reset_dead_session'](runtime, 'AuthKeyDuplicatedError')
            self.assertFalse((Path(tmp) / 'tg.session').exists())
            self.assertFalse((Path(tmp) / 'tg.session-journal').exists())
            self.assertTrue((Path(backup) / 'tg.session').is_file())
            self.assertEqual(runtime.tg_state['phase'], 'idle')
            self.assertEqual(runtime.session_probe['status'], 'rotated')

    async def test_reset_without_session_is_harmless(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self._runtime(tmp, status='ok', error='')
            backup = await self.b['_reset_dead_session'](runtime, '手动重置')
            self.assertEqual(backup, '')
            self.assertEqual(runtime.tg_state['phase'], 'idle')

    def test_needs_rotate_only_when_probe_dead_and_file_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self._runtime(tmp)
            (Path(tmp) / 'tg.session').write_bytes(b'OLD')
            self.assertTrue(self.b['session_needs_rotate'](runtime))
            runtime.session_probe = {'status': 'ok', 'error': ''}
            self.assertFalse(self.b['session_needs_rotate'](runtime))
            runtime.session_probe = {'status': 'duplicated', 'error': 'AuthKeyDuplicatedError'}
            (Path(tmp) / 'tg.session').unlink()
            self.assertFalse(self.b['session_needs_rotate'](runtime))


class SessionProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    async def test_probe_reports_real_unauthorized_reason(self):
        for name in ('AuthKeyUnregisteredError', 'SessionRevokedError',
                     'UserDeactivatedError', 'UserDeactivatedBanError'):
            status, detail, info = await self.b['_session_probe'](
                FakeProbeClient(error=_error_named(name)('x')))
            self.assertEqual(status, 'dead', name)
            self.assertEqual(detail, name)
            self.assertEqual(info['error'], name)
            self.assertIsInstance(info['elapsed'], float)

    async def test_probe_marks_duplicated_session_separately(self):
        status, detail, info = await self.b['_session_probe'](
            FakeProbeClient(error=_error_named('AuthKeyDuplicatedError')('dup')))
        self.assertEqual(status, 'duplicated')
        self.assertEqual(detail, 'AuthKeyDuplicatedError')
        self.assertEqual(info['message'], 'dup')

    async def test_probe_transient_and_ambiguous_never_look_dead(self):
        status, _, info = await self.b['_session_probe'](FakeProbeClient(error=TimeoutError('slow')))
        self.assertEqual(status, 'transient')
        self.assertEqual(info['error'], 'TimeoutError')
        status, detail, _ = await self.b['_session_probe'](FakeProbeClient(users=[]))
        self.assertEqual(status, 'ambiguous')
        self.assertIn('没有用户信息', detail)

    async def test_probe_ok_returns_user(self):
        status, user, info = await self.b['_session_probe'](
            FakeProbeClient(users=[SimpleNamespace(id=42, deleted=False)]))
        self.assertEqual(status, 'ok')
        self.assertEqual(user.id, 42)
        self.assertEqual(info['user_id'], 42)
        status, detail, _ = await self.b['_session_probe'](
            FakeProbeClient(users=[SimpleNamespace(id=42, deleted=True)]))
        self.assertEqual(status, 'dead')
        self.assertIn('注销', detail)

    async def test_alert_text_explains_duplicated_and_dead(self):
        runtime = SimpleNamespace(id='default', label='大号')
        title, body = self.b['_session_alert_text'](
            runtime, 'duplicated', 'AuthKeyDuplicatedError',
            {'message': 'The authorization key is duplicated'})
        self.assertEqual(title, '⚠️ TG 会话失效')
        self.assertIn('另一处登录', body)
        self.assertIn('停掉另一台', body)
        self.assertIn('The authorization key is duplicated', body)
        _, body = self.b['_session_alert_text'](runtime, 'dead', 'AuthKeyUnregisteredError', {})
        self.assertIn('重新登录', body)
        self.assertIn('AuthKeyUnregisteredError', body)
        self.assertNotIn('get_me=None', body)

    async def test_probe_note_records_and_throttles_log(self):
        hits = []
        self.b['add_hit'] = lambda *a, **kw: hits.append((a, kw))
        runtime = SimpleNamespace(id='default', label='大号')
        record = self.b['_session_probe_note'](runtime, 'duplicated', 'AuthKeyDuplicatedError',
                                               {'error': 'AuthKeyDuplicatedError', 'message': 'dup',
                                                'elapsed': 1.2, 'connected': True})
        self.assertEqual(record['status'], 'duplicated')
        self.assertEqual(len(hits), 1)
        _, kwargs = hits[0]
        self.assertEqual(kwargs['content'], '会话自检 · 会话被别处接管')
        self.assertIn('AuthKeyDuplicatedError', kwargs['reply'])
        self.assertEqual(kwargs['detail']['kind'], 'session_probe')
        self.b['_session_probe_note'](runtime, 'transient', 'TimeoutError', {'error': 'TimeoutError'})
        self.assertEqual(len(hits), 1, '5 分钟内不重复写日志')
        self.b['_session_probe_note'](runtime, 'ok', 'user', {})
        self.assertEqual(len(hits), 1, '正常不写日志')
        self.assertEqual(runtime.session_probe['status'], 'ok')


class EmbyWatchProxyTests(unittest.IsolatedAsyncioTestCase):
    """观看保号出口：默认直连、可跟全局、可指定节点，失效不静默直连。"""

    def setUp(self):
        self.b = load_backend()

    async def asyncTearDown(self):
        self.b['conn'].close()

    def _node(self, node_id="us1", name="美国节点"):
        return {"id": node_id, "name": name, "type": "socks5",
                "host": "127.0.0.1", "port": 1080, "user": "", "pass": ""}

    async def test_default_is_direct(self):
        self.assertEqual(self.b['emby_watch_proxy']({}), "")
        self.assertEqual(self.b['proxy_choice_label'](""), "本机直连")

    async def test_follow_uses_active_exit(self):
        nodes = [self._node()]
        self.b['set_setting']("proxy_nodes", json.dumps(nodes))
        self.b['set_setting']("proxy_active", "us1")
        self.b['set_setting']("proxy_emby_node", "follow")
        self.assertEqual(self.b['emby_watch_proxy']({}), "socks5://127.0.0.1:1080")

    async def test_specific_node_overrides_active(self):
        nodes = [self._node("jp1", "日本节点"), self._node("us1", "美国节点")]
        self.b['set_setting']("proxy_nodes", json.dumps(nodes))
        self.b['set_setting']("proxy_active", "jp1")
        self.b['set_setting']("proxy_emby_node", "us1")
        self.assertEqual(self.b['emby_watch_proxy']({}), "socks5://127.0.0.1:1080")
        self.assertIn("美国节点", self.b['proxy_choice_label']("us1"))

    async def test_missing_node_fails_loudly(self):
        self.b['set_setting']("proxy_emby_node", "gone")
        with self.assertRaises(ValueError) as ctx:
            self.b['emby_watch_proxy']({})
        self.assertIn("出口节点已失效", str(ctx.exception))

    async def test_saving_basic_nodes_keeps_valid_watch_choice(self):
        self.b['set_setting']("proxy_nodes", json.dumps([self._node()]))
        vless = ("vless://11111111-2222-3333-4444-555555555555@jp.example.com:443"
                 "?encryption=none&security=reality&sni=www.cloudflare.com&fp=chrome&pbk=PUBKEY&sid=ab12"
                 "&type=tcp&flow=xtls-rprx-vision#%E6%97%A5%E6%9C%AC")
        self.b['set_setting']("proxy_pro_nodes", json.dumps([
            {"id": "px", "name": "Pro 节点", "link": vless, "local_port": 10808}]))
        self.b['set_setting']("proxy_emby_node", "pro:px")
        await self.b['save_proxy_nodes']({"nodes": [self._node()]})
        self.assertEqual(self.b['get_setting']("proxy_emby_node"), "pro:px")

    async def test_endpoint_saves_choice_and_rejects_unknown(self):
        self.b['set_setting']("proxy_nodes", json.dumps([self._node()]))
        result = await self.b['set_proxy_emby']({"node": "us1"})
        self.assertTrue(result["ok"])
        self.assertEqual(self.b['get_setting']("proxy_emby_node"), "us1")
        self.assertIn("美国节点", result["emby_label"])
        with self.assertRaises(Exception) as ctx:
            await self.b['set_proxy_emby']({"node": "nope"})
        self.assertIn("不存在", str(ctx.exception))


class NotificationEgressTests(unittest.IsolatedAsyncioTestCase):
    """通知出口：默认跟全局，可直连或指定节点；发送时真正把代理交给 httpx。"""

    def setUp(self):
        self.b = load_backend()

    async def asyncTearDown(self):
        self.b['conn'].close()

    def _node(self, node_id="us1", name="美国节点", port=1080):
        return {"id": node_id, "name": name, "type": "socks5",
                "host": "127.0.0.1", "port": port, "user": "", "pass": ""}

    async def test_default_follows_global(self):
        self.b['set_setting']("proxy_nodes", json.dumps([self._node()]))
        self.b['set_setting']("proxy_active", "us1")
        self.assertEqual(self.b['notify_egress_choice'](), "follow")
        self.assertEqual(self.b['notify_egress_url'](), "socks5://127.0.0.1:1080")
        self.assertIn("美国节点", self.b['notify_egress_label']())

    async def test_direct_and_specific_node(self):
        nodes = [self._node("us1", "美国节点", 1080), self._node("jp1", "日本节点", 1081)]
        self.b['set_setting']("proxy_nodes", json.dumps(nodes))
        self.b['set_setting']("proxy_active", "us1")
        self.b['set_setting']("proxy_notify_node", "direct")
        self.assertEqual(self.b['notify_egress_url'](), "")
        self.b['set_setting']("proxy_notify_node", "jp1")
        self.assertEqual(self.b['notify_egress_url'](), "socks5://127.0.0.1:1081")
        self.assertIn("日本节点", self.b['notify_egress_label']())

    async def test_missing_node_fails_loudly(self):
        self.b['set_setting']("proxy_notify_node", "gone")
        with self.assertRaises(ValueError) as ctx:
            self.b['notify_egress_url']()
        self.assertIn("通知出口节点已失效", str(ctx.exception))

    async def test_bark_and_tg_send_use_selected_proxy(self):
        self.b['set_setting']("proxy_nodes", json.dumps([self._node()]))
        self.b['set_setting']("proxy_active", "us1")
        self.b['set_setting']("notify_bark", "https://api.day.app/test")
        self.b['set_setting']("notify_bt", "123:token")
        self.b['set_setting']("notify_bc", "456")
        self.b['bark_icon_url'] = lambda: ""
        calls = []

        class Response:
            def raise_for_status(self):
                return None
            def json(self):
                return {"code": 200}

        class Client:
            def __init__(self, **kwargs):
                calls.append(kwargs)
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, *args, **kwargs):
                return Response()

        self.b['httpx'] = SimpleNamespace(AsyncClient=Client)
        self.assertTrue(await self.b['_send_bark_notify']("标题", "正文"))
        self.assertTrue(await self.b['_send_tg_notify']("标题", "正文"))
        self.assertEqual([call.get("proxy") for call in calls],
                         ["socks5://127.0.0.1:1080", "socks5://127.0.0.1:1080"])

    async def test_notification_error_masks_proxy_credentials(self):
        text = self.b['_notification_test_error'](
            RuntimeError("socks5://user:pass@127.0.0.1:1080 failed"))
        self.assertNotIn("user:pass", text)
        self.assertIn("[代理已隐藏]", text)


class SkillMaintenanceGateTests(unittest.TestCase):
    def test_scheduled_distill_and_upload_stop_when_learning_is_off(self):
        b = load_backend()
        values = {'flock_learning_enabled': '0', 'flock_learning_unlimited': '0',
                  'flock_deep_learning_enabled': '0'}
        b['get_setting'] = lambda key, default=None: values.get(key, default)
        self.assertFalse(b['_skill_maintenance_allowed']())
        values['flock_learning_enabled'] = '1'
        self.assertTrue(b['_skill_maintenance_allowed']())
