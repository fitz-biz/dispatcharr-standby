"""Relay behaviour with a stand-in pipeline. Needs no GStreamer."""
import http.client
import os
import subprocess
import sys
import threading
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server

MEDIA = "import sys,time;sys.stdout.buffer.write((b'G'+b'\\x01'*187)*3+b'G'+b'\\x01'*50);sys.stdout.flush();"


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.saved = (server.build_pipeline, server.PRIME_BYTES,
                      server.KEEPALIVE_S, server.HANG_S)
        server.PRIME_BYTES, server.KEEPALIVE_S, server.HANG_S = 0, 0.2, 1.5
        server.ENCODER_KIND = "x264enc"
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        (server.build_pipeline, server.PRIME_BYTES,
         server.KEEPALIVE_S, server.HANG_S) = self.saved

    def open(self, tail):
        self.marker = uuid.uuid4().hex
        script = MEDIA + tail
        server.build_pipeline = lambda *a: [sys.executable, "-c", script, self.marker]
        conn = http.client.HTTPConnection(*self.httpd.server_address, timeout=5)
        conn.request("GET", "/stream?u=http://x/")
        return conn, conn.getresponse()

    def pipeline_alive(self):
        return subprocess.run(["pgrep", "-f", self.marker],
                              stdout=subprocess.DEVNULL).returncode == 0

    def test_silence_is_padded_on_packet_boundaries_then_closed(self):
        conn, resp = self.open("time.sleep(60)")
        start = time.monotonic()
        body = resp.read()
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(len(body) % 188, 0)
        packets = [body[i:i + 188] for i in range(0, len(body), 188)]
        self.assertEqual(packets[:3], [b"G" + b"\x01" * 187] * 3)
        self.assertGreater(len(packets), 3)
        self.assertEqual(set(packets[3:]), {server.NULL_TS_PACKET})

    def test_client_leaving_during_silence_kills_the_pipeline(self):
        server.HANG_S = 60
        conn, resp = self.open(
            "import signal;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)")
        resp.read(188 * 3)
        self.assertEqual(self.pipeline_alive(), True)
        resp.close()
        conn.close()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if not self.pipeline_alive():
                return
            time.sleep(0.2)
        self.fail("pipeline outlived its client")


if __name__ == "__main__":
    unittest.main()
