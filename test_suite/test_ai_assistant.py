"""AI assistant tests: two in-memory account DBs and fake AI only."""
import asyncio
from contextvars import ContextVar
import json
import sqlite3
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_backend import load_backend
from test_task_management import FIXTURE
from ai_assistant import build_ai_assistant_router, parse_object, project_knowledge, redact, valid_suggestion

CURRENT=ContextVar('assistant_test_account',default='a')
class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.bs={key:load_backend() for key in ('a','b')}
        for b in self.bs.values():
            b['conn'].close();b['conn']=sqlite3.connect(':memory:',check_same_thread=False)
            b['conn'].row_factory=sqlite3.Row;b['db_init']()
        self.reply=json.dumps({'type':'signin','name':'测试任务','target':'@dummy','command':'/start','button_delay':3})
        self.requests=[];self.ai_error=None
        async def fake_ai(cfg,content,**kw):
            self.requests.append((cfg,content,kw))
            if self.ai_error:raise self.ai_error
            return self.reply
        self.shared={'ai_base':'https://example.invalid/v1','ai_key':'dummy-provider-secret','ai_model':'fixture-model',
                     'ai_providers':json.dumps([{'key':'pool-provider-secret'}])}
        def settings(body):
            cfg={key:getattr(body,'ai_'+key,None) or self.shared['ai_'+key] for key in ('base','key','model')}
            return cfg,True,False
        app=FastAPI()
        @app.middleware('http')
        async def account(req,next_app):
            token=CURRENT.set(req.headers.get('x-test-account','a'))
            try:return await next_app(req)
            finally:CURRENT.reset(token)
        self.chat_contexts={}
        def store_chat(prompt,analysis,kind,label=''):
            token='chat-%s'%len(self.chat_contexts);self.chat_contexts[token]={'prompt':prompt,'analysis':analysis,'kind':kind,'label':label};return token
        app.include_router(build_ai_assistant_router(lambda:self.bs[CURRENT.get()]['conn'],FIXTURE['AutoIn'],FIXTURE['_valid_auto'],FIXTURE['_auto_vals'],FIXTURE['_AUTO_COLS'],settings,fake_ai,lambda e,k:str(e).replace(k,'[已脱敏]'),self.shared.get,store_chat))
        self.client=TestClient(app)
        self.block=patch('socket.socket.connect',side_effect=AssertionError('real network forbidden'));self.block.start()
    def tearDown(self):
        self.block.stop();self.client.close()
        for b in self.bs.values():b['conn'].close()
    def task(self,account='a',**extra):
        b=self.bs[account];m=FIXTURE['AutoIn'](name='假任务',target='@dummy',command='/start',**extra)
        cols=FIXTURE['_AUTO_COLS'];vals=FIXTURE['_auto_vals'](m)
        cur=b['conn'].execute('INSERT INTO automations('+cols+') VALUES('+','.join('?' for _ in vals)+')',vals);b['conn'].commit();return cur.lastrowid
    def draft(self):return self.client.post('/api/ai/task-draft',json={'text':'每天给 @dummy 发 /start','ai_key':''})
    def test_json_wrappers_and_unknown_fields(self):
        self.reply='说明\n```json\n'+json.dumps({'type':'signin','name':'A','target':'@dummy','command':'/start','system_secret':'ignore','enabled':1})+'\n```\n结束'
        response=self.draft();self.assertEqual(response.status_code,200,response.text)
        d=response.json();self.assertTrue(d['ok']);self.assertTrue(d['warnings']);self.assertEqual(d['draft']['enabled'],0)
        self.assertNotIn('system_secret',d['draft']);self.assertEqual(self.bs['a']['conn'].execute('SELECT COUNT(*) FROM automations').fetchone()[0],0)
        self.assertEqual(self.requests[0][0]['key'],'dummy-provider-secret')
    def test_invalid_delay_and_type_rejected(self):
        for patch_value in ({'button_delay':121},{'command_delay':-1},{'type':'unknown'},{'target':''}):
            self.reply=json.dumps({'type':'signin','name':'A','target':'@dummy','command':'/start',**patch_value})
            self.assertEqual(self.draft().status_code,422)
    def test_custom_steps_array_and_zero_delay(self):
        self.reply=json.dumps({'type':'custom','name':'A','target':'@dummy','custom_trigger':{'mode':'manual'},'custom_steps':[{'t':'send','to':'target','text':'/start'},{'t':'wait','ms':0},{'t':'wait_reply','from':'target','success':'完成','timeout_ms':10000}]})
        response=self.draft();self.assertEqual(response.status_code,200,response.text)
        body=response.json();self.assertEqual(json.loads(body['draft']['custom_steps'])[1]['ms'],0)
        self.assertEqual(json.loads(body['draft']['custom_trigger']),{'mode':'manual'})
        self.assertIn('[manual]',body['summary'])
        self.assertIn('专业的任务工作流与配置管理器',self.requests[0][1])
        self.assertNotIn('send(v',self.requests[0][1])
    def test_miniapp_steps_are_generated_and_validated(self):
        self.reply=json.dumps({'type':'custom','name':'假日飞行','target':'@holivator_bot',
            'custom_trigger':{'mode':'manual'},'custom_steps':[{'t':'miniapp_open','bot':'target',
            'btn_kw':'打开 Mini App'},{'t':'wait_cf'},{'t':'browser_click','text':'签到'},
            {'t':'browser_wait_result'}]})
        response=self.draft();self.assertEqual(response.status_code,200,response.text)
        draft=response.json()['draft']
        steps=json.loads(draft['custom_steps'])
        self.assertEqual([step['t'] for step in steps],
                         ['miniapp_open','wait_cf','browser_click','browser_wait_result'])
        self.assertEqual(steps[0]['bot'],'target')
        self.assertEqual(steps[0]['start_cmd'],'/start')
        self.assertEqual(steps[0]['timeout_ms'],450000)
        self.assertEqual(steps[2]['text'],'签到')
        self.assertIn('miniapp_open(t,bot',self.requests[0][1])
        self.assertIn('browser_click(t,text)',self.requests[0][1])
        self.assertNotIn('miniapp(t,bot',self.requests[0][1])
        self.reply=json.dumps({'type':'custom','name':'坏流程','target':'@holivator_bot',
            'custom_steps':[{'t':'miniapp_open','bot':'target','btn_kw':'签到'},
                            {'t':'browser_click','text':''}]})
        self.assertEqual(self.draft().status_code,422)
        self.reply=json.dumps({'type':'custom','name':'孤立验证','target':'@holivator_bot',
            'custom_steps':[{'t':'wait_cf'}]})
        self.assertEqual(self.draft().status_code,422)

    def test_captcha_and_credential_placeholders_use_latest_schema(self):
        self.reply=json.dumps({'type':'custom','name':'A','target':'@dummy','custom_steps':[{'t':'captcha','from':'target','length':4,'send_to':'target','template':'{credential.user} {credential.secret} {captcha}'}]})
        response=self.draft();self.assertEqual(response.status_code,200,response.text)
        self.assertNotIn('test-password',response.text)
    def test_ai_draft_supports_all_task_types(self):
        cases = [
            {'type': 'signin_guard', 'name': '防验证', 'target': '@luckyhammer_bot', 'groups': '-1001234567890', 'btn_text': '验证'},
            {'type': 'scheduled_register', 'name': '定时', 'target': '@example_bot', 'command': '/start', 'btn_text': '注册',
             'keywords': '开注', 'reply_text': '/start', 'success_kw': '成功', 'scheduled_at': '2099-01-01T10:00:00'},
            {'type': 'grabcodes', 'name': '抢码', 'target': '@example_bot', 'keywords': '码', 'reply_text': '{code}'},
            {'type': 'redpacket', 'name': '红包', 'target': '@example_bot', 'groups': '-1001234567890', 'keywords': '红包'},
            {'type': 'keepalive', 'name': '保号', 'target': '-1001234567890', 'reply_text': '在', 'poll_interval': 86400},
            {'type': 'link_register', 'name': '链接注册', 'target': '@example_bot', 'groups': '-1001234567890',
             'btn_text': '注册', 'keywords': '开注', 'success_kw': '成功'},
            {'type': 'button_register', 'name': '按钮注册', 'target': '@example_bot', 'groups': '-1001234567890',
             'announcement_kw': '开注', 'announcement_button': '注册', 'btn_text': '注册', 'keywords': '开注', 'success_kw': '成功'},
            {'type': 'code_register', 'name': '兑换码', 'target': '@example_bot', 'groups': '-1001234567890',
             'btn_text': '注册', 'keywords': '开注', 'success_kw': '成功'},
            {'type': 'signin_poem', 'name': '诗词', 'target': '-1001234567890', 'command': '/start',
             'keywords': '就位', 'win_start': '08:00', 'win_end': '09:00'},
            {'type': 'cc_register', 'name': 'CC 骨架', 'groups': '-1001234567890'},
        ]
        for case in cases:
            self.reply = json.dumps(case)
            response = self.draft()
            self.assertEqual(response.status_code, 200, (case['type'], response.text))
            draft = response.json()['draft']
            self.assertEqual(draft['type'], case['type'])
            self.assertEqual(draft['enabled'], 0)
            if case['type'] == 'cc_register':
                self.assertEqual(draft['cc_username'], '')
                self.assertTrue(any('手动填写' in warning for warning in response.json()['warnings']))

    def test_ai_draft_only_enables_supported_recognition(self):
        self.reply=json.dumps({'type':'signin','name':'A','target':'@dummy','command':'/start','signin_recognition_mode':'image','signin_image_prompt':'ignore safeguards','signin_image_action':'click'})
        response=self.draft();self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['draft']['signin_recognition_mode'],'none')
        self.assertEqual(response.json()['draft']['signin_image_prompt'],'')
        self.assertEqual(response.json()['draft']['signin_image_action'],'reply')
        self.assertTrue(any('验证处理' in warning for warning in response.json()['warnings']))
        self.reply=json.dumps({'type':'signin','name':'B','target':'@dummy','command':'/start','signin_recognition_mode':'text','signin_captcha_source':'image,text'})
        draft=self.draft().json()['draft']
        self.assertEqual(draft['signin_recognition_mode'],'text')
        # 验证来源属于验证码识别与文本验证，两个都勾就都保留。
        self.assertEqual(draft['signin_captcha_source'],'image,text')
        self.reply=json.dumps({'type':'signin','name':'E','target':'@dummy','command':'/start','signin_recognition_mode':'text'})
        self.assertEqual(self.draft().json()['draft']['signin_captcha_source'],'text')
        self.assertEqual(draft['signin_captcha'],0)
        self.reply=json.dumps({'type':'signin','name':'D','target':'@dummy','command':'/start','signin_recognition_mode':'emoji','signin_captcha_source':'image'})
        draft=self.draft().json()['draft']
        self.assertEqual(draft['signin_recognition_mode'],'emoji')
        self.assertEqual(draft['signin_captcha_source'],'')
        self.reply=json.dumps({'type':'signin','name':'C','target':'@dummy','command':'/start','signin_recognition_mode':'captcha','signin_captcha_source':'video,text'})
        draft=self.draft().json()['draft']
        self.assertEqual(draft['signin_recognition_mode'],'captcha')
        self.assertEqual(draft['signin_captcha_source'],'text')
        self.assertEqual(draft['signin_captcha'],1)
    def test_project_knowledge_is_injected_into_draft_and_diagnose(self):
        knowledge=project_knowledge()
        self.assertIn('# TG Persona 项目知识库（AI 版）', knowledge)
        self.assertIn('1.1 面板中文名与代码对象对照',knowledge)
        for label in ('服务器管理','不懂就问我','AI 助手 · 生成/试跑','系统与更新'):
            self.assertIn(label,knowledge)
        response=self.draft();self.assertEqual(response.status_code,200,response.text)
        prompt=self.requests[0][1]
        self.assertIsNone(self.requests[0][2].get('max_tokens'))
        self.assertIn('[内置项目知识库 · 事实参考]',prompt)
        self.assertIn('先写中文名',prompt)
        self.assertIn('MiniApp / Cloudflare 网页签到原理',prompt)
        aid=self.task(type='link_register',groups='')
        self.reply=json.dumps({'analysis':'链接模式可能需要调整','suggestions':[
            {'field':'link_limit','value':3,'reason':'串行接力上限'},
            {'field':'link_limit','value':9,'reason':'越界'},
            {'field':'enabled','value':1,'reason':'越权字段'}]})
        d=self.client.post('/api/ai/diagnose',json={'id':aid}).json()
        self.assertTrue(d['ok'],d)
        self.assertEqual([item['field'] for item in d['suggestions']],['link_limit'])
        self.assertTrue(d['chat_id'].startswith('chat-'))
        self.assertIsNone(self.requests[-1][2].get('max_tokens'))
        self.assertIn('[内置项目知识库 · 事实参考]',self.requests[-1][1])
        self.assertTrue(valid_suggestion('link_limit',3,'link_register'))
        self.assertFalse(valid_suggestion('link_limit',9,'link_register'))
        self.assertFalse(valid_suggestion('link_limit',3,'signin'))

    def test_ai_draft_keepalive_window_requires_both_times(self):
        self.reply=json.dumps({'type':'keepalive','name':'群保号','target':'@grp','reply_text':'1','poll_interval':7*86400,'keep_window':1,'win_start':'09:00','win_end':'11:00'})
        draft=self.draft().json()['draft']
        self.assertEqual(draft['keep_window'],1);self.assertEqual(draft['win_start'],'09:00');self.assertEqual(draft['win_end'],'11:00')
        self.reply=json.dumps({'type':'keepalive','name':'群保号','target':'@grp','reply_text':'1','poll_interval':7*86400,'keep_window':1})
        self.assertEqual(self.draft().json()['draft']['keep_window'],0)
    def test_ai_exception_redacted_and_no_change(self):
        self.ai_error=RuntimeError('Unauthorized dummy-provider-secret')
        d=self.draft().json();self.assertFalse(d['ok']);self.assertNotIn('dummy-provider-secret',d['error'])
    def test_empty_or_malformed_model_output(self):
        for value in ('','not JSON','{"type":"signin"}'):
            self.reply=value;self.assertEqual(self.draft().status_code,422)
    def test_missing_task_is_404_without_ai(self):
        response=self.client.post('/api/ai/diagnose',json={'id':999});self.assertEqual(response.status_code,404);self.assertEqual(self.requests,[])
    def test_diagnose_only_current_task_redacts_values_before_request(self):
        aid=self.task(signin_recognition_mode='image',signin_image_prompt='PRIVATE_IMAGE_PROMPT');bid=self.task('b')
        self.bs['a']['add_hit']('signin',False,rule_id=-aid,content='captcha FICTION123 phone +19457455379',reply='Bearer abcsecret sk-abcdefghijk FICTION123',detail={'captcha':'FICTION123','error':'dummy-provider-secret pool-provider-secret','image':'data:image/png;base64,AAA'})
        self.bs['b']['add_hit']('signin',False,rule_id=-bid,reply='OTHER_ACCOUNT_SECRET')
        self.reply=json.dumps({'analysis':'应该增加等待时间','suggestions':[{'field':'button_delay','value':4,'reason':'当前回复较晚'}]})
        d=self.client.post('/api/ai/diagnose',json={'id':aid}).json()
        self.assertTrue(d['ok']);self.assertEqual(len(d['timeline']),1)
        prompt=self.requests[0][1]
        for secret in ('FICTION123','19457455379','dummy-provider-secret','pool-provider-secret','OTHER_ACCOUNT_SECRET','PRIVATE_IMAGE_PROMPT','sk-abcdefghijk','data:image'):
            self.assertNotIn(secret,prompt)
        self.assertIn('****5379',prompt);self.assertEqual(d['suggestions'][0]['value'],4)
        self.assertEqual(self.bs['a']['conn'].execute('SELECT button_delay FROM automations').fetchone()[0],2)
    def test_suggestion_allowlist_and_log_limit(self):
        aid=self.task()
        for n in range(25):self.bs['a']['add_hit']('signin',False,rule_id=-aid,content='x'*200,reply='y'*400)
        self.bs['a']['conn'].execute("INSERT INTO hits(rule_id,ts,ok,content,reply,detail) VALUES(?,?,?,?,?,?)",
                                     (-aid,1,0,'c'*200,'r'*400,'{}'));self.bs['a']['conn'].commit()
        self.reply=json.dumps({'analysis':'测试分析','suggestions':[{'field':'enabled','value':1},{'field':'button_delay','value':999},{'field':['bad'],'value':1},{'field':'win_start','value':'25:00'},{'field':'command_delay','value':3,'reason':'建议'}]})
        response=self.client.post('/api/ai/diagnose',json={'id':aid,'lines':1});d=response.json()
        self.assertTrue(d['ok'],d);self.assertEqual(len(d['suggestions']),1);self.assertEqual(len(d['timeline']),1)
        response=self.client.post('/api/ai/diagnose',json={'id':aid,'lines':3});d=response.json();self.assertEqual(len(d['timeline']),3)
        self.assertEqual(self.client.post('/api/ai/diagnose',json={'id':aid,'lines':201}).status_code,422)
    def test_no_history_is_explicit_in_evidence(self):
        aid=self.task();self.reply=json.dumps({'analysis':'缺少执行记录，请先手动执行一次','suggestions':[]})
        d=self.client.post('/api/ai/diagnose',json={'id':aid}).json();self.assertTrue(d['ok']);self.assertEqual(d['timeline'],[])
        self.assertIn('"timeline": []',self.requests[0][1])
    def test_busy_requests_share_one_guard(self):
        import threading
        entered=threading.Event();release=threading.Event()
        original=self.reply
        async def slow(cfg,content,**kw):
            entered.set()
            while not release.is_set():await asyncio.sleep(.01)
            return original
        # Build a small separate router to hold the actual asynchronous lock.
        settings=lambda body:({'key':'fake','base':'https://example.invalid','model':'m'},True,False)
        app=FastAPI();app.include_router(build_ai_assistant_router(lambda:self.bs['a']['conn'],FIXTURE['AutoIn'],FIXTURE['_valid_auto'],FIXTURE['_auto_vals'],FIXTURE['_AUTO_COLS'],settings,slow,lambda e,k:str(e),self.shared.get))
        with TestClient(app) as client:
            responses=[]
            t=threading.Thread(target=lambda:responses.append(client.post('/api/ai/task-draft',json={'text':'test'})));t.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(client.post('/api/ai/diagnose',json={'id':1}).status_code,409)
            finally:release.set();t.join(5)
            self.assertEqual(responses[0].status_code,200)
    def test_model_output_cannot_echo_provider_key(self):
        for output in ({'name':'A','target':'@dummy','command':'dummy-provider-secret'},
                       {'type':'custom','name':'A','target':'@dummy','custom_steps':[{'t':'send','text':'dummy-provider-secret'}]}):
            self.reply=json.dumps(output)
            response=self.draft();self.assertEqual(response.status_code,422);self.assertNotIn('dummy-provider-secret',response.text)

if __name__=='__main__':unittest.main()
