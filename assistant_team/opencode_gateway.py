"""Bounded localhost Adaption gateway for OpenCode Chat Completions.

Each request is reserved and journaled before dispatch. An uncertain outcome or
missing usage blocks later requests; the gateway never retries upstream. The
caller must isolate OpenCode's filesystem and keep the gateway token private.
"""
import json
import fcntl
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from assistant_team.atomic import atomic_json
from assistant_team.rates import INFERENCE_RATES, inference_credits

UPSTREAM='https://api.prod.adaptionlabs.ai/api/v1/chat/completions'
MAX_BODY=200_000
MAX_OUTPUT=8192


def drain_response(response,writer,stream,max_duration=300):
    """Read through provider usage even if the downstream client disconnects."""
    chunks=[];total=0;usage=None;disconnected=False;deadline=time.monotonic()+max_duration
    while True:
        if time.monotonic()>deadline:raise TimeoutError('Provider stream exceeded deadline')
        chunk=response.readline()
        if not chunk:break
        total+=len(chunk)
        if total>4_000_000:raise ValueError('Response exceeds limit')
        chunks.append(chunk)
        if stream and chunk.startswith(b'data: '):
            try:
                event=json.loads(chunk[6:]);usage=event.get('usage') or usage
            except (ValueError,TypeError):pass
        if not disconnected:
            try:writer.write(chunk);writer.flush()
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):disconnected=True
    if not stream:usage=json.loads(b''.join(chunks)).get('usage')
    return usage,disconnected


def make_server(ledger, receipt_dir, api_key, *, token=None, max_requests=12, request_gate=None):
    if not api_key or not 1<=max_requests<=100:raise ValueError('Invalid gateway configuration')
    token=token or secrets.token_urlsafe(32);root=Path(receipt_dir);root.mkdir(parents=True,exist_ok=True,mode=0o700)
    # Prevent recovery while another gateway still owns this ledger.
    owner=ledger.path.with_suffix(ledger.path.suffix+'.gateway.lock').open('a')
    try:fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        owner.close();raise ValueError('Ledger is already owned by another gateway')
    try:ledger.mark_interrupted('opencode-')
    except Exception:
        owner.close();raise
    lock=threading.Lock();counter={'n':0,'hold':bool(ledger.view()['unmeasured_operations'])}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            if self.path!='/api/v1/chat/completions' or self.headers.get('Authorization')!='Bearer '+token:
                self.send_error(403);return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 1<=size<=MAX_BODY:raise ValueError('Invalid request size')
                body=self.rfile.read(size);data=json.loads(body);model=data['model']
                if model not in INFERENCE_RATES:raise ValueError('Unpriced model')
                if 'max_completion_tokens' in data and 'max_tokens' in data:raise ValueError('Conflicting output limits')
                output=data.get('max_completion_tokens',data.get('max_tokens',MAX_OUTPUT))
                if type(output) is not int or not 1<=output<=MAX_OUTPUT:raise ValueError('Invalid output limit')
                if 'max_completion_tokens' not in data and 'max_tokens' not in data:data['max_completion_tokens']=output
                body=json.dumps(data,separators=(',',':')).encode();size=len(body)
                if size>MAX_BODY:raise ValueError('Invalid request size')
            except (ValueError,KeyError,TypeError) as exc:self.send_error(400,str(exc)[:120]);return
            if request_gate is not None:request_gate()
            with lock:
                # A hold or exhausted cap needs coordinator action, not an
                # OpenCode retry loop (which treats 429 as transient).
                if counter['hold'] or counter['n']>=max_requests:self.send_error(403,'Gateway hold or request limit');return
                op='opencode-'+uuid.uuid4().hex;rate=INFERENCE_RATES[model]
                reserve=((size+4096)*rate[0]+output*rate[2])/1_000_000
                try:ledger.reserve(op,'adaption',reserve)
                except ValueError:self.send_error(403,'Gateway budget or accounting hold');return
                counter['n']+=1
            receipt=root/(op+'.json');started=time.monotonic()
            state={'status':'pending','phase':'dispatching','response_started':False,'model':model,'reserved_credits':reserve};atomic_json(receipt,state)
            usage=None;sent=False;disconnected=False
            try:
                req=urllib.request.Request(UPSTREAM,data=body,headers={'Content-Type':'application/json','Authorization':'Bearer '+api_key})
                with urllib.request.urlopen(req,timeout=90) as response:
                    state.update(phase='streaming',response_started=True,http_status=response.status);atomic_json(receipt,state)
                    self.send_response(response.status);self.send_header('Content-Type',response.headers.get('Content-Type','application/json'));self.end_headers();sent=True
                    usage,disconnected=drain_response(response,self.wfile,bool(data.get('stream')))
                if not isinstance(usage,dict):raise ValueError('Provider usage missing')
                details=usage.get('prompt_tokens_details') or {}
                normalized={'input_tokens':usage.get('prompt_tokens'),'output_tokens':usage.get('completion_tokens'),'cached_input_tokens':details.get('cached_tokens') or 0}
                cost=inference_credits(model,normalized,usage.get('cost'))
                ledger.settle(op,cost['credits'],method='measured_or_provider' if cost['method']=='provider_receipt' else 'documented_estimate')
                state.update(status='completed',phase='settled',usage=normalized,cost=cost,client_disconnected=disconnected)
            except Exception as exc:
                ledger.unmeasured(op);state.update(status='unconfirmed',error_type=type(exc).__name__)
                if isinstance(exc,urllib.error.HTTPError):state['http_status']=exc.code
                with lock:counter['hold']=True
                if not sent:
                    try:self.send_error(502)
                    except OSError:pass
            finally:
                state['elapsed_seconds']=round(time.monotonic()-started,3);atomic_json(receipt,state)
    class OwnedServer(ThreadingHTTPServer):
        # Wait for in-flight provider streams to finish accounting before exit.
        daemon_threads=False
        def server_close(self):
            try:super().server_close()
            finally:owner.close()
    try:return OwnedServer(('127.0.0.1',0),Handler),token
    except Exception:
        owner.close();raise
