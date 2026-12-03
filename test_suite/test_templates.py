"""规则/任务模板导出：去掉群 ID、凭据和本地 AI 线路；导入后强制停用并等待重新选群。"""
import json
import unittest

from test_backend import HTTPException, load_backend


class TemplateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.conn = self.b['conn']

    def tearDown(self):
        self.conn.close()

    async def task(self, **changes):
        values = dict(name='分享签到', type='signin', target='@dummy', command='/start',
                      win_start='08:00', win_end='12:00')
        values.update(changes)
        return (await self.b['create_auto'](self.b['AutoIn'](**values)))['id']

    async def rule(self, **changes):
        values = dict(keywords='签到', action='reply', value='收到')
        values.update(changes)
        return (await self.b['create_rule'](self.b['RuleIn'](**values)))['id']

    def row(self, table, rid):
        return self.conn.execute(f'SELECT * FROM {table} WHERE id=?', (rid,)).fetchone()

    async def test_task_export_removes_groups_target_credentials_and_ai(self):
        aid = await self.task(target='-1009876543210', groups='-1001234567890')
        self.conn.execute(
            'UPDATE automations SET cc_username=?, cc_email=?, cc_last_code=?, ai_provider_ids=?, '
            'ai_flock_provider_ids=? WHERE id=?',
            ('owner', 'owner@example.com', '123456', '1,2', '3', aid),
        )
        self.conn.commit()
        tpl = self.b['_automation_template'](self.row('automations', aid))
        data = tpl['data']
        self.assertEqual(tpl['kind'], 'automation')
        self.assertEqual(data['groups'], '')
        self.assertEqual(data['target'], '')
        self.assertEqual(data['cc_username'], '')
        self.assertEqual(data['cc_email'], '')
        self.assertEqual(data['cc_last_code'], '')
        self.assertEqual(data['ai_provider_ids'], '')
        self.assertEqual(data['ai_flock_provider_ids'], '')
        self.assertEqual(data['enabled'], 0)
        self.assertTrue({'groups', 'target', 'credentials', 'ai'} <= set(tpl['needs']))

    async def test_custom_export_strips_nested_group_ids(self):
        trigger = json.dumps({'mode': 'group', 'groups': ['-1001234567890'], 'text': '签到'})
        steps = json.dumps([{'t': 'send', 'to': '-1009999999999', 'text': 'hi'}])
        aid = await self.task(name='自定义', type='custom', target='@bot', command='',
                              custom_trigger=trigger, custom_steps=steps)
        tpl = self.b['_automation_template'](self.row('automations', aid))
        clean_trigger = json.loads(tpl['data']['custom_trigger'])
        clean_steps = json.loads(tpl['data']['custom_steps'])
        self.assertEqual(clean_trigger['groups'], [])
        self.assertEqual(clean_trigger['text'], '签到')
        self.assertEqual(clean_steps[0]['to'], '')
        self.assertEqual(tpl['data']['target'], '@bot')

    async def test_rule_export_hides_group_scope(self):
        rid = await self.rule(groups='-1001234567890,-1009999999999')
        tpl = self.b['_rule_template'](self.row('rules', rid))
        self.assertEqual(tpl['kind'], 'rule')
        self.assertEqual(tpl['data']['groups'], '')
        self.assertEqual(tpl['data']['enabled'], 0)
        self.assertEqual(tpl['needs'], ['groups'])

    async def test_rule_import_forces_disabled_and_empty_groups(self):
        rid = await self.rule(groups='-1001234567890')
        tpl = self.b['_rule_template'](self.row('rules', rid))
        tpl['data']['groups'] = '-1007777777777'
        tpl['data']['enabled'] = 1
        result = await self.b['import_template'](self.b['TemplateImportIn'](template=tpl))
        row = self.row('rules', result['id'])
        self.assertEqual(row['groups'], '')
        self.assertEqual(row['enabled'], 0)
        self.assertEqual(result['kind'], 'rule')

    async def test_automation_import_clears_sensitive_fields(self):
        aid = await self.task(target='-1009876543210', groups='-1001234567890')
        self.conn.execute(
            'UPDATE automations SET cc_username=?, cc_email=?, cc_last_code=?, ai_provider_ids=? WHERE id=?',
            ('owner', 'owner@example.com', '123456', '1', aid),
        )
        self.conn.commit()
        tpl = self.b['_automation_template'](self.row('automations', aid))
        tpl['data']['target'] = '-1005555555555'
        tpl['data']['groups'] = '-1006666666666'
        tpl['data']['enabled'] = 1
        result = await self.b['import_template'](self.b['TemplateImportIn'](template=tpl))
        row = self.row('automations', result['id'])
        self.assertEqual(row['target'], '')
        self.assertEqual(row['groups'], '')
        self.assertEqual(row['cc_username'], '')
        self.assertEqual(row['cc_email'], '')
        self.assertEqual(row['cc_last_code'], '')
        self.assertEqual(row['ai_provider_ids'], '')
        self.assertEqual(row['enabled'], 0)
        self.assertIn('groups', result['needs'])

    async def test_custom_import_replaces_removed_destinations_with_target(self):
        trigger = json.dumps({'mode': 'group', 'groups': ['-1001234567890'], 'text': '签到'})
        steps = json.dumps([{'t': 'send', 'to': '-1009999999999', 'text': 'hi'}])
        aid = await self.task(name='自定义', type='custom', target='@bot', command='',
                              custom_trigger=trigger, custom_steps=steps)
        tpl = self.b['_automation_template'](self.row('automations', aid))
        result = await self.b['import_template'](self.b['TemplateImportIn'](template=tpl))
        row = self.row('automations', result['id'])
        self.assertEqual(row['enabled'], 0)
        self.assertEqual(row['target'], '@bot')
        self.assertEqual(json.loads(row['custom_trigger'])['groups'], [])
        self.assertEqual(json.loads(row['custom_steps'])[0]['to'], 'target')

    async def test_cc_import_skips_enabled_only_validation(self):
        aid = await self.task(name='CC', type='cc_register', target='@bot', command='/start',
                              cc_username='owner', cc_email='owner@example.com', groups='-1001234567890')
        tpl = self.b['_automation_template'](self.row('automations', aid))
        result = await self.b['import_template'](self.b['TemplateImportIn'](template=tpl))
        row = self.row('automations', result['id'])
        self.assertEqual(row['enabled'], 0)
        self.assertEqual(row['cc_username'], '')
        self.assertEqual(row['groups'], '')

    async def test_reject_broken_custom_template(self):
        trigger = json.dumps({'mode': 'group', 'groups': ['-1001234567890'], 'text': '签到'})
        steps = json.dumps([{'t': 'send', 'to': '@bot', 'text': 'hi'}])
        aid = await self.task(name='自定义', type='custom', target='@bot', command='',
                              custom_trigger=trigger, custom_steps=steps)
        tpl = self.b['_automation_template'](self.row('automations', aid))
        tpl['data']['custom_steps'] = '[坏掉的 JSON'
        with self.assertRaises(HTTPException) as ctx:
            await self.b['import_template'](self.b['TemplateImportIn'](template=tpl))
        self.assertEqual(ctx.exception.status_code, 400)

    async def test_reject_foreign_json(self):
        with self.assertRaises(HTTPException) as ctx:
            await self.b['import_template'](self.b['TemplateImportIn'](template={'hello': 'world'}))
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == '__main__':
    unittest.main()
