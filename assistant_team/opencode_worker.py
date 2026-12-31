"""Run one OpenCode worker against an explicit, isolated source snapshot.

This Linux prototype uses bubblewrap and a local credit-accounting gateway. It
does not run shell commands or tests for the worker. Draft changes stay in the
private run directory for review and are never applied to the target project.
"""
import difflib
import json
import os
import subprocess
import threading
import uuid
from pathlib import Path

from assistant_team.assistant import MODEL, authorized_files
from assistant_team.atomic import atomic_json
from assistant_team.ledger import Ledger
from assistant_team.opencode_gateway import make_server
from assistant_team.worker_lock import worker_lock


def run(task,paths,run_dir,*,tools_root,credit_cap=.1,model=MODEL,timeout=180,request_gate=None):
    if not isinstance(task,str) or not 1<=len(task)<=6000:raise ValueError('Invalid task')
    if type(timeout) is not int or not 15<=timeout<=600:raise ValueError('Invalid timeout')
    files=authorized_files(paths);root=Path(run_dir)
    if root.exists():raise ValueError('Run exists; reconcile before retry')
    tools_root=Path(tools_root).resolve()
    if not (tools_root/'.bin/opencode').is_file():raise ValueError('OpenCode installation not found')
    key=os.environ.get('ADAPTION_API_KEY')
    if not key:raise ValueError('Adaption key unavailable')
    root.mkdir(parents=True,mode=0o700)
    with worker_lock(root):
        return _start(task,files,root,tools_root,credit_cap,model,timeout,request_gate,key)


