"""17.12.2026: names and ids stay one path segment, and a lost answer never does the work twice.

    python -m unittest discover -s sdk/python/tests
"""
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import clousd.client as C  # noqa: E402
from clousd import Clousd, ClousdError  # noqa: E402


class Drop(BaseHTTPRequestHandler):
    """Takes the request and closes the connection without an answer `lose` times, then answers."""
    seen, lose, code = [], 0, 200

    def log_message(self, *a):
        pass

    def _any(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        Drop.seen.append((self.command, self.path, self.headers.get("Idempotency-Key")))
        if Drop.lose > 0:
            Drop.lose -= 1
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        b = b'{"ok":true,"run":{"id":"r1","status":"queued"},"job":{"id":"j1","state":"done"}}'
        self.send_response(Drop.code)
        self.send_header("Content-Length", str(len(b)))
        if Drop.code == 429:
            self.send_header("Retry-After", "10")
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = do_DELETE = do_PUT = _any


class Safety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), Drop)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.c = Clousd("k", f"http://127.0.0.1:{cls.srv.server_port}/v1")
        cls.slept = []
        cls.was, C.time.sleep = C.time.sleep, cls.slept.append

    @classmethod
    def tearDownClass(cls):
        C.time.sleep = cls.was
        cls.srv.shutdown()

    def setUp(self):
        Drop.seen, Drop.lose, Drop.code = [], 0, 200
        self.slept.clear()

    def test_names_do_not_change_the_address(self):
        c = self.c
        for v in ("dev_1/reset#", "dev_1?forever=1", "..", "../credentials", "a b", "", "x" * 65, "dev%2Freset"):
            for f in (lambda: c.device(v).stop(), lambda: c.device(v).delete(), lambda: c.device(v).reset(), lambda: c.restore(v), lambda: c.get_run(v),
                      lambda: c.job(v), lambda: c.delete_schedule(v), lambda: c.run_schedule(v), lambda: c.delete_webhook(v),
                      lambda: c.delete_credential_field(1, v), lambda: C.Run(c, {"id": v or "/"}).cancel()):
                self.assertRaises(ValueError, f)
        self.assertEqual(Drop.seen, [])
        c.device("dev_04f2").stop(wait=False)
        self.assertEqual(Drop.seen[0][:2], ("POST", "/v1/devices/dev_04f2/stop"))

    def test_task_is_sent_again_only_with_the_same_key(self):
        Drop.lose = 2
        self.c.run("send 50 to Ann", device="dev_1")
        keys = {k for _, _, k in Drop.seen}
        self.assertEqual(len(Drop.seen), 3)
        self.assertEqual(len(keys), 1)
        self.assertTrue(keys.pop())

    def test_actions_are_not_repeated_reads_are(self):
        Drop.lose = 1
        self.assertRaises(C.requests.ConnectionError, self.c.device("dev_1").tap, 1, 2)
        self.assertEqual(len(Drop.seen), 1)
        Drop.seen, Drop.lose = [], 1
        self.c.device("dev_1").notifications()
        self.assertEqual(len(Drop.seen), 2)
        Drop.seen, Drop.lose = [], 1
        self.c.devices()
        self.assertEqual(len(Drop.seen), 2)

    def test_server_not_reached_is_tried_again(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertRaises(C.requests.ConnectionError, Clousd("k", f"http://127.0.0.1:{port}/v1", timeout=3).device("dev_1").tap, 1, 2)
        self.assertEqual(len(self.slept), 4)

    def test_retry_wait_is_bounded(self):
        Drop.code = 429
        with self.assertRaises(ClousdError) as e:
            Clousd("k", self.c.base_url, retry_wait=12).devices()
        self.assertEqual((e.exception.status, self.slept), (429, [10.0]))


if __name__ == "__main__":
    unittest.main()
