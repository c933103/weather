"""Transport receipt regression with real stdlib HTTP framing and no sockets."""
import datetime as dt
import http.client
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect


class BytesSocket:
    def __init__(self, message):
        self.message = message

    def makefile(self, mode):
        return io.BytesIO(self.message)


def response(code, headers, body):
    wire = f"HTTP/1.1 {code} Fixture\r\n{headers}\r\n\r\n".encode() + body
    result = http.client.HTTPResponse(BytesSocket(wire))
    result.begin()
    return result


def error_response(url, code, retry_after="120", body=b"5\r\nxy"):
    r = response(code, f"Transfer-Encoding: chunked\r\nRetry-After: {retry_after}", body)
    return urllib.error.HTTPError(url, code, "Fixture", r.headers, r)


class CollectHttpErrorBodyTest(unittest.TestCase):
    url = "https://fixture.invalid/forecast"

    def test_truncated_429_keeps_status_attempt_and_same_host_cooldown(self):
        cooldown = collect.RateLimitCooldown()
        with patch.object(urllib.request, "urlopen", side_effect=error_response(self.url, 429)) as get:
            outcome = collect.request(self.url, cooldown=cooldown, wait_budget=3)
            sibling = collect.request("https://fixture.invalid/sibling", cooldown=cooldown, wait_budget=3)
        self.assertFalse(outcome["ok"])
        self.assertEqual(outcome["http_status"], 429)
        self.assertIsNone(outcome["response"])
        self.assertEqual(outcome["error"]["code"], "HTTP_ERROR")
        self.assertEqual(outcome["retry_after_seconds"], 120)
        self.assertEqual(outcome["retry_skipped"], "retry_wait_budget")
        self.assertEqual(outcome["attempts"][0]["error_body_read_failed"], "IncompleteRead")
        self.assertEqual(len(outcome["attempts"]), 1)
        self.assertEqual(sibling["error"]["code"], "PROVIDER_COOLDOWN")
        self.assertEqual(get.call_count, 1)
        record = collect.source_freshness(outcome, dt.datetime.now(collect.UTC))
        self.assertEqual(record["http_status"], 429)
        self.assertFalse(record["ok"])

    def test_status_503_can_retry_if_server_wait_allows(self):
        ok = response(200, "Content-Length: 12", b'{"ok": true}')
        with patch.object(urllib.request, "urlopen", side_effect=[error_response(self.url, 503, "0"), ok]) as get:
            outcome = collect.request(self.url, wait_budget=3)
        self.assertTrue(outcome["ok"])
        self.assertEqual(outcome["response"], {"ok": True})
        self.assertEqual([a["http_status"] for a in outcome["attempts"]], [503, 200])
        self.assertEqual(outcome["attempts"][0]["error_body_read_failed"], "IncompleteRead")
        self.assertEqual(get.call_count, 2)

    def test_status_404_still_does_not_retry(self):
        with patch.object(urllib.request, "urlopen", side_effect=error_response(self.url, 404)) as get:
            outcome = collect.request(self.url, wait_budget=3)
        self.assertEqual(outcome["http_status"], 404)
        self.assertEqual(outcome["error"]["code"], "HTTP_ERROR")
        self.assertNotIn("retry_skipped", outcome)
        self.assertEqual(get.call_count, 1)

    def test_complete_chunked_error_body_still_decodes(self):
        body = b'B\r\n{"busy": 1}\r\n0\r\n\r\n'
        with patch.object(urllib.request, "urlopen", side_effect=error_response(self.url, 429, body=body)):
            outcome = collect.request(self.url, wait_budget=3)
        self.assertEqual(outcome["response"], {"busy": 1})
        self.assertNotIn("error_body_read_failed", outcome["attempts"][0])
