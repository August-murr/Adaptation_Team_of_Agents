"""Inspect a stopped OpenCode worker without retrying or changing its files."""
import fcntl
import argparse
import json
import re
import sqlite3
from pathlib import Path
from assistant_team.ledger import Ledger
from assistant_team.worker_lock import worker_lock


def inspect_worker(worker_dir,*,_worker_owned=False):
    root=Path(worker_dir);state=json.loads((root/'run.json').read_text());ledger=Ledger(root/'ledger.json')
    worker_active=False
    if not _worker_owned:
        try:
            with worker_lock(root):pass
        except RuntimeError:worker_active=True
    lock_path=ledger.path.with_suffix(ledger.path.suffix+'.gateway.lock');active=False
    with lock_path.open('a') as owner:
        try:fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:active=True
        else:fcntl.flock(owner,fcntl.LOCK_UN)
    session=state.get('session_id');event_errors=[]
    observed_sessions=set()
    if isinstance(session,str) and re.fullmatch(r'ses_[A-Za-z0-9]+',session):observed_sessions.add(session)
    else:session=None
    paths=sorted(root.glob('stdout*.jsonl'),key=lambda p:p.stat().st_mtime_ns)
    for path in paths:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:event=json.loads(line)
                except ValueError:continue
                if not isinstance(event,dict):continue
                candidate=event.get('sessionID')
                if isinstance(candidate,str) and re.fullmatch(r'ses_[A-Za-z0-9]+',candidate):observed_sessions.add(candidate)
                if event.get('type')=='error':event_errors.append('OpenCode error event recorded')
    ambiguous=len(observed_sessions)>1
    session=next(iter(observed_sessions)) if len(observed_sessions)==1 else None
    view=ledger.view();reasons=[]
    if ambiguous:reasons.append('multiple session identifiers observed')
    if worker_active:reasons.append('worker workspace is still owned')
    if active:reasons.append('gateway is still active')
    if view['unmeasured_operations'] or view['reserved_or_unmeasured']['adaption']>0:reasons.append('provider requests need reconciliation')
    database=root/'work/.local/share/opencode/opencode.db'
    session_persisted=False
    if not active and not worker_active and database.is_file():
        try:
            with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True,timeout=1) as db:
                if not session and not ambiguous:
                    # On early crashes OpenCode may not have emitted an event.
                    # Infer only one root session in the worker's own directory;
                    # ambiguity requires an operator to investigate instead.
                    rows=db.execute("SELECT id FROM session WHERE parent_id IS NULL AND directory = '/work' LIMIT 2").fetchall()
                    if len(rows)==1 and re.fullmatch(r'ses_[A-Za-z0-9]+',rows[0][0]):session=rows[0][0]
                if session:
                    session_persisted=db.execute("SELECT 1 FROM session WHERE id = ? AND parent_id IS NULL AND directory = '/work'", (session,)).fetchone() is not None
        except sqlite3.Error:pass
    if not session:reasons.append('session identifier unavailable')
    if session and not session_persisted:reasons.append('session not verified in OpenCode database')
    if not (root/'original').is_dir():reasons.append('original snapshot unavailable')
    if not (root/'work').is_dir():reasons.append('worker workspace unavailable')
    return {'worker_status':state.get('status'),'gateway_active':active,'worker_active':worker_active,'session_id':session,
            'session_persisted':session_persisted,'unmeasured_operations':view['unmeasured_operations'],'recovery_blockers':reasons,
            'ready_for_manual_review':not reasons,'event_errors':event_errors}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker-dir',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(inspect_worker(args.worker_dir),indent=2))


if __name__=='__main__':main()
