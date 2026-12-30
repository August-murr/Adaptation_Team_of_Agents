"""Manage a heartbeat watchdog for bounded evaluator-only E2B sandboxes."""
import json,os,time,uuid
from pathlib import Path
from assistant_team.atomic import atomic_json

CONTROL='/home/user/eval-guard-control.json'
TTL=240
MAX_SECONDS=3500
RATE=2*.000014+8*.0000045


def start(ids,receipt_path,*,ledger,operation_id):
    from e2b import Sandbox
    path=Path(receipt_path)
    if path.exists():raise ValueError('Guard already exists; reconcile')
    key=os.environ.get('E2B') or os.environ.get('E2B_API_KEY')
    if not key:raise ValueError('E2B key unavailable')
    if not all(isinstance(x,str) and x for x in ids):raise ValueError('Invalid sandbox IDs')
    ledger.reserve(operation_id,'e2b',MAX_SECONDS*RATE)
    state={'status':'creating','operation_id':operation_id,'sandbox_id':None,
           'started_unix':time.time(),'hard_deadline_unix':time.time()+MAX_SECONDS,
           'idempotency_key':'aar-eval-guard-'+uuid.uuid4().hex,'guard_group':uuid.uuid4().hex,'ids':ids}
    atomic_json(path,state);box=None
    try:
        box=Sandbox.create(timeout=TTL,api_key=key,idempotency_key=state['idempotency_key'],
                           envs={'E2B_API_KEY':key},metadata={'purpose':'aar-evaluation-guard'})
        state.update(sandbox_id=box.sandbox_id,status='starting');atomic_json(path,state)
        box.files.write('/home/user/eval_watchdog.py',(Path(__file__).parent/'e2b_job_watchdog.py').read_bytes())
        box.files.write(CONTROL,json.dumps({'sandbox_ids':ids,'mode':'running','guard_group':state['guard_group'],
                                           'hard_deadline_unix':state['hard_deadline_unix']}))
        handle=box.commands.run('python3 -u /home/user/eval_watchdog.py > /tmp/eval-guard.log 2>&1',background=True,timeout=0)
        state.update(status='running',pid=handle.pid);atomic_json(path,state);return state
    except Exception:
        state['status']='start_unconfirmed';atomic_json(path,state);killed=False
        if box is not None:
            try:killed=bool(box.kill())
            except Exception:pass
        if killed:ledger.settle(operation_id,(time.time()-state['started_unix'])*RATE,method='documented_estimate')
        else:ledger.unmeasured(operation_id)
        raise


def heartbeat(state,ids,mode='running'):
    from e2b import Sandbox
    if mode not in ('running','done','cancel'):raise ValueError('Invalid guard mode')
    if time.time()>=state['hard_deadline_unix'] and mode=='running':raise RuntimeError('Guard deadline reached')
    key=os.environ.get('E2B') or os.environ.get('E2B_API_KEY')
    box=Sandbox.connect(state['sandbox_id'],timeout=TTL,api_key=key)
    if not any(p.pid==state['pid'] for p in box.commands.list()):raise RuntimeError('Evaluation guard stopped')
    box.set_timeout(TTL)
    box.files.write(CONTROL,json.dumps({'sandbox_ids':ids,'mode':mode,'guard_group':state.get('guard_group'),
                                       'hard_deadline_unix':state['hard_deadline_unix']}))
    return box


def finish(state,*,ledger,receipt_path):
    box=heartbeat(state,[],mode='done')
    try:state['guard_log_tail']=box.files.read('/tmp/eval-guard.log')[-1500:]
    except Exception:state['guard_log_tail']=None
    killed=bool(box.kill())
    state.update(status='stopped' if killed else 'stop_unconfirmed',sandbox_killed=killed,finished_unix=time.time())
    atomic_json(receipt_path,state)
    if killed:ledger.settle(state['operation_id'],(state['finished_unix']-state['started_unix'])*RATE,method='documented_estimate')
    else:ledger.unmeasured(state['operation_id'])
    return state
