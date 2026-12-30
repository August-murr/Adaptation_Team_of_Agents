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


if __name__=='__main__':unittest.main()
