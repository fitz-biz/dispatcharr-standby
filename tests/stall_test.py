"""Pauses a fake live feed mid-stream and checks the sidecar keeps sending.

Runs inside the image: python3 stall_test.py /opt/sidecar/server.py
"""
import http.server
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

PORT = int(os.environ.get("TEST_PORT", "8199"))
FEED_PORT = PORT + 1
WARMUP_S = float(os.environ.get("WARMUP_S", "15"))
STALL_S = float(os.environ.get("STALL_S", "20"))
RECOVER_S = float(os.environ.get("RECOVER_S", "25"))
# Dispatcharr declares a stream dead after 10s without data.
MAX_GAP_S = float(os.environ.get("MAX_GAP_S", "8"))

flowing = threading.Event()
flowing.set()
connections = []


class Feed(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        connections.append(time.monotonic())
        proc = subprocess.Popen(
            ["gst-launch-1.0", "-q",
             "videotestsrc", "is-live=true", "pattern=ball", "!",
             "video/x-raw,width=320,height=180,framerate=30/1", "!",
             "x264enc", "tune=zerolatency", "speed-preset=ultrafast",
             "key-int-max=30", "bitrate=800", "!", "h264parse", "!", "mux.",
             "audiotestsrc", "is-live=true", "!",
             "audio/x-raw,rate=48000,channels=2", "!",
             "avenc_aac", "!", "aacparse", "!", "mux.",
             "mpegtsmux", "name=mux", "!", "fdsink", "fd=1"],
            stdout=subprocess.PIPE)
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        try:
            while chunk := proc.stdout.read1(65536):
                flowing.wait()
                self.wfile.write(chunk)
        except OSError:
            pass
        finally:
            proc.kill()
            proc.wait()


def pids(data):
    return [((data[i + 1] & 0x1F) << 8) | data[i + 2]
            for i in range(0, len(data) - 187, 188)]


def main():
    feed = http.server.ThreadingHTTPServer(("127.0.0.1", FEED_PORT), Feed)
    feed.daemon_threads = True
    threading.Thread(target=feed.serve_forever, daemon=True).start()
    env = dict(os.environ, PORT=str(PORT))
    sidecar = subprocess.Popen([sys.executable, sys.argv[1]], env=env)
    media, anything, captured = [], [], bytearray()
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=1)
                break
            except OSError:
                time.sleep(0.2)
        query = urllib.parse.urlencode({"u": f"http://127.0.0.1:{FEED_PORT}/live.ts"})
        resp = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/stream?w=640&h=360&{query}")

        def read():
            pending = b""
            while data := resp.read1(65536):
                now = time.monotonic()
                anything.append(now)
                captured.extend(data)
                pending += data
                whole = len(pending) - len(pending) % 188
                if any(pid != 0x1FFF for pid in pids(pending[:whole])):
                    media.append(now)
                pending = pending[whole:]

        threading.Thread(target=read, daemon=True).start()
        time.sleep(WARMUP_S)
        start = time.monotonic()
        flowing.clear()
        print("feed paused", flush=True)
        time.sleep(STALL_S)
        flowing.set()
        print("feed resumed", flush=True)
        resumed = time.monotonic()
        time.sleep(RECOVER_S)
        end = time.monotonic()
    finally:
        sidecar.terminate()

    if os.environ.get("CAPTURE"):
        with open(os.environ["CAPTURE"], "wb") as f:
            f.write(captured)

    def gaps(times):
        points = [start] + [t for t in times if start <= t <= end] + [end]
        return max((b - a, a - start) for a, b in zip(points, points[1:]))

    media_gap, at = gaps(media)
    print(f"warmup media reads: {sum(t < start for t in media)}")
    any_gap = gaps(anything)[0]
    print(f"longest gap, any data: {any_gap:.1f}s")
    print(f"longest gap, media:    {media_gap:.1f}s (from {at:.1f}s after the pause)")
    print("feed connections at:", [round(t - start, 1) for t in connections])
    misaligned = sum(captured[i] != 0x47 for i in range(0, len(captured) - 187, 188))
    print(f"misaligned TS packets: {misaligned}")
    # A stalled source is reopened about every 6s, so a quiet tail means it is live.
    recovered = connections[-1] < end - 10
    print(f"returned to the live feed: {recovered}")
    ok = (recovered and any(t < start for t in media) and any(t > resumed for t in media)
          and media_gap < MAX_GAP_S and any_gap < 3 and misaligned == 0)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