def _start(task,files,root,tools_root,credit_cap,model,timeout,request_gate,key):
    work=root/'work';config=root/'config';original_root=root/'original';work.mkdir();config.mkdir();original_root.mkdir()
    for path,lines in files.items():
        target=work/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text('\n'.join(lines)+'\n')
        original=original_root/path;original.parent.mkdir(parents=True,exist_ok=True);original.write_text('\n'.join(lines)+'\n')
    ledger=Ledger(root/'ledger.json');ledger.create(total_usd=credit_cap,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
    state={'status':'initializing','model':model,'authorized_files':sorted(files)};atomic_json(root/'run.json',state)
    return _execute(task,files,root,tools_root,model,timeout,request_gate,key,state)


def resume(task,run_dir,*,tools_root,reviewed=False,timeout=180,request_gate=None):
    """Continue a reviewed session explicitly, using its original credit ledger.

    The operator must review the private workspace and outstanding provider
    effects first. This sends a new instruction; it does not replay a request.
    """
    if reviewed is not True:raise ValueError('Review the stopped worker before resuming')
    if not isinstance(task,str) or not 1<=len(task)<=6000:raise ValueError('Invalid task')
    if type(timeout) is not int or not 15<=timeout<=600:raise ValueError('Invalid timeout')
    root=Path(run_dir);tools_root=Path(tools_root).resolve()
    if not (tools_root/'.bin/opencode').is_file():raise ValueError('OpenCode installation not found')
    key=os.environ.get('ADAPTION_API_KEY')
    if not key:raise ValueError('Adaption key unavailable')
    from assistant_team.recovery import inspect_worker
    with worker_lock(root):
        report=inspect_worker(root,_worker_owned=True)
        if report['recovery_blockers']:raise ValueError('Recovery blocked: '+', '.join(report['recovery_blockers']))
        state=json.loads((root/'run.json').read_text())
        if state.get('status')=='completed':raise ValueError('Worker already completed')
        files=authorized_files(state['authorized_files'],root=root/'original')
        if not (root/'config').is_dir() or (root/'work').is_symlink():raise ValueError('Invalid worker workspace')
        state.pop('error_type',None);state.pop('exit_code',None)
        return _execute(task,files,root,tools_root,state['model'],timeout,request_gate,key,state,session=report['session_id'])


def _execute(task,files,root,tools_root,model,timeout,request_gate,key,state,session=None):
    work=root/'work';config=root/'config';ledger=Ledger(root/'ledger.json')
    server,token=make_server(ledger,root/'receipts',key,request_gate=request_gate);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    closed=False
    def close_gateway():
        nonlocal closed
        if not closed:
            closed=True;server.shutdown();server.server_close();thread.join(timeout=5)
    try:
        return _execute_session(task,files,root,tools_root,model,timeout,state,session,server,token,ledger,close_gateway)
    finally:
        close_gateway()


def _execute_session(task,files,root,tools_root,model,timeout,state,session,server,token,ledger,close_gateway):
    work=root/'work';config=root/'config'
    port=server.server_port
    cfg={'provider':{'adaption':{'npm':'@ai-sdk/openai-compatible','name':'Adaption',
         'options':{'baseURL':f'http://127.0.0.1:{port}/api/v1','apiKey':token},
         'models':{model:{'name':model,'limit':{'context':100000,'output':8192}}}}},'permission':{'*':'deny','read':'allow','edit':'allow'}}
    (config/'opencode.json').write_text(json.dumps(cfg));os.chmod(config/'opencode.json',0o600)
    suffix='-'+uuid.uuid4().hex if session else ''
    output_file=root/('stdout'+suffix+'.jsonl');error_file=root/('stderr'+suffix+'.log')
    state.update(status='running',active_stdout=output_file.name)
    if session:state['session_id']=session
    atomic_json(root/'run.json',state)
    cmd=['bwrap','--die-with-parent','--unshare-pid','--unshare-ipc','--unshare-uts',
         '--ro-bind','/usr','/usr','--ro-bind','/bin','/bin','--ro-bind','/lib','/lib',
         '--ro-bind','/lib64','/lib64','--ro-bind','/opt','/opt','--ro-bind',str(tools_root),'/tools/node_modules',
         '--ro-bind',str(config),'/config','--bind',str(work),'/work','--proc','/proc','--dev','/dev',
         '--tmpfs','/tmp','--chdir','/work','--clearenv','--setenv','HOME','/work',
         '--setenv','PATH','/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin:/usr/bin:/bin',
         '--setenv','OPENCODE_CONFIG','/config/opencode.json','--setenv','OPENCODE_DISABLE_AUTOUPDATE','true',
         '/tools/node_modules/.bin/opencode','run','--model','adaption/'+model,'--format','json']
    if session:cmd.extend(['--session',session])
    cmd.append(task)
    try:
        with output_file.open('x') as stdout,error_file.open('x') as stderr:
            result=subprocess.run(cmd,stdout=stdout,stderr=stderr,timeout=timeout)
        state.update(status='completed' if result.returncode==0 else 'worker_failed',exit_code=result.returncode)
    except subprocess.TimeoutExpired:state['status']='timed_out'
    except OSError as exc:state.update(status='worker_failed',error_type=type(exc).__name__)
    close_gateway()
    if output_file.exists():
        with output_file.open(encoding='utf-8') as stream:
            for line in stream:
                try:event=json.loads(line)
                except ValueError:continue
                if not isinstance(event,dict):continue
                session=event.get('sessionID')
                if isinstance(session,str) and session.startswith('ses_') and len(session)<100:state['session_id']=session
                if event.get('type')=='error':state['status']='worker_failed'
    changes=[]
    for path,original in files.items():
        candidate=work/path
        if candidate.is_symlink() or not candidate.is_file() or not candidate.resolve().is_relative_to(work.resolve()) or candidate.stat().st_size>150_000:
            state['status']='invalid_output';continue
        try:new=candidate.read_text(encoding='utf-8').splitlines()
        except (UnicodeError,OSError):state['status']='invalid_output';continue
        changes.extend(difflib.unified_diff(original,new,fromfile='a/'+path,tofile='b/'+path,lineterm=''))
    new_files=0
    for directory,dirs,names in os.walk(work,followlinks=False):
        dirs[:]=[d for d in dirs if not d.startswith('.') and not (Path(directory)/d).is_symlink()]
        for name in names:
            if name.startswith('.'):continue
            candidate=Path(directory)/name;relative=candidate.relative_to(work)
            if str(relative) in files:continue
            if candidate.is_symlink() or not candidate.is_file() or not candidate.resolve().is_relative_to(work.resolve()) or candidate.suffix not in ('.py','.md','.toml') or candidate.stat().st_size>150_000:
                state['status']='invalid_output';continue
            new_files+=1
            if new_files>30:state['status']='invalid_output';break
            try:new=candidate.read_text(encoding='utf-8').splitlines()
            except (UnicodeError,OSError):state['status']='invalid_output';continue
            changes.extend(difflib.unified_diff([],new,fromfile='/dev/null',tofile='b/'+str(relative),lineterm=''))
        if new_files>30:break
    (root/'draft.diff').write_text('\n'.join(changes)+'\n' if changes else '')
    state['artifacts']=['draft.diff'] if changes else []
    state['ledger']=ledger.view()
    if state['ledger']['unmeasured_operations']:state['status']='hold_unconfirmed'
    atomic_json(root/'run.json',state);return state


def main():
    import argparse
    parser=argparse.ArgumentParser(description='Explicitly continue a reviewed OpenCode worker')
    parser.add_argument('--worker-dir',type=Path,required=True)
    parser.add_argument('--tools-root',type=Path,required=True)
    parser.add_argument('--task',required=True,help='New instruction for the saved session')
    parser.add_argument('--timeout',type=int,default=180)
    parser.add_argument('--reviewed',action='store_true',help='Confirm that the stopped workspace and prior effects were reviewed')
    args=parser.parse_args()
    result=resume(args.task,args.worker_dir,tools_root=args.tools_root,reviewed=args.reviewed,timeout=args.timeout)
    print(json.dumps({'status':result['status'],'ledger':result['ledger'],'artifacts':result.get('artifacts',[])}))


if __name__=='__main__':main()
