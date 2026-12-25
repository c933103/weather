import datetime as dt
import http.server
import io
import os
import pathlib
import ssl
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

import ifs_cyclone as ifs


class TransportOriginTests(unittest.TestCase):
    def test_origin_policy(self):
        for origin in (*ifs.ORIGINS, ifs.ARCHIVE_ORIGIN):
            self.assertTrue(ifs._approved_product_url(origin + '/data.bufr'))
            self.assertFalse(ifs._approved_product_url(origin.replace('https:', 'http:') + '/data.bufr'))
        for url in ('https://data.ecmwf.int.evil.test/forecasts/x',
                    'https://data.ecmwf.int/forecasts-other/x',
                    'https://data.ecmwf.int/forecasts/%2e%2e/x',
                    'https://data.ecmwf.int/forecasts/../x',
                    'https://user@data.ecmwf.int/forecasts/x',
                    'https://data.ecmwf.int/forecasts/x#fragment'):
            self.assertFalse(ifs._approved_product_url(url))
        self.assertEqual(ifs._safe_source_url(ifs.ORIGINS[0] + '/x?token=example'),
                         ifs.ORIGINS[0] + '/x')

    def test_redirect_closes_response_before_following(self):
        request = urllib.request.Request(ifs.ORIGINS[0] + '/data.bufr')
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                original = io.BytesIO(b'redirect description')

                def follow(handler, req, replacement, code, message, headers):
                    self.assertTrue(original.closed)
                    self.assertEqual(replacement.read(), b'')
                    self.assertIs(req, request)
                    self.assertEqual(code, status)
                    return 'followed'

                with patch.object(urllib.request.HTTPRedirectHandler, 'http_error_302', follow):
                    handle = getattr(ifs.ProductRedirectHandler(), f'http_error_{status}')
                    self.assertEqual(handle(request, original, status, 'Redirect', {}), 'followed')

    def test_loopback_response_and_redirect(self):
        log = []
        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                log.append((self.headers.get('Host'), self.path))
                if self.path.startswith('/data/go-'):
                    scheme, host, path = {
                        '/data/go-good': ('https', 'localhost', '/data/file?test=1'),
                        '/data/go-host': ('https', '127.0.0.1', '/data/file'),
                        '/data/go-path': ('https', 'localhost', '/outside/file'),
                        '/data/go-http': ('http', 'localhost', '/data/file'),
                    }[self.path]
                    port = plain.server_port if scheme == 'http' else secure.server_port
                    self.send_response(302)
                    self.send_header('Location', f'{scheme}://{host}:{port}{path}')
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('Content-Length', '3')
                self.end_headers()
                self.wfile.write(b'abc')
        with tempfile.TemporaryDirectory() as d:
            key, cert = str(pathlib.Path(d)/'key.pem'), str(pathlib.Path(d)/'cert.pem')
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                            '-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost,IP:127.0.0.1',
                            '-keyout',key,'-out',cert],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            with Server(('127.0.0.1',0),Handler) as plain, Server(('127.0.0.1',0),Handler) as secure:
                ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(cert,key)
                secure.socket=ctx.wrap_socket(secure.socket,server_side=True)
                for server in (secure,plain):
                    threading.Thread(target=server.serve_forever,daemon=True).start()
                origin=f'https://localhost:{secure.server_port}/data'
                try:
                    with patch.object(ifs,'ORIGINS',(origin,)), patch.dict(os.environ,{'SSL_CERT_FILE':cert,'NO_PROXY':'localhost,127.0.0.1','no_proxy':'localhost,127.0.0.1'}):
                        self.assertEqual(ifs._fetch(origin+'/go-good'),(200,b'abc',origin+'/file'))
                        self.assertEqual(len(log),2)
                        for suffix in ('go-host','go-path','go-http'):
                            log.clear()
                            with self.assertRaises(urllib.error.URLError):
                                ifs._fetch(origin+'/'+suffix)
                            self.assertEqual(len(log),1)
                        log.clear()
                        result,payload=ifs._read_product(origin+'/go-http',dt.datetime(2026,12,23,12,tzinfo=dt.timezone.utc),'oper')
                        self.assertEqual(result['status'],'unavailable')
                        self.assertIsNone(payload)
                        self.assertEqual(len(log),1)
                finally:
                    for server in (secure,plain):
                        server.shutdown()
