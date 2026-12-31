"""Run bounded independent Adaption development assistants concurrently.

Each worker gets explicit read-only source files and its own private draft
directory and ledger. The batch cap is split in advance, so independent workers
cannot each consume the full team allowance. No worker can run commands or
apply repository changes. Outputs require coordinator review.
"""
import argparse
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from adaption import Adaption
from assistant_team.assistant import MODEL, authorized_files, run
from assistant_team.atomic import atomic_json
from assistant_team.rates import INFERENCE_RATES
from assistant_team.ledger import Ledger


class RequestGate:
    """Space provider requests across all workers in this team process."""
    def __init__(self,interval):self.interval=interval;self.lock=threading.Lock();self.next_time=0.0
    def __call__(self):
        with self.lock:
            delay=max(0,self.next_time-time.monotonic())
            if delay:time.sleep(delay)
            self.next_time=time.monotonic()+self.interval


def run_team(tasks,root,*,total_credit_cap=.12,per_worker_cap=.03,total_sandbox_usd=0,workers=4,request_interval=8.0,client_factory=None,runner=run,opencode_tools_root=None):
    if not isinstance(tasks,list) or not 1<=len(tasks)<=12:raise ValueError('Expected 1 to 12 tasks')
    if type(workers) is not int or not 1<=workers<=4:raise ValueError('Expected 1 to 4 workers')
    if type(request_interval) not in (int,float) or not math.isfinite(request_interval) or not 1<=request_interval<=60:
        raise ValueError('Request interval must be between 1 and 60 seconds')
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in (total_credit_cap,per_worker_cap)):
        raise ValueError('Credit caps must be positive and finite')
    if len(tasks)*per_worker_cap>total_credit_cap+1e-12:raise ValueError('Worker caps exceed team cap')
    if type(total_sandbox_usd) not in (int,float) or not math.isfinite(total_sandbox_usd) or total_sandbox_usd<0:raise ValueError('Invalid sandbox team cap')
    allocated_sandbox=0
    for task in tasks:
        if not isinstance(task,dict) or set(task)-{'task','files','model','max_output_tokens','sandbox_budget_usd','harness'} or not isinstance(task.get('task'),str) or not 1<=len(task['task'])<=6000:
            raise ValueError('Invalid task specification')
        authorized_files(task.get('files',[]))
        if task.get('model',MODEL) not in INFERENCE_RATES:raise ValueError('Unpriced model')
        if task.get('harness','custom') not in ('custom','opencode'):raise ValueError('Unknown harness')
        if task.get('harness')=='opencode' and (not opencode_tools_root or task.get('sandbox_budget_usd') or 'max_output_tokens' in task):raise ValueError('OpenCode needs its installation path and does not yet support these task options')
        if 'max_output_tokens' in task and (type(task['max_output_tokens']) is not int or not 256<=task['max_output_tokens']<=32768):raise ValueError('Invalid output token limit')
        amount=task.get('sandbox_budget_usd',0)
        if type(amount) not in (int,float) or not math.isfinite(amount) or amount<0:raise ValueError('Invalid worker sandbox cap')
        allocated_sandbox+=amount
    if allocated_sandbox>total_sandbox_usd+1e-12:raise ValueError('Worker sandbox caps exceed team cap')
    root=Path(root)
    if root.exists():raise ValueError('Team run exists; reconcile before retry')
    root.mkdir(parents=True,mode=0o700)
    state={'status':'running','total_credit_cap':total_credit_cap,'per_worker_cap':per_worker_cap,'request_interval_seconds':request_interval,
           'workers':[{'number':i,'status':'pending'} for i in range(1,len(tasks)+1)]}
    atomic_json(root/'team.json',state)
    factory=client_factory or (lambda:Adaption(timeout=60,max_retries=0))
    gate=RequestGate(request_interval)
    def one(index):
        task=tasks[index];directory=root/f'worker-{index+1:02d}'
        if task.get('harness')=='opencode':
            from assistant_team.opencode_worker import run as run_opencode
            return run_opencode(task['task'],task['files'],directory,tools_root=opencode_tools_root,credit_cap=per_worker_cap,model=task.get('model',MODEL),request_gate=gate)
        options={'credit_cap':per_worker_cap,'model':task.get('model',MODEL),'request_gate':gate}
        if 'max_output_tokens' in task:options['max_output_tokens']=task['max_output_tokens']
        if task.get('sandbox_budget_usd'):options['sandbox_budget_usd']=task['sandbox_budget_usd']
        return runner(factory(),task['task'],task['files'],directory,**options)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures={pool.submit(one,i):i for i in range(len(tasks))}
        for future in as_completed(futures):
            i=futures[future]
            try:
                result=future.result();state['workers'][i].update(status=result['status'],artifacts=result.get('artifacts',[]),ledger=result.get('ledger'))
                if result.get('sandbox_ledger'):state['workers'][i]['sandbox_ledger']=result['sandbox_ledger']
            except Exception as exc:
                state['workers'][i].update(status='failed_or_unconfirmed',error_type=type(exc).__name__)
                ledger_path=root/f'worker-{i+1:02d}'/'ledger.json'
                if ledger_path.exists():state['workers'][i]['ledger']=Ledger(ledger_path).view()
                sandbox_path=root/f'worker-{i+1:02d}'/'sandbox-ledger.json'
                if sandbox_path.exists():state['workers'][i]['sandbox_ledger']=Ledger(sandbox_path).view()
            atomic_json(root/'team.json',state)
    ledgers=[worker.get('ledger') for worker in state['workers'] if worker.get('ledger')]
    state['estimated_spent_credits']=sum(ledger['spent']['adaption'] for ledger in ledgers)
    state['reserved_or_unmeasured_credits']=sum(ledger['reserved_or_unmeasured']['adaption'] for ledger in ledgers)
    sandbox_ledgers=[worker['sandbox_ledger'] for worker in state['workers'] if worker.get('sandbox_ledger')]
    state['estimated_sandbox_usd']=sum(l['spent']['e2b'] for l in sandbox_ledgers)
    state['reserved_or_unmeasured_sandbox_usd']=sum(l['reserved_or_unmeasured']['e2b'] for l in sandbox_ledgers)
    holds=any(worker['status']!='completed' for worker in state['workers']) or any(l['unmeasured_operations'] for l in sandbox_ledgers)
    state['status']='finished_with_holds' if holds else 'finished'
    atomic_json(root/'team.json',state);return state


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tasks',type=Path,required=True);p.add_argument('--run-dir',type=Path,required=True)
    p.add_argument('--total-credit-cap',type=float,default=.12);p.add_argument('--per-worker-cap',type=float,default=.03)
    p.add_argument('--workers',type=int,default=4)
    p.add_argument('--total-sandbox-usd',type=float,default=0)
    p.add_argument('--request-interval',type=float,default=8.0)
    p.add_argument('--opencode-tools-root',type=Path)
    args=p.parse_args();result=run_team(json.loads(args.tasks.read_text()),args.run_dir,
         total_credit_cap=args.total_credit_cap,per_worker_cap=args.per_worker_cap,total_sandbox_usd=args.total_sandbox_usd,workers=args.workers,request_interval=args.request_interval,opencode_tools_root=args.opencode_tools_root)
    print(json.dumps({'status':result['status'],'estimated_spent_credits':result['estimated_spent_credits'],
                      'reserved_or_unmeasured_credits':result['reserved_or_unmeasured_credits'],
                      'estimated_sandbox_usd':result['estimated_sandbox_usd'],
                      'reserved_or_unmeasured_sandbox_usd':result['reserved_or_unmeasured_sandbox_usd'],
                      'workers':result['workers']}))


if __name__=='__main__':main()
