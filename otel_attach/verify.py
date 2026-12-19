"""verify: send one test span, metric and log through the Collector (OTLP/HTTP, JSON), then ask each backend whether
it arrived. With service=..., also check that the real service's own telemetry is there."""
from __future__ import annotations

import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TEST_SERVICE = "otel-attach-verify"


def _http(method: str, url: str, body: dict | None = None, timeout: float = 5) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="ignore")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="ignore")
    except OSError as e:
        return 0, f"{type(e).__name__}: {e}"


def _resource(service: str) -> dict:
    return {"attributes": [{"key": "service.name", "value": {"stringValue": service}},
                           {"key": "service.namespace", "value": {"stringValue": "otel-attach"}}]}


def send_test(otlp_http: str = "http://localhost:4318", service: str = TEST_SERVICE) -> dict:
    now = time.time_ns()
    trace_id, span_id = secrets.token_hex(16), secrets.token_hex(8)
    spans = {"resourceSpans": [{"resource": _resource(service), "scopeSpans": [{"scope": {"name": "otel-attach"}, "spans": [{
        "traceId": trace_id, "spanId": span_id, "name": "otel-attach verify", "kind": 2,
        "startTimeUnixNano": str(now - 5_000_000), "endTimeUnixNano": str(now),
        "attributes": [{"key": "http.request.method", "value": {"stringValue": "GET"}},
                       {"key": "url.path", "value": {"stringValue": "/verify"}}]}]}]}]}
    metrics = {"resourceMetrics": [{"resource": _resource(service), "scopeMetrics": [{"scope": {"name": "otel-attach"}, "metrics": [{
        "name": "otel_attach.verify", "unit": "1", "sum": {"aggregationTemporality": 2, "isMonotonic": True,
                                                         "dataPoints": [{"asInt": "1", "startTimeUnixNano": str(now - 1_000_000_000),
                                                                         "timeUnixNano": str(now)}]}}]}]}]}
    logs = {"resourceLogs": [{"resource": _resource(service), "scopeLogs": [{"scope": {"name": "otel-attach"}, "logRecords": [{
        "timeUnixNano": str(now), "severityNumber": 9, "severityText": "INFO",
        "body": {"stringValue": f"otel-attach verify {trace_id}"}, "traceId": trace_id, "spanId": span_id}]}]}]}
    sent = {}
    for signal, body in (("traces", spans), ("metrics", metrics), ("logs", logs)):
        code, text = _http("POST", f"{otlp_http.rstrip('/')}/v1/{signal}", body)
        sent[signal] = "accepted" if code == 200 else f"refused ({code}: {text[:120]})"
    return {"trace_id": trace_id, "sent": sent}


def _until(check, wait_s: float) -> tuple[bool, str]:
    deadline, last = time.time() + wait_s, ""
    while True:
        ok, last = check()
        if ok or time.time() > deadline:
            return ok, last
        time.sleep(2)


def check_backends(trace_id: str, service: str = TEST_SERVICE, jaeger: str = "http://localhost:16686",
                   prometheus: str = "http://localhost:9090", opensearch: str = "http://localhost:9200",
                   grafana: str = "http://localhost:3000", logs_file: str | None = None, wait_s: float = 45,
                   backends=("jaeger", "prometheus", "opensearch", "grafana")) -> dict:
    out = {}
    if "jaeger" in backends:
        def j():
            code, text = _http("GET", f"{jaeger}/api/v3/traces/{trace_id}")
            return code == 200 and "resourceSpans" in text, f"HTTP {code}"
        out["jaeger"] = _until(j, wait_s)
    if "prometheus" in backends:
        def p():
            q = urllib.parse.quote(f'otel_attach_verify_total{{service_name="{service}"}}')
            code, text = _http("GET", f"{prometheus}/api/v1/query?query={q}")
            return code == 200 and '"result":[{' in text.replace(" ", ""), f"HTTP {code}"
        out["prometheus"] = _until(p, wait_s)
    if "opensearch" in backends:
        def o():
            code, text = _http("GET", f"{opensearch}/otel-logs-*/_search?q=traceId:{trace_id}")
            return code == 200 and '"total":{"value":0' not in text.replace(" ", "") and trace_id in text, f"HTTP {code}"
        out["opensearch"] = _until(o, wait_s)
    elif logs_file:
        def f():
            p = Path(logs_file)
            return p.exists() and trace_id in p.read_text(errors="ignore"), "file " + ("present" if p.exists() else "missing")
        out["logs_file"] = _until(f, wait_s)
    if "grafana" in backends:
        def g():
            code, text = _http("GET", f"{grafana}/api/health")
            return code == 200 and '"database"' in text, f"HTTP {code}"
        out["grafana"] = _until(g, min(wait_s, 20))
    return {k: ("ok" if ok else f"not found ({why})") for k, (ok, why) in out.items()}


def check_service(service: str, jaeger: str = "http://localhost:16686", prometheus: str = "http://localhost:9090",
                  logs_file: str | None = None, opensearch: str | None = None) -> dict:
    """What the real service has sent so far: span names in Jaeger, metric names in Prometheus, log lines."""
    out: dict = {}
    code, text = _http("GET", f"{jaeger}/api/v3/services")
    out["jaeger_services"] = json.loads(text).get("services") if code == 200 else f"HTTP {code}"
    code, text = _http("GET", f"{jaeger}/api/v3/operations?service={urllib.parse.quote(service)}")
    out["span_names"] = sorted({o["name"] for o in json.loads(text).get("operations") or []}) if code == 200 else f"HTTP {code}"
    q = urllib.parse.quote(f'count by (__name__) ({{service_name="{service}"}})')
    code, text = _http("GET", f"{prometheus}/api/v1/query?query={q}")
    if code == 200:
        names = sorted(r["metric"]["__name__"] for r in json.loads(text)["data"]["result"])
        out["metric_names"] = names
    else:
        out["metric_names"] = f"HTTP {code}"
    if logs_file and Path(logs_file).exists():
        n = sum(1 for line in Path(logs_file).read_text(errors="ignore").splitlines() if f'"{service}"' in line)
        out["log_batches_in_file"] = n
    if opensearch:
        code, text = _http("GET", f"{opensearch}/otel-logs-*/_count?q=resource.attributes.service@name:{urllib.parse.quote(service)}")
        out["opensearch_log_count"] = json.loads(text).get("count") if code == 200 else f"HTTP {code}"
    return out


def verify(project: str | Path = ".", service: str | None = None, mode: str = "compose", wait_s: float = 45,
           backends=("jaeger", "prometheus", "opensearch", "grafana")) -> dict:
    logs_file = str(Path(project) / ".observability" / "data" / "logs.jsonl") if "opensearch" not in backends else None
    sent = send_test()
    res = {"collector": sent["sent"], "backends": check_backends(sent["trace_id"], logs_file=logs_file, wait_s=wait_s,
                                                                backends=backends)}
    if service:
        res["service"] = check_service(service, logs_file=logs_file,
                                       opensearch="http://localhost:9200" if "opensearch" in backends else None)
    res["ok"] = all(v == "accepted" for v in sent["sent"].values()) and all(v == "ok" for v in res["backends"].values())
    return res
