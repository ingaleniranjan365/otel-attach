# otel-attach on LSM-DB: a full run

[LSM-DB](https://github.com/ingaleniranjan365/lsmdb) is a Java key-value store: a log-structured merge tree behind a
Vert.x HTTP API. Before this run it had no tracing and no log shipping, and a `/metrics` route nobody had checked.
This is what otel-attach did with it, unedited except for trimming. The stack ran as binaries in a Linux workspace
with no container runtime (`--mode host`). OpenSearch and Grafana weren't available there, so logs went to a file
(`--without opensearch,grafana`).

## 1. Detect

`otel-attach detect lsmdb`:

```json
{
  "project": "lsmdb",
  "services": [
    {
      "name": "com.lsmdb",
      "path": ".",
      "language": "java",
      "build_tool": "gradle",
      "frameworks": [
        "spring-boot",
        "vertx",
        "spark-java"
      ],
      "entry": "com.vertx.MainVerticle",
      "other_entries": [
        "com.chatgpt_db.KeyValueDatabaseApp",
        "com.spring_boot.Main"
      ],
      "run_hint": "java -jar build/libs/<app>.jar",
      "ports": [
        8080,
        8081
      ],
      "main_port": 8081,
      "logging": [
        "slf4j"
      ],
      "existing_otel": [],
      "existing_metrics": [
        "micrometer"
      ],
      "metrics_endpoint": "/metrics",
      "evidence": [
        "build file build.gradle",
        "metrics endpoint /metrics in src/main/java/com/vertx/http/HttpRoutes.java",
        "main class com.vertx.MainVerticle from the build file",
        "port 8080: EXPOSE in dockerfiles/spark/Dockerfile",
        "port 8081: config conf/config.json"
      ]
    }
  ],
  "compose_files": [],
  "already_observable": false
}
```

The build file names the main class, and the other two `main` classes (an older Spark version and a Spring Boot
version) are listed as alternatives. Port 8081 comes from `conf/config.json`. Port 8080 belongs to a Dockerfile for
the Spark version, and the main-port ranking puts config first, so 8081 wins.

## 2. Plan and attach

`otel-attach plan lsmdb --mode host --without opensearch,grafana` listed nine files, all inside `.observability/`,
with `"source_changes": "none"`. `attach` wrote them. `get-java-agent.sh` downloaded the OpenTelemetry Java agent
2.34.0 from GitHub (26.6 MB). The generated `run-with-otel.sh`:

```bash
#!/usr/bin/env bash
# Starts com.lsmdb with OpenTelemetry attached. Usage: .observability/run-with-otel.sh <your usual command>
#   e.g. .observability/run-with-otel.sh java -jar build/libs/com.lsmdb-vertx-fat.jar
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
set -a; . "$here/otel.env"; set +a
agent="$here/agent/opentelemetry-javaagent.jar"
[ -f "$agent" ] || "$here/get-java-agent.sh"
export JAVA_TOOL_OPTIONS="${JAVA_TOOL_OPTIONS:-} -javaagent:$agent"
exec "$@"
```

## 3. Run

The stack, with each component's generated config:
- Prometheus 3.16.0 with `--web.enable-otlp-receiver`;
- Jaeger 2.23.0;
- the Collector (contrib 0.166.0).

Then LSM-DB: `.observability/run-with-otel.sh java -jar build/libs/com.lsmdb-vertx-fat.jar`. It got 5,000 writes
from 8–16 concurrent clients and 800 reads (all writes acknowledged; 600 reads found, 200 asked for keys that didn't
exist).

## 4. Verify

`otel-attach verify lsmdb --mode host --without opensearch,grafana --service com.lsmdb`:

```json
{
  "collector": {"traces": "accepted", "metrics": "accepted", "logs": "accepted"},
  "backends": {"jaeger": "ok", "prometheus": "ok", "logs_file": "ok"},
  "service": {
    "jaeger_services": ["otel-attach-verify", "jaeger", "com.lsmdb"],
    "span_names": ["GET /latest/element/:id", "GET /metrics", "PUT /element/:id/timestamp/:timestamp"],
    "metric_names": ["http_server_request_duration_seconds_bucket", "jvm_class_count", "jvm_cpu_recent_utilization_ratio",
                     "jvm_gc_duration_seconds_bucket", "jvm_memory_used_bytes", "jvm_thread_count", "...",
                     "traces_span_metrics_calls_total", "traces_span_metrics_duration_milliseconds_bucket", "up"],
    "log_batches_in_file": 5
  },
  "ok": true
}
```

Spans carry Vert.x route templates (`/element/:id/timestamp/:timestamp`), not raw paths, so they group properly.
Later, a fourth operation appeared: `1.Merge Segments`, an internal span for LSM-DB's scheduled merge job.

Logs: 288 records from Vert.x, Netty and LSM-DB's own classes, carrying trace ids when a request was in progress. No
logging config was changed: the agent installs its appenders at runtime.

## 5. The starter dashboard's queries, against the real Prometheus

| Panel | Result |
|---|---|
| Requests per second, by operation | `PUT /element/:id/timestamp/:timestamp` 31.7/s, `GET /latest/element/:id` 5.1/s, `GET /metrics` 0.08/s |
| Errors per second, by operation | `GET /metrics` 0.08/s, every scrape failing |
| Latency p95, by operation | `GET /latest/element/:id` 7.2 ms, `1.Merge Segments` 3.8 ms |
| Latency p50 and p99, all operations | 6.6 ms and 76.1 ms |
| JVM memory used, by pool | 8 pools, e.g. Metaspace 53 MB |
| JVM threads and CPU | 73 threads, 0.27% CPU after the load ended |

(Rates over a 3-minute window, taken a minute after the load.)

## 6. What it found

LSM-DB's `/metrics` returns `HTTP 500 Invalid registry: null` on every request. The route is wired to Vert.x's
`PrometheusScrapingHandler`, but Vert.x is never started with Micrometer metrics enabled, so there is no registry to
read. The Collector's scrape receiver logged the failure every 15 seconds, and the dashboard's error panel showed it.
Nobody had noticed, because nothing had been scraping it.
