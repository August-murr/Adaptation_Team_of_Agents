import json
import fcntl
import tempfile
import unittest
from pathlib import Path
from assistant_team.ledger import Ledger
from assistant_team.reconcile import account_reservation
from assistant_team.worker_lock import worker_lock


class ReconcileTests(unittest.TestCase):
    def test_stale_reserved_request_is_accounted_but_live_worker_is_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ledger=Ledger(root/'ledger.json')
            ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            ledger.reserve('opencode-abc','adaption',.2)
            with worker_lock(root):
                with self.assertRaises(RuntimeError):account_reservation(root,'opencode-abc',owner_stopped=True)
            self.assertEqual(ledger.operation('opencode-abc')['status'],'reserved')
            result=account_reservation(root,'opencode-abc',owner_stopped=True)
            self.assertEqual(result['spent']['adaption'],.2)
    def test_active_gateway_prevents_accounting(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ledger=Ledger(root/'ledger.json')
            ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            ledger.reserve('opencode-abc','adaption',.2);ledger.unmeasured('opencode-abc')
            with (root/'ledger.json.gateway.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaises(RuntimeError):account_reservation(root,'opencode-abc',owner_stopped=True)
            self.assertEqual(ledger.operation('opencode-abc')['status'],'unmeasured')
    def test_reservation_can_be_accounted_when_receipt_was_never_written(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ledger=Ledger(root/'ledger.json')
            ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            ledger.reserve('opencode-abc','adaption',.2);ledger.unmeasured('opencode-abc')
            result=account_reservation(root,'opencode-abc',owner_stopped=True)
            self.assertFalse(result['unmeasured_operations'])
            self.assertEqual(json.loads((root/'receipts/opencode-abc.json').read_text())['status'],'receipt_missing')
    def test_counts_full_reservation_and_keeps_uncertainty_explicit(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'receipts').mkdir();ledger=Ledger(root/'ledger.json')
            ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            ledger.reserve('opencode-abc','adaption',.2);ledger.unmeasured('opencode-abc')
            receipt=root/'receipts/opencode-abc.json';receipt.write_text('{"status":"unconfirmed"}')
            with self.assertRaises(ValueError):account_reservation(root,'opencode-abc')
            result=account_reservation(root,'opencode-abc',owner_stopped=True)
            self.assertFalse(result['unmeasured_operations']);self.assertEqual(result['spent']['adaption'],.2)
            self.assertIn('actual charge remains unknown',json.loads(receipt.read_text())['accounting_resolution']['reason'])
            with self.assertRaises(ValueError):account_reservation(root,'opencode-abc',owner_stopped=True)


if __name__=='__main__':unittest.main()
