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
from pathlib import Path

from assistant_team.assistant import MODEL, authorized_files
from assistant_team.atomic import atomic_json
from assistant_team.ledger import Ledger
from assistant_team.opencode_gateway import make_server


def run(task,paths,run_dir,*,tools_root,credit_cap=.1,model=MODEL,timeout=180,request_gate=None):
    if not isinstance(task,str) or not 1<=len(task)<=6000:raise ValueError('Invalid task')
    if type(timeout) is not int or not 15<=timeout<=600:raise ValueError('Invalid timeout')
    files=authorized_files(paths);root=Path(run_dir)
    if root.exists():raise ValueError('Run exists; reconcile before retry')
    tools_root=Path(tools_root).resolve()
    if not (tools_root/'.bin/opencode').is_file():raise ValueError('OpenCode installation not found')
    key=os.environ.get('ADAPTION_API_KEY')
    if not key:raise ValueError('Adaption key unavailable')
    root.mkdir(parents=True,mode=0o700);work=root/'work';config=root/'config';original_root=root/'original';work.mkdir();config.mkdir();original_root.mkdir()
    for path,lines in files.items():
        target=work/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text('\n'.join(lines)+'\n')
        original=original_root/path;original.parent.mkdir(parents=True,exist_ok=True);original.write_text('\n'.join(lines)+'\n')
    ledger=Ledger(root/'ledger.json');ledger.create(total_usd=credit_cap,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
    server,token=make_server(ledger,root/'receipts',key,request_gate=request_gate);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    port=server.server_port
    cfg={'provider':{'adaption':{'npm':'@ai-sdk/openai-compatible','name':'Adaption',
         'options':{'baseURL':f'http://127.0.0.1:{port}/api/v1','apiKey':token},
         'models':{model:{'name':model,'limit':{'context':100000,'output':8192}}}}},'permission':{'*':'deny','read':'allow','edit':'allow'}}
    (config/'opencode.json').write_text(json.dumps(cfg));os.chmod(config/'opencode.json',0o600)
    state={'status':'running','model':model,'authorized_files':sorted(files)};atomic_json(root/'run.json',state)
    cmd=['bwrap','--die-with-parent','--unshare-pid','--unshare-ipc','--unshare-uts',
         '--ro-bind','/usr','/usr','--ro-bind','/bin','/bin','--ro-bind','/lib','/lib',
         '--ro-bind','/lib64','/lib64','--ro-bind','/opt','/opt','--ro-bind',str(tools_root),'/tools/node_modules',
         '--ro-bind',str(config),'/config','--bind',str(work),'/work','--proc','/proc','--dev','/dev',
         '--tmpfs','/tmp','--chdir','/work','--clearenv','--setenv','HOME','/work',
         '--setenv','PATH','/opt/codex/runtimes/codex-primary-runtime/dependencies/node/bin:/usr/bin:/bin',
         '--setenv','OPENCODE_CONFIG','/config/opencode.json','--setenv','OPENCODE_DISABLE_AUTOUPDATE','true',
         '/tools/node_modules/.bin/opencode','run','--model','adaption/'+model,'--format','json',task]
    try:
        with (root/'stdout.jsonl').open('x') as stdout,(root/'stderr.log').open('x') as stderr:
            result=subprocess.run(cmd,stdout=stdout,stderr=stderr,timeout=timeout)
        state.update(status='completed' if result.returncode==0 else 'worker_failed',exit_code=result.returncode)
    except subprocess.TimeoutExpired:state['status']='timed_out'
    except OSError as exc:state.update(status='worker_failed',error_type=type(exc).__name__)
    finally:
        server.shutdown();server.server_close();thread.join(timeout=5)
    output_file=root/'stdout.jsonl'
    if output_file.exists():
        with output_file.open(encoding='utf-8') as stream:
            for line in stream:
                try:event=json.loads(line)
                except ValueError:continue
                session=event.get('sessionID')
                if isinstance(session,str) and session.startswith('ses_') and len(session)<100:state['session_id']=session
                if event.get('type')=='error':state['status']='worker_failed';break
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
