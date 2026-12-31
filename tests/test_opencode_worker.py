import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from assistant_team.opencode_worker import run


class OpenCodeWorkerTests(unittest.TestCase):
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
