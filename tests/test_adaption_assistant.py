import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from assistant_team.assistant import authorized_files, dispatch, run


class Usage:
    def model_dump(self): return {'prompt_tokens':100,'completion_tokens':20}


def response(content='',calls=None):
    return SimpleNamespace(id='response',usage=Usage(),choices=[SimpleNamespace(message=SimpleNamespace(content=content,tool_calls=calls))])


class AssistantTests(unittest.TestCase):
    def test_file_allowlist_and_private_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'experiments').mkdir();(root/'experiments'/'x.py').write_text('one\ntwo\n')
            files=authorized_files(['experiments/x.py'],root)
            (root/'experiments'/'x.py').unlink()
            (root/'experiments'/'x.py').symlink_to('/etc/passwd')
            self.assertEqual(dispatch('read_file',{'path':'experiments/x.py','start':2},files,root)['lines'],['2: two'])
            with self.assertRaises(ValueError):authorized_files(['experiments/x.py'],root)
            with self.assertRaises(ValueError):dispatch('read_file',{'path':'../.env'},files,root)
            with self.assertRaises(ValueError):dispatch('write_artifact',{'name':'../bad.md','content':'x'},files,root)
            with self.assertRaises(ValueError):authorized_files(['../.env'],root)

    def test_usage_and_artifact_are_recorded(self):
        tool=SimpleNamespace(id='call1',function=SimpleNamespace(name='write_artifact',arguments=json.dumps({'name':'review.md','content':'draft'})))
        client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unittest.mock.Mock(side_effect=[response(calls=[tool]),response('done')]))))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'experiments';source.mkdir();(source/'x.py').write_text('x=1')
            with patch('assistant_team.assistant.ROOT',root):
                # The default root is bound at definition time; pass the allowlist explicitly.
                with patch('assistant_team.assistant.authorized_files',return_value={'experiments/x.py':['x=1']}):
                    result=run(client,'review',['experiments/x.py'],root/'run')
            self.assertEqual(result['status'],'completed');self.assertEqual(result['artifacts'],['review.md'])
            self.assertGreater(result['ledger']['spent']['adaption'],0)
            self.assertEqual((root/'run'/'review.md').read_text(),'draft')

    def test_ambiguous_model_call_blocks_retry(self):
        client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unittest.mock.Mock(side_effect=TimeoutError()))))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'x.py';source.write_text('x=1')
            with patch('assistant_team.assistant.authorized_files',return_value={'experiments/x.py':['x=1']}):
                with self.assertRaises(TimeoutError):run(client,'review',['experiments/x.py'],root/'run')
            state=json.loads((root/'run'/'run.json').read_text());self.assertEqual(state['status'],'hold_unconfirmed')
            with self.assertRaises(ValueError):run(client,'review',['experiments/x.py'],root/'run')

    def test_opt_in_sandbox_tool_runs_only_saved_test_artifacts(self):
        def call(name,args):return SimpleNamespace(id=name,function=SimpleNamespace(name=name,arguments=json.dumps(args)))
        sequence=[response(calls=[call('write_artifact',{'name':'test_demo.py','content':'pass'})]),
                  response(calls=[call('test_draft',{'artifact':'test_demo.py'})]),response('done')]
        client=SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=unittest.mock.Mock(side_effect=sequence))))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch('assistant_team.assistant.authorized_files',return_value={'src/demo.py':['x=1']}), \
                 patch('assistant_team.sandbox_tests.run_tests',return_value={'test_exit_code':0,'test_output':'OK'}) as tester:
                result=run(client,'test',['src/demo.py'],root/'run',sandbox_budget_usd=.3)
            self.assertEqual(result['status'],'completed');self.assertIn('sandbox_ledger',result)
            self.assertIn('tests/test_demo.py',tester.call_args.args[0]);tester.assert_called_once()
