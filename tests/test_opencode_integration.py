"""Optional real OpenCode smoke test with a local, simulated provider.

Run with OPENCODE_TOOLS_ROOT pointing at an OpenCode node_modules directory.
No provider request leaves this process and no real credentials are used.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assistant_team.assistant import authorized_files
from assistant_team.opencode_worker import run, resume
from assistant_team.reconcile import account_reservation
from assistant_team.recovery import inspect_worker


class FakeResponse:
    status=200
    headers={'Content-Type':'text/event-stream'}
    def __init__(self,fail):
        self.fail=fail;self.pos=0;model='deepseek-v4.1-flash-1017'
        def event(delta,finish=None):
            payload={'id':'chatcmpl-local','object':'chat.completion.chunk','created':1,'model':model,
                     'choices':[{'index':0,'delta':delta,'finish_reason':finish}]}
            return ('data: '+json.dumps(payload)+'\n\n').encode()
        self.lines=[event({'role':'assistant','content':'Checked the file.'})]
        if not fail:
            usage={'id':'chatcmpl-local','object':'chat.completion.chunk','created':1,'model':model,
                   'choices':[],'usage':{'prompt_tokens':20,'completion_tokens':5}}
            self.lines.extend([event({},'stop'),('data: '+json.dumps(usage)+'\n\n').encode(),b'data: [DONE]\n\n'])
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def readline(self):
        if self.pos<len(self.lines):
            line=self.lines[self.pos];self.pos+=1;return line
        if self.fail:raise ConnectionResetError('simulated provider reset')
        return b''


@unittest.skipUnless(os.environ.get('OPENCODE_TOOLS_ROOT'),'OpenCode tools path not configured')
class OpenCodeIntegrationTests(unittest.TestCase):
    def test_reset_then_explicit_resume_uses_same_session_and_ledger(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('OPENCODE_TEST_TEMP_DIR')) as d:
            root=Path(d);target=root/'target';target.mkdir();(target/'a.py').write_text('x = 1\n')
            worker=root/'worker';calls=[]
            def fake_provider(*args,**kwargs):
                calls.append(1);return FakeResponse(len(calls)==1)
            def files(paths,root=target):return authorized_files(paths,root=root)
            with patch.dict(os.environ,{'ADAPTION_API_KEY':'local-test-only'}), \
                 patch('assistant_team.opencode_worker.authorized_files',side_effect=files), \
                 patch('assistant_team.opencode_gateway.urllib.request.urlopen',side_effect=fake_provider):
                first=run('Inspect a.py.', ['a.py'],worker,tools_root=os.environ['OPENCODE_TOOLS_ROOT'],credit_cap=.2,timeout=55)
                self.assertEqual(first['status'],'hold_unconfirmed')
                report=inspect_worker(worker);self.assertEqual(len(report['unmeasured_operations']),1)
                with self.assertRaises(ValueError):resume('Continue.',worker,tools_root=os.environ['OPENCODE_TOOLS_ROOT'],reviewed=True)
                account_reservation(worker,report['unmeasured_operations'][0],owner_stopped=True)
                report=inspect_worker(worker);self.assertTrue(report['ready_for_manual_review'])
                second=resume('Continue the earlier review.',worker,tools_root=os.environ['OPENCODE_TOOLS_ROOT'],reviewed=True,timeout=55)
            self.assertEqual(second['status'],'completed');self.assertEqual(second['session_id'],report['session_id'])
            self.assertEqual(second['ledger']['config']['total_usd'],.2);self.assertEqual(len(calls),2)
            self.assertFalse(second['ledger']['unmeasured_operations'])


if __name__=='__main__':unittest.main()
