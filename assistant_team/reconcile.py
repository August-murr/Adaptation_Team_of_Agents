"""Conservatively account for an uncertain OpenCode request after shutdown.

This does not establish the provider's actual charge or repeat any work. The
operator must first confirm the owning worker and gateway are no longer active.
"""
import argparse
import fcntl
import json
import time
from pathlib import Path
from assistant_team.atomic import atomic_json
from assistant_team.ledger import Ledger
from assistant_team.worker_lock import worker_lock


def account_reservation(worker_dir,operation,*,owner_stopped=False):
    if owner_stopped is not True:raise ValueError('Confirm the worker and gateway have stopped')
    if not isinstance(operation,str) or not operation.startswith('opencode-') or not operation[9:].isalnum():raise ValueError('Invalid operation')
    root=Path(worker_dir);ledger=Ledger(root/'ledger.json')
    lock_path=ledger.path.with_suffix(ledger.path.suffix+'.gateway.lock')
    with worker_lock(root):
        with lock_path.open('a') as owner:
            try:fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise RuntimeError('Gateway is still active') from None
            return _account_locked(root,ledger,operation)


def _account_locked(root,ledger,operation):
    op=ledger.operation(operation)
    # The previous owner is gone and both ownership locks are held. A crash
    # can leave the request reserved even though it may have reached Adaption.
    if op['status']=='reserved' and op['provider']=='adaption':
        ledger.unmeasured(operation);op=ledger.operation(operation)
    if op['status']!='unmeasured' or op['provider']!='adaption':raise ValueError('Operation is not an unmeasured Adaption request')
    path=root/'receipts'/(operation+'.json')
    # A crash may happen after the ledger reservation but before the receipt
    # is written. The ledger still provides the amount to conservatively hold.
    receipt=json.loads(path.read_text()) if path.exists() else {'status':'receipt_missing','operation_id':operation}
    if receipt.get('status') not in ('pending','unconfirmed','receipt_missing'):raise ValueError('Unexpected receipt status')
    receipt['accounting_resolution']={'method':'operator_reserve','credits':op['amount'],'reason':'Full reservation counted as estimate; actual charge remains unknown and no request was retried.','time':time.time()}
    atomic_json(path,receipt);ledger.settle(operation,op['amount'],method='operator_reserve')
    return ledger.view()


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--worker-dir',type=Path,required=True);p.add_argument('--operation',required=True)
    p.add_argument('--owner-stopped',action='store_true',help='Confirm the worker and gateway have stopped')
    a=p.parse_args();print(json.dumps(account_reservation(a.worker_dir,a.operation,owner_stopped=a.owner_stopped)))


if __name__=='__main__':main()
