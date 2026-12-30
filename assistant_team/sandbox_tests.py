"""Run explicitly supplied draft tests in a guarded, network-isolated E2B box.

Only supplied source snapshots enter the sandbox. Model-authored Python is
untrusted: never import it on the host. Provider cost is an estimate, and
watchdog cleanup is best effort if the host disappears.
"""
import os
import re
import shlex
import threading
import time
import uuid
from pathlib import Path

from assistant_team.atomic import atomic_json
from assistant_team.guard import start, heartbeat, finish

TIMEOUT=120
RATE=2*.000014+8*.0000045


def run_tests(files, test_module, receipt_path, *, ledger, operation_id):
    from e2b import Sandbox
    if not isinstance(files,dict) or not 1<=len(files)<=40:raise ValueError('Invalid file set')
    for name,content in files.items():
        if not isinstance(name,str) or not re.fullmatch(r'(?:[A-Za-z_][A-Za-z0-9_]*/)*[A-Za-z_][A-Za-z0-9_]*\.py',name):raise ValueError('Invalid source path')
        if not isinstance(content,str) or len(content.encode())>150_000:raise ValueError('Invalid source content')
    if not isinstance(test_module,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*',test_module):raise ValueError('Invalid test module')
    path=Path(receipt_path);guard_path=path.with_suffix('.guard.json')
    if path.exists() or guard_path.exists():raise ValueError('Existing receipt; reconcile before retry')
    key=os.environ.get('E2B') or os.environ.get('E2B_API_KEY')
    if not key:raise ValueError('E2B key unavailable')
    guard=start([],guard_path,ledger=ledger,operation_id=operation_id+'-guard')
    try:ledger.reserve(operation_id,'e2b',TIMEOUT*RATE)
    except Exception:
        finish(guard,ledger=ledger,receipt_path=guard_path);raise
    state={'status':'creating','sandbox_id':None,'idempotency_key':'aar-test-'+uuid.uuid4().hex}
    atomic_json(path,state);box=None;started=time.monotonic();halt=threading.Event()
    def pulse():
        while not halt.wait(15):
            try:heartbeat(guard,[])
            except Exception:return
    threading.Thread(target=pulse,daemon=True).start()
    try:
        box=Sandbox.create(timeout=TIMEOUT,allow_internet_access=False,api_key=key,
             idempotency_key=state['idempotency_key'],metadata={'purpose':'aar-evaluation','guard_group':guard['guard_group']})
        state.update(status='running',sandbox_id=box.sandbox_id);atomic_json(path,state)
        info=box.get_info()
        if info.allow_internet_access is not False or info.cpu_count>2 or info.memory_mb>8192:raise ValueError('Unexpected sandbox isolation or resources')
        for name,content in files.items():box.files.write('/home/user/work/'+name,content)
        cmd='cd /home/user/work && env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/home/user timeout 60 python3 -m unittest '+shlex.quote(test_module)+' > /tmp/test.log 2>&1; echo $?'
        result=box.commands.run(cmd,timeout=70)
        code=int(result.stdout.strip().splitlines()[-1]);log=box.commands.run('tail -c 6000 /tmp/test.log',timeout=5).stdout
        state.update(status='completed',test_exit_code=code,test_output=log)
    except Exception as exc:
        state.update(status='failed' if box else 'creation_unconfirmed',error=type(exc).__name__);raise
    finally:
        halt.set();killed=False
        if box:
            try:killed=bool(box.kill())
            except Exception:pass
        elapsed=time.monotonic()-started;state.update(sandbox_killed=killed,elapsed_seconds=elapsed)
        atomic_json(path,state)
        if killed:ledger.settle(operation_id,elapsed*RATE,method='documented_estimate')
        else:ledger.unmeasured(operation_id)
        finish(guard,ledger=ledger,receipt_path=guard_path)
    return state
