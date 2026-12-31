import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch
from assistant_team.ledger import Ledger
from assistant_team.opencode_gateway import drain_response, make_server


class Response(io.BytesIO):
    status=200
    headers={'Content-Type':'application/json'}


class GatewayTests(unittest.TestCase):
    def test_disconnected_client_does_not_discard_final_usage(self):
        response=Response(b'data: {"choices":[]}\n\ndata: {"usage":{"prompt_tokens":10,"completion_tokens":3}}\n\n')
        writer=unittest.mock.Mock();writer.write.side_effect=BrokenPipeError()
        usage,disconnected=drain_response(response,writer,True)
        self.assertTrue(disconnected);self.assertEqual(usage['completion_tokens'],3)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
        self.ledger=Ledger(root/'ledger.json');self.ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
        self.server,self.token=make_server(self.ledger,root/'receipts','provider-key',token='test-token')
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}/api/v1/chat/completions'
        self.original=urllib.request.urlopen
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()
    def call(self):
        body=json.dumps({'model':'deepseek-v4.1-flash-1017','messages':[],'max_tokens':20}).encode()
        return self.original(urllib.request.Request(self.url,data=body,headers={'Authorization':'Bearer '+self.token,'Content-Type':'application/json'}),timeout=5).read()
    def test_success_records_usage(self):
        raw=json.dumps({'usage':{'prompt_tokens':100,'completion_tokens':10}}).encode()
        with patch('assistant_team.opencode_gateway.urllib.request.urlopen',return_value=Response(raw)):
            self.call()
        self.assertGreater(self.ledger.view()['spent']['adaption'],0)
        self.assertFalse(self.ledger.view()['unmeasured_operations'])
    def test_missing_usage_blocks_future_requests(self):
        with patch('assistant_team.opencode_gateway.urllib.request.urlopen',return_value=Response(b'{}')):
            self.call()
        self.assertTrue(self.ledger.view()['unmeasured_operations'])
        with self.assertRaises(urllib.error.HTTPError) as error:self.call()
        self.assertEqual(error.exception.code,403)

    def test_upstream_http_error_is_held_without_retry(self):
        failure=urllib.error.HTTPError('https://example.invalid',502,'upstream failed',{},None)
        with patch('assistant_team.opencode_gateway.urllib.request.urlopen',side_effect=failure) as upstream:
            with self.assertRaises(urllib.error.HTTPError):self.call()
            with self.assertRaises(urllib.error.HTTPError) as blocked:self.call()
        self.assertEqual(blocked.exception.code,403);upstream.assert_called_once()
        receipt=next((Path(self.temp.name)/'receipts').glob('*.json'))
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            data=json.loads(receipt.read_text())
            if data.get('status')=='unconfirmed':break
            time.sleep(.01)
        self.assertEqual(data['http_status'],502)
        self.assertTrue(self.ledger.view()['unmeasured_operations'])

    def test_restart_marks_pending_request_unmeasured(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        self.ledger.reserve('opencode-prior','adaption',.1)
        server,_=make_server(self.ledger,Path(self.temp.name)/'other','provider-key',token='x')
        try:self.assertEqual(self.ledger.operation('opencode-prior')['status'],'unmeasured')
        finally:server.server_close()

    def test_second_live_gateway_cannot_claim_same_ledger(self):
        with self.assertRaisesRegex(ValueError,'already owned'):
            make_server(self.ledger,Path(self.temp.name)/'other','provider-key')


class InterruptionTests(unittest.TestCase):
    def test_killed_gateway_leaves_reservation_for_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);ledger=Ledger(root/'ledger.json')
            ledger.create(total_usd=1,e2b_limit_usd=0,modal_limit_usd=0,credit_usd_assumption=1)
            code='''import sys,time\nfrom assistant_team.ledger import Ledger\nfrom assistant_team.opencode_gateway import make_server\nimport assistant_team.opencode_gateway as gateway\ndef stall(*args,**kwargs):time.sleep(30)\ngateway.urllib.request.urlopen=stall\ns,t=make_server(Ledger(sys.argv[1]),sys.argv[2],"fake",token="test");print(s.server_port,flush=True);s.serve_forever()\n'''
            child=subprocess.Popen([sys.executable,'-c',code,str(root/'ledger.json'),str(root/'receipts')],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,cwd=os.getcwd())
            sender=None
            try:
                port=int(child.stdout.readline().strip())
                def send():
                    try:
                        body=json.dumps({'model':'deepseek-v4.1-flash-1017','messages':[],'max_tokens':20}).encode()
                        req=urllib.request.Request(f'http://127.0.0.1:{port}/api/v1/chat/completions',data=body,headers={'Authorization':'Bearer test'})
                        urllib.request.urlopen(req,timeout=5).read()
                    except Exception:pass
                sender=threading.Thread(target=send);sender.start();deadline=time.monotonic()+5
                while time.monotonic()<deadline and ledger.view()['reserved_or_unmeasured']['adaption']==0:time.sleep(.01)
                self.assertGreater(ledger.view()['reserved_or_unmeasured']['adaption'],0)
                child.terminate();child.wait(timeout=5);marked=ledger.mark_interrupted('opencode-')
                self.assertEqual(len(marked),1);self.assertIn(marked[0],ledger.view()['unmeasured_operations'])
            finally:
                if child.poll() is None:child.kill();child.wait(timeout=5)
                if sender:sender.join(timeout=6)
                child.stdout.close();child.stderr.close()


if __name__=='__main__':unittest.main()
