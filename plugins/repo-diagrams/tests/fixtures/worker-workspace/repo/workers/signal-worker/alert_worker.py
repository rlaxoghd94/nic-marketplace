import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alert_schema import Alert


# Wait for an acknowledgement after each notification, checking at most every 100 ms.
ATTEMPTS = (("watch", 1000), ("urgent", 2000))
POLL_MS = 100


class SignalWorker:
    def __init__(self, ack_dir=Path("ack")):
        self.ack_dir = ack_dir
        self.phase = "idle"

    def process(self, alert: Alert):
        acknowledgement = self.ack_dir / alert.name
        for phase, timeout_ms in ATTEMPTS:
            self.phase = phase
            print(json.dumps({"alert": alert.name, "phase": phase}), flush=True)
            deadline = time.monotonic() + timeout_ms / 1000
            while time.monotonic() < deadline:
                if acknowledgement.is_file():
                    self.phase = "idle"
                    return
                remaining = max(0, deadline - time.monotonic())
                time.sleep(min(POLL_MS / 1000, remaining))
        self.phase = "idle"


class ReadyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/ready" else 404)
        self.end_headers()


def main():
    worker = SignalWorker()
    with ThreadingHTTPServer(("127.0.0.1", 8081), ReadyHandler) as probe:
        threading.Thread(target=probe.serve_forever, daemon=True).start()
        try:
            for line in sys.stdin:
                try:
                    alert = Alert.from_line(line)
                except (KeyError, TypeError, ValueError) as exc:
                    print(f"Skipping invalid alert: {exc}", file=sys.stderr)
                    continue
                worker.process(alert)
        finally:
            probe.shutdown()


if __name__ == "__main__":
    main()
