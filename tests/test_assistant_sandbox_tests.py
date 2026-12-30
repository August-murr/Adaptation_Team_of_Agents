import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from assistant_team.sandbox_tests import run_tests


class SandboxTestValidation(unittest.TestCase):
    def test_isolated_run_settles_cost_and_stops_guard(self):
        box=Mock();box.sandbox_id='sandbox';box.get_info.return_value=SimpleNamespace(allow_internet_access=False,cpu_count=2,memory_mb=1024)
        box.commands.run.side_effect=[SimpleNamespace(stdout='0\n'),SimpleNamespace(stdout='OK')];box.kill.return_value=True
        ledger=Mock();guard={'guard_group':'a'*32}
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{'E2B':'fake-key'}), \
             patch('assistant_team.sandbox_tests.start',return_value=guard),patch('assistant_team.sandbox_tests.finish') as finish_guard, \
             patch('e2b.Sandbox.create',return_value=box) as create:
            result=run_tests({'tests/test_x.py':'pass'},'tests.test_x',Path(d)/'receipt.json',ledger=ledger,operation_id='x')
        self.assertEqual(result['test_exit_code'],0);self.assertTrue(result['sandbox_killed'])
        self.assertIs(create.call_args.kwargs['allow_internet_access'],False)
        self.assertNotIn('envs',create.call_args.kwargs);ledger.settle.assert_called_once();finish_guard.assert_called_once()

    def test_rejects_path_traversal_and_command_injection(self):
        with tempfile.TemporaryDirectory() as d:
            receipt=Path(d)/'receipt.json';ledger=Mock()
            with self.assertRaises(ValueError):run_tests({'../outside.py':'x'},'tests.test_x',receipt,ledger=ledger,operation_id='x')
            with self.assertRaises(ValueError):run_tests({'tests/test_x.py':'x'},'tests.test_x;id',receipt,ledger=ledger,operation_id='x')
            ledger.reserve.assert_not_called()

    def test_rejects_existing_receipt_before_creating_sandbox(self):
        with tempfile.TemporaryDirectory() as d:
            receipt=Path(d)/'receipt.json';receipt.write_text('{}');ledger=Mock()
            with patch('e2b.Sandbox.create') as create:
                with self.assertRaises(ValueError):run_tests({'tests/test_x.py':'x'},'tests.test_x',receipt,ledger=ledger,operation_id='x')
                create.assert_not_called()


if __name__=='__main__':unittest.main()
