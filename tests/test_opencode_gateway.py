import io
import json
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch
from assistant_team.ledger import Ledger
from assistant_team.opencode_gateway import make_server


class Response(io.BytesIO):
    status=200
    headers={'Content-Type':'application/json'}


class GatewayTests(unittest.TestCase):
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
        self.assertEqual(error.exception.code,429)

    def test_upstream_http_error_is_held_without_retry(self):
        failure=urllib.error.HTTPError('https://example.invalid',502,'upstream failed',{},None)
        with patch('assistant_team.opencode_gateway.urllib.request.urlopen',side_effect=failure) as upstream:
            with self.assertRaises(urllib.error.HTTPError):self.call()
            with self.assertRaises(urllib.error.HTTPError) as blocked:self.call()
        self.assertEqual(blocked.exception.code,429);upstream.assert_called_once()
        receipt=next((Path(self.temp.name)/'receipts').glob('*.json'))
        self.assertEqual(json.loads(receipt.read_text())['http_status'],502)
        self.assertTrue(self.ledger.view()['unmeasured_operations'])


if __name__=='__main__':unittest.main()
