import tempfile
import json
import sqlite3
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from assistant_team.opencode_worker import run, resume
from assistant_team.ledger import Ledger
from assistant_team.worker_lock import worker_lock


class OpenCodeWorkerTests(unittest.TestCase):
    def test_reviewed_resume_continues_named_session_and_keeps_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);tools=root/'node_modules';(tools/'.bin').mkdir(parents=True);(tools/'.bin/opencode').write_text('')
            worker=root/'run';(worker/'config').mkdir(parents=True);(worker/'original').mkdir();(worker/'original'/'a.py').write_text('x=1\n')
            db_path=worker/'work/.local/share/opencode/opencode.db';db_path.parent.mkdir(parents=True)
            (worker/'work'/'a.py').write_text('x=2\n')
            with sqlite3.connect(db_path) as db:
                db.execute('CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT)');db.execute('INSERT INTO session VALUES (?,?,?)',('ses_ABC123',None,'/work'))
            (worker/'run.json').write_text(json.dumps({'status':'timed_out','model':'deepseek-v4.1-flash-1017','authorized_files':['a.py'],'session_id':'ses_ABC123'}))
            ledger=Ledger(worker/'ledger.json');ledger.create(total_usd=.1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            ledger.reserve('opencode-old','adaption',.02);ledger.settle('opencode-old',.01)
            server=Mock();server.server_port=12345
            def execute(cmd,**kwargs):
                self.assertEqual(cmd[cmd.index('--session')+1],'ses_ABC123')
                self.assertEqual(cmd[-1],'Finish reviewing the draft')
                kwargs['stdout'].write(json.dumps({'type':'step_start','sessionID':'ses_ABC123'})+'\n')
                return SimpleNamespace(returncode=0)
            with patch.dict('os.environ',{'ADAPTION_API_KEY':'test'}), \
                 patch('assistant_team.opencode_worker.make_server',return_value=(server,'dummy')), \
                 patch('assistant_team.opencode_worker.subprocess.run',side_effect=execute):
                with self.assertRaises(ValueError):resume('Finish reviewing the draft',worker,tools_root=tools)
                result=resume('Finish reviewing the draft',worker,tools_root=tools,reviewed=True)
                self.assertEqual(result['status'],'completed')
                self.assertEqual(result['ledger']['config']['total_usd'],.1)
                self.assertEqual(result['ledger']['spent']['adaption'],.01)
                self.assertIn('+x=2',(worker/'draft.diff').read_text())
                with self.assertRaises(ValueError):resume('Again',worker,tools_root=tools,reviewed=True)

    def test_worker_lock_blocks_concurrent_owner(self):
        with tempfile.TemporaryDirectory() as d:
            with worker_lock(Path(d)):
                with self.assertRaises(RuntimeError):
                    with worker_lock(Path(d)):pass
    def test_worker_returns_draft_without_touching_original(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);tools=root/'node_modules';(tools/'.bin').mkdir(parents=True);(tools/'.bin/opencode').write_text('')
            original=root/'original.py';original.write_text('x=1\n')
            server=Mock();server.server_port=12345
            def execute(cmd,**kwargs):
                work=Path(cmd[cmd.index('--bind')+1]);(work/'original.py').write_text('x=2\n');(work/'new.py').write_text('y=3\n')
                return SimpleNamespace(returncode=0)
            with patch.dict('os.environ',{'ADAPTION_API_KEY':'test'}), \
                 patch('assistant_team.opencode_worker.authorized_files',return_value={'original.py':['x=1']}), \
                 patch('assistant_team.opencode_worker.make_server',return_value=(server,'dummy')), \
                 patch('assistant_team.opencode_worker.subprocess.run',side_effect=execute):
                result=run('change',['original.py'],root/'run',tools_root=tools)
            self.assertEqual(result['status'],'completed');self.assertEqual(original.read_text(),'x=1\n')
            self.assertEqual((root/'run'/'original'/'original.py').read_text(),'x=1\n')
            diff=(root/'run'/'draft.diff').read_text();self.assertIn('+x=2',diff);self.assertIn('+y=3',diff)
