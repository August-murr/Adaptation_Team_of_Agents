import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from assistant_team.team import run_team


class TeamTests(unittest.TestCase):
    def test_team_splits_budget_and_records_worker_failures(self):
        tasks=[{'task':'review a','files':['experiments/a.py']},{'task':'review b','files':['experiments/b.py']}]
        def fake(client,task,files,directory,**kwargs):
            self.assertEqual(kwargs['credit_cap'],.02)
            if task.endswith('b'):raise TimeoutError()
            time.sleep(.02)
            return {'status':'completed','artifacts':['answer.md'],'ledger':{'spent':{'adaption':.001},'reserved_or_unmeasured':{'adaption':0}}}
        with tempfile.TemporaryDirectory() as d, patch('assistant_team.team.authorized_files'):
            result=run_team(tasks,Path(d)/'team',total_credit_cap=.04,per_worker_cap=.02,client_factory=lambda:None,runner=fake)
            self.assertEqual([x['status'] for x in result['workers']],['completed','failed_or_unconfirmed'])
            self.assertEqual(result['status'],'finished_with_holds');self.assertEqual(result['estimated_spent_credits'],.001)
            self.assertEqual(result['workers'][1]['error_type'],'TimeoutError')

    def test_team_rejects_caps_exceeding_total(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,'exceed'):
                run_team([{},{}],Path(d)/'team',total_credit_cap=.03,per_worker_cap=.02)

    def test_opencode_worker_receives_its_share_of_budget(self):
        task={'task':'review','files':['src/a.py'],'harness':'opencode'}
        result={'status':'completed','artifacts':['draft.diff'],'ledger':{'spent':{'adaption':.001},'reserved_or_unmeasured':{'adaption':0}}}
        with tempfile.TemporaryDirectory() as d, patch('assistant_team.team.authorized_files'), \
             patch('assistant_team.opencode_worker.run',return_value=result) as worker:
            state=run_team([task],Path(d)/'team',total_credit_cap=.04,per_worker_cap=.04,opencode_tools_root='/tools')
        self.assertEqual(state['status'],'finished');self.assertEqual(worker.call_args.kwargs['credit_cap'],.04)

    def test_opencode_requires_installation_path(self):
        with tempfile.TemporaryDirectory() as d, patch('assistant_team.team.authorized_files'):
            with self.assertRaisesRegex(ValueError,'installation path'):
                run_team([{'task':'review','files':['src/a.py'],'harness':'opencode'}],Path(d)/'team')


if __name__=='__main__':unittest.main()
