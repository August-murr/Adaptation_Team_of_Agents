import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from assistant_team.ledger import Ledger
from assistant_team.recovery import inspect_worker


class RecoveryTests(unittest.TestCase):
    def test_single_recorded_root_session_is_ready_and_other_directory_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'run.json').write_text('{"status":"timed_out"}');(root/'original').mkdir()
            (root/'stdout.jsonl').write_text(json.dumps({'type':'step_start','sessionID':'ses_ABC123'})+'\n')
            db_path=root/'work/.local/share/opencode/opencode.db';db_path.parent.mkdir(parents=True)
            with sqlite3.connect(db_path) as db:
                db.execute('CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT)')
                db.execute('INSERT INTO session VALUES (?,?,?)',('ses_ABC123',None,'/work'))
            ledger=Ledger(root/'ledger.json');ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            result=inspect_worker(root);self.assertEqual(result['session_id'],'ses_ABC123');self.assertEqual(result['recovery_blockers'],[])
            with sqlite3.connect(db_path) as db:db.execute("UPDATE session SET directory='/different'")
            self.assertIn('session not verified in OpenCode database',inspect_worker(root)['recovery_blockers'])
    def test_conflicting_transcript_sessions_block_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'run.json').write_text('{"status":"timed_out"}')
            (root/'stdout.jsonl').write_text('\n'.join(json.dumps({'type':'step_start','sessionID':s}) for s in ('ses_FIRST','ses_SECOND'))+'\n')
            (root/'work').mkdir();(root/'original').mkdir()
            ledger=Ledger(root/'ledger.json');ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            result=inspect_worker(root)
            self.assertIsNone(result['session_id']);self.assertFalse(result['ready_for_manual_review'])
            self.assertIn('multiple session identifiers observed',result['recovery_blockers'])
    def test_missing_session_event_can_use_unambiguous_root_session(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'run.json').write_text('{"status":"timed_out"}');(root/'original').mkdir()
            db_path=root/'work/.local/share/opencode/opencode.db';db_path.parent.mkdir(parents=True)
            with sqlite3.connect(db_path) as db:
                db.execute('CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT)')
                db.execute('INSERT INTO session VALUES (?,?,?)',('ses_ABC123',None,'/work'))
            ledger=Ledger(root/'ledger.json');ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            result=inspect_worker(root);self.assertEqual(result['session_id'],'ses_ABC123');self.assertTrue(result['ready_for_manual_review'])
            with sqlite3.connect(db_path) as db:db.execute('INSERT INTO session VALUES (?,?,?)',('ses_OTHER',None,'/work'))
            self.assertIn('session identifier unavailable',inspect_worker(root)['recovery_blockers'])
    def test_session_is_found_after_error_and_hold_blocks_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'run.json').write_text('{"status":"hold_unconfirmed"}')
            (root/'stdout.jsonl').write_text(json.dumps({'type':'error'})+'\n'+json.dumps({'type':'step_start','sessionID':'ses_ABC123'})+'\n')
            (root/'work').mkdir();(root/'original').mkdir()
            ledger=Ledger(root/'ledger.json');ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            ledger.reserve('opencode-abc','adaption',.1);ledger.unmeasured('opencode-abc')
            result=inspect_worker(root)
            self.assertEqual(result['session_id'],'ses_ABC123');self.assertFalse(result['ready_for_manual_review'])
            self.assertIn('provider requests need reconciliation',result['recovery_blockers'])
            self.assertFalse(result['session_persisted'])
            db_path=root/'work/.local/share/opencode/opencode.db';db_path.parent.mkdir(parents=True)
            with sqlite3.connect(db_path) as db:
                db.execute('CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT)')
                db.execute('INSERT INTO session VALUES (?,?,?)',('ses_ABC123',None,'/work'))
            self.assertTrue(inspect_worker(root)['session_persisted'])


if __name__=='__main__':unittest.main()
