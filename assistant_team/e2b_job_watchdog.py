"""Trusted E2B-side watchdog: stop specified evaluation sandboxes on lost heartbeat."""
import json,os,time
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request,urlopen

CONTROL=Path('/home/user/eval-guard-control.json')


def stop_sandboxes(ids,group,seconds=30):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        found=set(ids)
        if group:
            try:
                req=Request('https://api.e2b.app/sandboxes',headers={'X-API-Key':os.environ['E2B_API_KEY']})
                with urlopen(req,timeout=8) as response: sandboxes=json.load(response)
                for item in sandboxes:
                    metadata=item.get('metadata') or {}
                    if metadata.get('purpose')=='aar-evaluation' and metadata.get('guard_group')==group:
                        found.add(item['sandboxID'])
            except Exception:pass
        for sandbox_id in found:
            try:
                url='https://api.e2b.app/sandboxes/'+quote(sandbox_id,safe='')
                req=Request(url,method='DELETE',headers={'X-API-Key':os.environ['E2B_API_KEY']})
                with urlopen(req,timeout=8):pass
            except Exception:pass
        time.sleep(5)


def main():
    last=None;mtime=None
    while True:
        try:
            control=json.loads(CONTROL.read_text())
            if not isinstance(control.get('sandbox_ids'),list) or not isinstance(control.get('hard_deadline_unix'),(int,float)):
                raise ValueError('invalid control')
            last=control;mtime=CONTROL.stat().st_mtime;mode=control.get('mode')
        except Exception:control=last;mode=None
        if control:
            if mode=='done':return
            if mode=='cancel' or time.time()-mtime>120 or time.time()>=control['hard_deadline_unix']:
                print('evaluation_guard_cancel_started',flush=True)
                stop_sandboxes(control['sandbox_ids'],control.get('guard_group'))
                return
        time.sleep(5)

if __name__=='__main__':main()
