"""Loopback-only JMA display source and report-intake identity controls."""
import contextlib
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
import urllib.request
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import jma_kikikuru as jma
import read_kikikuru as reader

AT=dt.datetime(2026,12,25,20,50,tzinfo=dt.timezone.utc)
DAY='2026-12-26'
STAMP='20261225204000'
INDEX=json.dumps([dict(elements=['inund'],basetime=STAMP,validtime=STAMP,member='immed0')]).encode()
def png(color):
    stream=io.BytesIO()
    Image.new('RGBA',(256,256),color).save(stream,'PNG')
    return stream.getvalue()
SHADED=png((170,0,170,255))
UNSHADED=png((0,0,0,0))
BUILD=urllib.request.build_opener

class SourceFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cert=Path(cls.tmp.name)/'cert.pem'
        key=Path(cls.tmp.name)/'key.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-subj','/CN=localhost',
                        '-addext','subjectAltName=IP:127.0.0.1','-days','1','-keyout',str(key),'-out',str(cert)],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                secure=isinstance(self.connection,ssl.SSLSocket)
                cls.log.append((secure,self.path,self.server.server_port))
                target=None
                if secure and self.path.endswith('targetTimes.json'):
                    if cls.mode=='wrong_scheme':
                        target=f'http://127.0.0.1:{cls.plain.server_port}'+self.path
                    if cls.mode=='wrong_path':
                        target=cls.root+'/other.json'
                    if cls.mode=='wrong_origin':
                        target=f'https://127.0.0.1:{cls.other.server_port}'+self.path
                    if cls.mode=='same_resource':
                        target=cls.root+'/targetTimes.json?cache=1'
                if cls.mode=='partial' and secure and self.path.endswith('893/407.png'):
                    target=cls.root+'/old.png'
                if target:
                    self.send_response(302)
                    self.send_header('Location',target)
                    self.end_headers()
                    return
                if cls.mode=='oversize' and self.path.endswith('targetTimes.json'):
                    body=b'x'*262145
                elif 'targetTimes.json' in self.path or self.path.endswith('other.json'):
                    body=INDEX
                elif self.path=='/github/data.json':
                    if cls.mode=='github_wrong':
                        self.send_response(302)
                        self.send_header('Location',cls.origin+'/github/other.json')
                        self.end_headers()
                        return
                    body=b'{"current": true}'
                elif self.path=='/github/other.json':
                    body=b'{"current": false}'
                else:
                    body=SHADED if self.path.endswith('909/403.png') else UNSHADED
                self.send_response(206 if cls.mode=='partial_status' else 200)
                self.send_header('Content-Length',str(len(body)+1 if cls.mode=='size_mismatch' else len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*args): pass
        cls.plain=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.tls=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.other=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert,key)
        for s in (cls.tls,cls.other):
            s.socket=context.wrap_socket(s.socket,server_side=True)
        for s in (cls.plain,cls.tls,cls.other):
            threading.Thread(target=s.serve_forever,daemon=True).start()
        cls.client=ssl.create_default_context(cafile=str(cert))
        cls.origin=f'https://127.0.0.1:{cls.tls.server_port}'
        cls.root=cls.origin+'/bosai/jmatile/data/risk'
    @classmethod
    def tearDownClass(cls):
        for s in (cls.plain,cls.tls,cls.other):
            s.shutdown();s.server_close()
        cls.tmp.cleanup()
    def setUp(self):
        self.__class__.log=[]
        self.__class__.mode='direct'
        self.stack=contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(jma,'ROOT',self.root))
        self.stack.enter_context(patch.object(jma,'INDEX',self.root+'/targetTimes.json'))
        def build(*handlers):
            return BUILD(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=self.client),*handlers)
        self.stack.enter_context(patch.object(urllib.request,'build_opener',build))
        self.stack.enter_context(patch.object(urllib.request,'_opener',build()))
    def collect(self,mode):
        self.__class__.mode=mode;self.__class__.log.clear()
        return jma.fresh_snapshot(jma.collect_display(AT),DAY,AT)
    def test_direct_and_query_redirect_have_bound_receipts(self):
        for mode in ('direct','same_resource'):
            with self.subTest(mode=mode):
                result=self.collect(mode)
                self.assertEqual(result['source_receipt_version'],1)
                self.assertEqual(result['index_receipt'],
                    {'final_url':jma.INDEX,'sha256':hashlib.sha256(INDEX).hexdigest()})
                tk,tm=result['cities']['tokyo_minato'],result['cities']['takamatsu']
                self.assertEqual(tk['category'],'危険')
                self.assertEqual(tm['status'],'unshaded')
                for point,data in [(tk,SHADED),(tm,UNSHADED)]:
                    self.assertEqual(point['tile_receipt'],{'final_url':point['tile_url'],
                         'sha256':hashlib.sha256(data).hexdigest()})
                self.assertTrue(all(s and p==self.tls.server_port for s,_,p in self.log))
                self.assertEqual(len(self.log),3 if mode=='direct' else 4)
    def test_incorrect_resource_rejected_before_next_request(self):
        for mode in ('wrong_scheme','wrong_origin','wrong_path'):
            with self.subTest(mode=mode):
                result=self.collect(mode)
                self.assertTrue(all(p['status']=='unavailable' for p in result['cities'].values()))
                self.assertEqual(len(self.log),1)
    def test_partial_remains_partial_and_preserves_valid_shaded(self):
        result=self.collect('partial')
        self.assertEqual(result['cities']['tokyo_minato']['category'],'危険')
        self.assertEqual(result['cities']['takamatsu']['status'],'unavailable')
        self.assertEqual(len(self.log),3)
    def test_oversize_is_unavailable(self):
        result=self.collect('oversize')
        self.assertTrue(all(p['status']=='unavailable' for p in result['cities'].values()))
        self.assertEqual(len(self.log),1)
    def test_partial_response_and_bad_length_are_unavailable(self):
        for mode in ('partial_status','size_mismatch'):
            with self.subTest(mode=mode):
                result=self.collect(mode)
                self.assertTrue(all(p['status']=='unavailable' for p in result['cities'].values()))
                self.assertEqual(len(self.log),1)
    def test_marked_record_requires_each_actual_receipt(self):
        result=self.collect('direct')
        self.assertEqual(reader.point_record(result,'tokyo_minato',route='jma_direct')['source_receipt_status'],'recorded')
        legacy=dict(result);legacy.pop('source_receipt_version');legacy.pop('index_receipt')
        self.assertEqual(reader.point_record(legacy,'tokyo_minato',route='jma_direct')['source_receipt_status'],'legacy_unrecorded')
        bad=dict(result, index_receipt={'final_url':jma.INDEX,'sha256':'invalid'})
        with self.assertRaises(ValueError):
            jma.fresh_snapshot(bad,DAY,AT)
        for receipt in (None,{'final_url':jma.INDEX,'sha256':'a'*64}):
            record=json.loads(json.dumps(result))
            if receipt is None:
                record['cities']['takamatsu'].pop('tile_receipt')
            else:
                record['cities']['takamatsu']['tile_receipt']=receipt
            checked=jma.fresh_snapshot(record,DAY,AT)
            self.assertEqual(checked['cities']['takamatsu']['status'],'unavailable')
            self.assertEqual(checked['cities']['tokyo_minato']['status'],'shaded')
    def test_sidecar_reader_retains_exact_resource_boundary(self):
        self.__class__.mode='direct'
        url=self.origin+'/github/data.json'
        self.assertEqual(reader.fetch_json(url),{'current':True})
        self.__class__.mode='github_wrong';self.__class__.log.clear()
        with self.assertRaises(ValueError):
            reader.fetch_json(url)
        self.assertEqual(len(self.log),1)

if __name__=='__main__':unittest.main()
