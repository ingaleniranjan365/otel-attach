"""verify against a fake Collector and fake backends: it reports ok when each backend has the test signal, and
names the backend that doesn't."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from otel_attach import verify as v  # noqa: E402

SEEN: dict[str, str] = {}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/traces":
            SEEN["trace"] = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"]
        self._send(200, {})

    def do_GET(self):
        if self.path.startswith("/api/v3/traces/"):
            tid = self.path.rsplit("/", 1)[1]
            return self._send(200, {"result": {"resourceSpans": [{}]}}) if tid == SEEN.get("trace") else self._send(404, {})
        if self.path.startswith("/api/v1/query"):
            return self._send(200, {"status": "success", "data": {"result": [{"metric": {}, "value": [0, "1"]}]}})
        if self.path == "/api/health":
            return self._send(200, {"database": "ok"})
        self._send(404, {})


def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    sent = v.send_test(base)
    assert sent["sent"] == {"traces": "accepted", "metrics": "accepted", "logs": "accepted"}, sent
    res = v.check_backends(sent["trace_id"], jaeger=base, prometheus=base, grafana=base, wait_s=2,
                           backends=("jaeger", "prometheus", "grafana"))
    assert res == {"jaeger": "ok", "prometheus": "ok", "grafana": "ok"}, res
    res = v.check_backends("0" * 32, jaeger=base, prometheus="http://127.0.0.1:1", wait_s=1, backends=("jaeger", "prometheus"))
    assert res["jaeger"].startswith("not found") and res["prometheus"].startswith("not found"), res
    srv.shutdown()
    print("ALL OK (verify)")


if __name__ == "__main__":
    main()
