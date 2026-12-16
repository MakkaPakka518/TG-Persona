"""Encrypted whole-panel migration packages; temporary files only."""
from pathlib import Path
import json
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app import data_migration as migration
def database(path, statements):
    db=sqlite3.connect(path)
    try:
        for sql,args in statements: db.execute(sql,args)
        db.commit()
    finally: db.close()


class DataMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='tg-migration-');self.base=Path(self.tmp.name);self.data=self.base/'data';self.data.mkdir()
        self.aid='a'*32
        database(self.data/'config.db',[("CREATE TABLE accounts(id TEXT PRIMARY KEY,label TEXT,created_at INTEGER)",()),("INSERT INTO accounts VALUES(?,?,?)",('default','默认',1)),("INSERT INTO accounts VALUES(?,?,?)",(self.aid,'小号',2)),("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)",()),("INSERT INTO settings VALUES(?,?)",('ai_key','SECRET-FIXTURE'))])
        directory=self.data/'accounts'/self.aid;directory.mkdir(parents=True)
        database(directory/'config.db',[("CREATE TABLE automations(id INTEGER PRIMARY KEY,name TEXT)",()),("INSERT INTO automations VALUES(?,?)",(1,'任务'))])
        database(self.data/'tg.session',[("CREATE TABLE sessions(dc_id INTEGER)",()),("INSERT INTO sessions VALUES(?)",(1,))])
        database(directory/'tg.session',[("CREATE TABLE sessions(dc_id INTEGER)",()),("INSERT INTO sessions VALUES(?)",(2,))])
        (self.data/'avatar.jpg').write_bytes(b'avatar')
        (self.data/'skill.md').write_text('- root style')
        (directory/'skill.md').write_text('- account style')

    def tearDown(self): self.tmp.cleanup()

    def test_encrypted_round_trip_includes_all_accounts_and_secrets(self):
        package,export_work=migration.create_package(self.base,self.data,[self.aid],'1.16.1','backup-password')
        self.assertTrue(package.read_bytes().startswith(migration.MAGIC));self.assertNotIn(b'SECRET-FIXTURE',package.read_bytes())
        with self.assertRaisesRegex(ValueError,'密码错误'):
            migration.stage_package(self.base,package,'wrong-password','1.16.1')
        restore_id,preview,stage=migration.stage_package(self.base,package,'backup-password','1.16.1')
        self.assertEqual((preview['accounts'],preview['files']),(2,7));self.assertTrue((stage/'new/data/accounts'/self.aid/'tg.session').is_file());self.assertTrue((stage/'new/data/accounts'/self.aid/'skill.md').is_file())
        tampered=self.base/'tampered.tgp';changed=bytearray(package.read_bytes());changed[-20]^=1;tampered.write_bytes(changed)
        with self.assertRaisesRegex(ValueError,'密码错误|损坏'): migration.stage_package(self.base,tampered,'backup-password','1.16.1')
        self.assertFalse(migration._allowed('../data/config.db'));self.assertFalse(migration._allowed('data/accounts/bad/config.db'))
        shutil.rmtree(export_work);shutil.rmtree(stage)

    def test_mimic_style_and_distill_state_migration_round_trip(self):
        directory=self.data/'accounts'/self.aid
        database(directory/'config.db',[
            ("CREATE TABLE mimic_profiles(tg_id TEXT PRIMARY KEY,profile TEXT,sample_count INTEGER,last_sample_id INTEGER,updated_at INTEGER)",()),
            ("INSERT INTO mimic_profiles VALUES(?,?,?,?,?)",('owner','- 旧画像：爱用短句',20,10,123456)),
            ("CREATE TABLE mimic_samples(id INTEGER PRIMARY KEY,text TEXT,created_at INTEGER)",()),
            ("INSERT INTO mimic_samples VALUES(?,?,?)",(1,'蒸馏用号主样本',123456)),
            ("CREATE TABLE mimic_auto_state(tg_id TEXT PRIMARY KEY,cursor INTEGER,last_run_at INTEGER,last_error TEXT)",()),
            ("INSERT INTO mimic_auto_state VALUES(?,?,?,?)",('owner',1,123456,'')),
            ("CREATE TABLE owner_persona(id TEXT PRIMARY KEY,profile TEXT,persona_json TEXT,mbti TEXT,zodiac TEXT,corrections TEXT,updated_at INTEGER,source_chars INTEGER)",()),
            ("INSERT INTO owner_persona VALUES(?,?,?,?,?,?,?,?)",('owner','- 号主自画像','{}','INFP','金牛','别用波浪号',123456,88)),
            ("CREATE TABLE chat_message_archive(id INTEGER PRIMARY KEY,chat_id TEXT,text TEXT,created_at INTEGER)",()),
            ("INSERT INTO chat_message_archive VALUES(?,?,?,?)",(1,'-1','归档消息',123456)),
        ])
        package,work=migration.create_package(self.base,self.data,[self.aid],'2.9.38','backup-password')
        _,_,stage=migration.stage_package(self.base,package,'backup-password','2.9.38')
        restored=sqlite3.connect(stage/'new/data/accounts'/self.aid/'config.db')
        try:
            self.assertEqual(restored.execute("SELECT profile,sample_count FROM mimic_profiles WHERE tg_id='owner'").fetchone(),('- 旧画像：爱用短句',20))
            self.assertEqual(restored.execute("SELECT text FROM mimic_samples").fetchone()[0],'蒸馏用号主样本')
            self.assertEqual(restored.execute("SELECT cursor FROM mimic_auto_state WHERE tg_id='owner'").fetchone()[0],1)
            self.assertEqual(restored.execute("SELECT corrections FROM owner_persona WHERE id='owner'").fetchone()[0],'别用波浪号')
            self.assertEqual(restored.execute("SELECT text FROM chat_message_archive").fetchone()[0],'归档消息')
        finally: restored.close()
        shutil.rmtree(work);shutil.rmtree(stage)

    def test_skill_five_mib_migration_boundary(self):
        skill=self.data/'skill.md';skill.write_bytes(b'A'*migration.SKILL_MAX_BYTES)
        package,work=migration.create_package(self.base,self.data,[self.aid],'1.16.1','backup-password')
        _,_,stage=migration.stage_package(self.base,package,'backup-password','1.16.1')
        self.assertEqual((stage/'new/data/skill.md').stat().st_size,migration.SKILL_MAX_BYTES)
        shutil.rmtree(work);shutil.rmtree(stage)
        skill.write_bytes(b'A'*(migration.SKILL_MAX_BYTES+1))
        with self.assertRaisesRegex(ValueError,'5MiB'):migration.create_package(self.base,self.data,[self.aid],'1.16.1','backup-password')

    def test_knowledge_migration_preserves_default_and_per_account_override(self):
        (self.base/'knowledge.md').write_text('# 内置知识',encoding='utf-8')
        knowledge=self.data/'accounts'/self.aid/'knowledge.md';knowledge.write_text('# 手动知识',encoding='utf-8')
        (self.data/'study.md').write_text('# 根账号学习',encoding='utf-8')
        (self.data/'accounts'/self.aid/'study.md').write_text('# 小号群氛围',encoding='utf-8')
        package,work=migration.create_package(self.base,self.data,[self.aid],'1.19.4','backup-password')
        _,_,stage=migration.stage_package(self.base,package,'backup-password','1.19.4')
        self.assertEqual((stage/'new/data/knowledge.md').read_text(),'# 内置知识')
        self.assertEqual((stage/'new/data/accounts'/self.aid/'knowledge.md').read_text(),'# 手动知识')
        self.assertEqual((stage/'new/data/study.md').read_text(),'# 根账号学习')
        self.assertEqual((stage/'new/data/accounts'/self.aid/'study.md').read_text(),'# 小号群氛围')
        self.assertEqual((stage/'new/data/knowledge.md').stat().st_mode&0o777,0o600)
        shutil.rmtree(work);shutil.rmtree(stage)
        knowledge.write_bytes(b'A'*(migration.SKILL_MAX_BYTES+1))
        with self.assertRaisesRegex(ValueError,'knowledge.md'):migration.create_package(self.base,self.data,[self.aid],'1.19.4','backup-password')

    def test_auto_knowledge_round_trip_for_default_and_secondary_account(self):
        for directory, text in ((self.data, '默认账号自动知识'), (self.data/'accounts'/self.aid, '小号自动知识')):
            (directory/'knowledge-auto.md').write_text(text, encoding='utf-8')
        package, work = migration.create_package(self.base,self.data,[self.aid],'1.27.30','backup-password')
        _, _, stage = migration.stage_package(self.base,package,'backup-password','1.27.30')
        self.assertEqual((stage/'new/data/knowledge-auto.md').read_text(encoding='utf-8'), '默认账号自动知识')
        self.assertEqual((stage/'new/data/accounts'/self.aid/'knowledge-auto.md').read_text(encoding='utf-8'), '小号自动知识')
        shutil.rmtree(work); shutil.rmtree(stage)
        (self.data/'knowledge-auto.md').write_bytes(b'A'*(migration.SKILL_MAX_BYTES+1))
        with self.assertRaisesRegex(ValueError,'knowledge-auto.md'):
            migration.create_package(self.base,self.data,[self.aid],'1.27.30','backup-password')

    def test_startup_swap_success_and_failed_boot_rollback(self):
        package,export_work=migration.create_package(self.base,self.data,[self.aid],'1.16.1','backup-password')
        restore_id,_,stage=migration.stage_package(self.base,package,'backup-password','1.16.1')
        (self.data/'current-marker').write_text('old');migration.arm_restore(self.base,restore_id,stage)
        self.assertEqual(migration.prepare_startup_restore(self.base),'booting');self.assertFalse((self.data/'current-marker').exists())
        self.assertTrue((self.base/('.data-pre-restore-'+restore_id)/'current-marker').is_file())
        migration.finish_startup_restore(self.base);self.assertFalse((self.base/'.migration-restore.json').exists())
        shutil.rmtree(export_work,ignore_errors=True)

    def test_second_boot_before_success_rolls_back(self):
        package,export_work=migration.create_package(self.base,self.data,[self.aid],'1.16.1','backup-password')
        restore_id,_,stage=migration.stage_package(self.base,package,'backup-password','1.16.1')
        (self.data/'current-marker').write_text('old');migration.arm_restore(self.base,restore_id,stage)
        migration.prepare_startup_restore(self.base)
        self.assertEqual(migration.prepare_startup_restore(self.base),'rolled_back');self.assertTrue((self.data/'current-marker').is_file())
        migration.finish_startup_restore(self.base);self.assertFalse((self.base/'.migration-restore.json').exists());self.assertFalse(stage.exists());shutil.rmtree(export_work,ignore_errors=True)


    def test_mount_restore_swaps_contents_and_preserves_runtime(self):
        package, export_work = migration.create_package(self.base, self.data, [self.aid], '1.16.1', 'backup-password')
        restore_id, _, stage = migration.stage_package(self.base, package, 'backup-password', '1.16.1')
        (self.data / 'current-marker').write_text('old')
        (self.data / 'venv' / 'bin').mkdir(parents=True)
        (self.data / 'venv' / 'bin' / 'python').write_text('runtime')
        (self.data / 'friends.md').write_text('runtime friends')
        migration.arm_restore(self.base, restore_id, stage)
        with patch.object(migration.os.path, 'ismount', side_effect=lambda path: Path(path) == self.data):
            self.assertEqual(migration.prepare_startup_restore(self.base), 'booting')
            self.assertFalse((self.data / 'current-marker').exists())
            self.assertTrue((self.data / 'venv' / 'bin' / 'python').is_file())
            self.assertEqual((self.data / 'friends.md').read_text(), 'runtime friends')
            self.assertTrue((self.data / ('.migration-old-' + restore_id)).is_dir())
            migration.finish_startup_restore(self.base)
        self.assertFalse((self.data / ('.migration-old-' + restore_id)).exists())
        self.assertFalse((self.base / '.migration-restore.json').exists())
        shutil.rmtree(export_work, ignore_errors=True)

    def test_mount_restore_rollback_keeps_runtime(self):
        package, export_work = migration.create_package(self.base, self.data, [self.aid], '1.16.1', 'backup-password')
        restore_id, _, stage = migration.stage_package(self.base, package, 'backup-password', '1.16.1')
        (self.data / 'current-marker').write_text('old')
        (self.data / 'venv' / 'bin').mkdir(parents=True)
        (self.data / 'venv' / 'bin' / 'python').write_text('runtime')
        migration.arm_restore(self.base, restore_id, stage)
        with patch.object(migration.os.path, 'ismount', side_effect=lambda path: Path(path) == self.data):
            migration.prepare_startup_restore(self.base)
            self.assertEqual(migration.prepare_startup_restore(self.base), 'rolled_back')
            self.assertTrue((self.data / 'current-marker').is_file())
            self.assertTrue((self.data / 'venv' / 'bin' / 'python').is_file())
            migration.finish_startup_restore(self.base)
        self.assertFalse((self.data / ('.migration-old-' + restore_id)).exists())
        self.assertFalse((self.base / '.migration-restore.json').exists())
        shutil.rmtree(export_work, ignore_errors=True)

    def test_interrupted_swap_and_rollback_resume_safely(self):
        package,export_work=migration.create_package(self.base,self.data,[self.aid],'1.16.1','backup-password')
        restore_id,_,stage=migration.stage_package(self.base,package,'backup-password','1.16.1');migration.arm_restore(self.base,restore_id,stage)
        marker=self.base/'.migration-restore.json';old=self.base/('.data-pre-restore-'+restore_id);failed=self.base/('.data-failed-'+restore_id)
        migration._atomic_json(marker,{'phase':'swapping','id':restore_id,'stage':stage.name});(self.data/'current-marker').write_text('old');self.data.replace(old)
        self.assertEqual(migration.prepare_startup_restore(self.base),'booting');self.assertFalse((self.data/'current-marker').exists())
        migration._atomic_json(marker,{'phase':'rolling_back','id':restore_id,'stage':stage.name});self.data.replace(failed);old.replace(self.data)
        self.assertEqual(migration.prepare_startup_restore(self.base),'rolled_back');self.assertTrue((self.data/'current-marker').is_file())
        self.assertEqual(migration.prepare_startup_restore(self.base),'rolled_back');self.assertFalse(failed.exists());self.assertFalse(stage.exists());shutil.rmtree(export_work,ignore_errors=True)


    def test_full_account_capacity_export_can_be_imported(self):
        ids = [self.aid] + [f"{i:032x}" for i in range(migration.MAX_ACCOUNTS - 2)]
        database(self.data / 'config.db', [
            ("INSERT INTO accounts VALUES(?,?,?)", (aid, 'Fixture', 2)) for aid in ids[1:]
        ])
        for directory in [self.data, *(self.data / 'accounts' / aid for aid in ids)]:
            directory.mkdir(parents=True, exist_ok=True)
            for name in migration.ACCOUNT_FILES:
                path = directory / name
                if path.exists():
                    continue
                if name.endswith(('.db', '.session')):
                    database(path, [("CREATE TABLE fixture(id INTEGER PRIMARY KEY)", ())])
                else:
                    path.write_text('fixture', encoding='utf-8')
        package, _ = migration.create_package(self.base, self.data, ids, '2.9.10', 'backup-password')
        _, preview, _ = migration.stage_package(self.base, package, 'backup-password', '2.9.10')
        self.assertEqual(preview['accounts'], migration.MAX_ACCOUNTS)
        self.assertEqual(preview['files'], migration.MAX_ACCOUNTS * len(migration.ACCOUNT_FILES))

    def test_systemd_swap_resumes_after_directory_move_before_marker_write(self):
        package, _ = migration.create_package(self.base, self.data, [self.aid], '2.9.10', 'backup-password')
        rid, _, stage = migration.stage_package(self.base, package, 'backup-password', '2.9.10')
        migration.arm_restore(self.base, rid, stage)
        save = migration._atomic_json

        def interrupted(marker, value):
            if value['phase'] == 'booting':
                raise OSError('marker write interrupted')
            save(marker, value)

        with patch.object(migration, '_atomic_json', interrupted):
            with self.assertRaisesRegex(OSError, 'marker write interrupted'):
                migration.prepare_startup_restore(self.base)
        self.assertFalse((stage / 'new/data').exists())
        self.assertEqual(migration.prepare_startup_restore(self.base), 'booting')
        self.assertTrue((self.data / 'tg.session').is_file())
        migration.finish_startup_restore(self.base)
        self.assertEqual(migration.prepare_startup_restore(self.base), 'none')

    def test_mount_swap_and_rollback_keep_sources_until_copy_completes(self):
        package, _ = migration.create_package(self.base, self.data, [self.aid], '2.9.10', 'backup-password')
        rid, _, stage = migration.stage_package(self.base, package, 'backup-password', '2.9.10')
        session = self.data / 'tg.session'
        database(session, [("INSERT INTO sessions VALUES(?)", (9,))])
        expected_old = session.read_bytes()
        expected_new = (stage / 'new/data/tg.session').read_bytes()
        migration.arm_restore(self.base, rid, stage)

        def copy_session_then_interrupt(source, destination, keep):
            shutil.copy2(source / 'tg.session', destination / 'tg.session')
            raise OSError('copy interrupted')

        with patch.object(migration.os.path, 'ismount', return_value=True):
            with patch.object(migration, '_copy_tree_entries', copy_session_then_interrupt):
                with self.assertRaisesRegex(OSError, 'copy interrupted'):
                    migration.prepare_startup_restore(self.base)
            self.assertEqual(migration.prepare_startup_restore(self.base), 'booting')
            self.assertEqual(session.read_bytes(), expected_new)
            self.assertTrue((self.data / 'accounts' / self.aid / 'config.db').is_file())
            with patch.object(migration, '_copy_tree_entries', copy_session_then_interrupt):
                with self.assertRaisesRegex(OSError, 'copy interrupted'):
                    migration.prepare_startup_restore(self.base)
            self.assertEqual(migration.prepare_startup_restore(self.base), 'rolled_back')
            self.assertEqual(session.read_bytes(), expected_old)
            self.assertTrue((self.data / 'accounts' / self.aid / 'config.db').is_file())
            migration.finish_startup_restore(self.base)
            self.assertEqual(migration.prepare_startup_restore(self.base), 'none')


if __name__=='__main__':unittest.main()
