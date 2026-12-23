# otel-attach

### Give it a project. It attaches standard OpenTelemetry observability without touching your code.

[![otel-attach explained in under 2 minutes: a narrated, animated explainer](docs/video/otel-attach-explainer.png)](https://ingaleniranjan365.github.io/prodproxy/video/#otel-attach)

*A narrated explainer, under 2 minutes ([watch](https://ingaleniranjan365.github.io/prodproxy/video/#otel-attach), [download](docs/video/otel-attach-explainer.mp4)).*

otel-attach reads a repository and works out what runs in it: languages, frameworks, entry points, ports, logging, and
any metrics or OpenTelemetry already there. Then it writes everything needed to see that service's traces, metrics and
logs into one folder, `.observability/`:
- an OpenTelemetry Collector;
- Jaeger for traces, Prometheus for metrics, OpenSearch for logs;
- Grafana with data sources and a starter dashboard;
- for each service, a wrapper that starts it with OpenTelemetry attached.

The stack's layout follows the [OpenTelemetry Astronomy Shop](https://github.com/open-telemetry/opentelemetry-demo),
the reference project for how a system of services is observed, down to the component versions and exporter names.
It runs as a CLI, or as an MCP server so a coding agent can make the project it's working on observable.

[![otel-attach architecture: detect, plan, attach and verify write .observability/; the service runs with OpenTelemetry attached and sends OTLP to a Collector, which feeds Jaeger, Prometheus and OpenSearch, with Grafana on top](docs/img/architecture.png)](docs/architecture.svg)

## Why

Most services start life with logs to stdout and nothing else. Adding observability properly takes a day of reading:
which agent or SDK fits this language, the Collector's pipelines, Prometheus's OTLP receiver, Jaeger v2's
configuration, Grafana provisioning, and the environment variables that tie them together. The Astronomy Shop shows
the right answer, but it's built for its own 15 services.

otel-attach turns that answer into a repeatable step: detect, show the plan, write the files, then prove the data
arrives. It's also the first half of [prodproxy](https://github.com/ingaleniranjan365/prodproxy): otel-attach makes a
project observable, and prodproxy reads that observability, read-only, to build a production-like replica for a coding
agent. When a project has no observability at all, prodproxy calls otel-attach itself: `detect` tells it how to run
the service, and the service runs with OpenTelemetry attached while the agent reproduces the bug and proves its fix
([prodproxy's local evidence](https://github.com/ingaleniranjan365/prodproxy/blob/main/docs/WITHOUT_PRODUCTION.md#local-evidence)).

## Two-minute start

```bash
uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach plan /path/to/project
uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach attach /path/to/project
cd /path/to/project
docker compose -f .observability/compose.yaml up -d        # or: podman compose -f .observability/compose.yaml up -d
.observability/run-with-otel.sh <the command you normally use>
otel-attach verify . --service <name>                     # test signals in, every backend checked
```

Then open Jaeger at http://localhost:16686, Prometheus at http://localhost:9090 and Grafana at http://localhost:3000
(the *Service overview (otel-attach)* dashboard).

| Command | What it does |
|---|---|
| `detect [path]` | What runs here: each service's language, build tool, frameworks, main entry point (and the other candidates), ports, logging library, existing OpenTelemetry, and a Prometheus endpoint it already serves. Reads files only. |
| `plan [path]` | The files `attach` would write, each with its purpose, plus warnings (for example, a service that already uses OpenTelemetry). Writes nothing. |
| `attach [path]` | Writes the files into `<path>/.observability/`. Refuses to overwrite files unless you pass `--force`. Never edits anything outside that folder. |
| `verify [path]` | Sends one test span, metric and log to the Collector over OTLP/HTTP, then asks Jaeger, Prometheus, OpenSearch and Grafana whether each arrived. With `--service`, it also lists that service's own span names, metric names and log count. |

Options: `--service` picks one service in a repository with several. `--mode host` writes configs for binaries on
your machine, with ports moved so they don't collide, for a machine without containers. `--without opensearch,grafana`
leaves backends out; logs then go to `.observability/data/logs.jsonl`.

### For a coding agent (MCP)

```bash
claude mcp add otel-attach -- uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach-mcp
```

Tools: `detect_project`, `plan_observability`, `attach_observability`, `verify_observability`. The server's
instructions tell the agent to show the plan to the developer before writing.

## How detection works

Detection reads files only: it never runs the project and never touches the network.
- **Services:** every build file is a service candidate: `build.gradle`, `pom.xml`, `pyproject.toml`,
  `requirements.txt`, `package.json`, `go.mod`, `Cargo.toml` and others. A Gradle or Maven submodule inside a project
  already found is skipped.
- **Frameworks:** library markers in build files and imports, for example `io.vertx`, `spring-boot`, `fastapi`,
  `"express"` or `gin-gonic/gin`.
- **Entry point:**
  - Java: the main class from the build file, plus every other class with a `main` method.
  - Python: `[project.scripts]`, or a file that calls `uvicorn.run` or has a `__main__` block.
  - Node: `main` and the `start` script.
  - Go: each `package main` directory.
- **Ports:** in order of trust, config files (`"port": 8081`, `server.port=8080`), then code (`.listen(3001)`,
  `port=8000`, `":9000"`), then a Dockerfile's `EXPOSE`. The most trusted one is the service's main port.
- **Logging and metrics:** Logback, Log4j 2, SLF4J, pino, winston, zap and others; an existing Prometheus route
  (`.route("/metrics")`, `/actuator/prometheus`), which the Collector then scrapes too.
- **Existing OpenTelemetry:** OpenTelemetry dependencies are flagged, with a warning not to double-instrument.

## What gets attached

```
.observability/
├── compose.yaml              Collector, Jaeger, Prometheus, OpenSearch, Grafana (local settings)
├── otelcol-config.yaml       OTLP in; traces → Jaeger, metrics → Prometheus, logs → OpenSearch; span metrics
├── jaeger-config.yaml        Jaeger v2, in-memory storage, Monitor tab reading span metrics from Prometheus
├── prometheus.yaml           OTLP receiver settings, resource attributes promoted to labels
├── grafana/provisioning/     data sources (Prometheus, Jaeger, OpenSearch) and the starter dashboard
├── otel.env                  standard OTEL_* variables: service name, endpoint, exporters, intervals
├── run-with-otel.sh          starts your usual command with OpenTelemetry attached
├── get-java-agent.sh         (Java) downloads the OpenTelemetry Java agent
├── INSTRUMENT.md             what is instrumented, what it sends, and how to go further
└── README.md                 how to start it, where to look
```

The Collector pipelines follow the Astronomy Shop's:
- **Exporters:** `otlp_grpc/jaeger`, `otlp_http/prometheus` (pushing to Prometheus's `/api/v1/otlp`) and `opensearch`.
- **Span metrics:** the `span_metrics` connector turns every span into rate, error and latency metrics per operation.
  That gives services without their own metrics a RED dashboard.
- **Processors:** `memory_limiter` and `resource_detection`.

Component versions are the ones the Astronomy Shop pins: Collector contrib 0.166.0, Jaeger 2.23.0, Prometheus
3.16.0, OpenSearch 3.10.1, Grafana 13.3.2 and the Java agent 2.34.0.

| Language | How | Code change |
|---|---|---|
| Java, Kotlin | OpenTelemetry Java agent through `JAVA_TOOL_OPTIONS`. HTTP servers and clients, Vert.x, Spring, JDBC, Kafka, gRPC, schedulers; JVM metrics; Logback, Log4j 2 and JUL logs with trace ids | None |
| Python | `opentelemetry-instrument` from `opentelemetry-distro`; `opentelemetry-bootstrap` adds instrumentations for the libraries it finds; stdlib logging exported | None |
| Node.js | `@opentelemetry/auto-instrumentations-node` via `--require`; pino, winston and bunyan logs get trace ids | None |
| Go | SDK setup with `autoexport` and `otelhttp`, as a snippet in `INSTRUMENT.md` | A few lines in `main()`, which you add |
| Others (Rust, Ruby, PHP, .NET) | Detected; the stack works, and you point the language's SDK at the Collector | Yes |

## Try it on LSM-DB

[LSM-DB](https://github.com/ingaleniranjan365/lsmdb) is a Java key-value store with a Vert.x HTTP API. It had no
tracing and no log shipping. This is a real run, with the full output in [docs/LSMDB.md](docs/LSMDB.md).

**Detect** found the Vert.x main class among three candidates, port 8081 from `conf/config.json`, SLF4J logging, and
the existing `/metrics` route:

```json
"entry": "com.vertx.MainVerticle",
"other_entries": ["com.chatgpt_db.KeyValueDatabaseApp", "com.spring_boot.Main"],
"run_hint": "java -jar build/libs/com.lsmdb-vertx-fat.jar",
"main_port": 8081, "logging": ["slf4j"], "metrics_endpoint": "/metrics"
```

**Attach, run, verify.** The stack ran as binaries, with no containers. LSM-DB ran through `run-with-otel.sh` and
got 5,000 writes and 800 reads. `verify --service com.lsmdb` then showed:
- **Traces in Jaeger:** `PUT /element/:id/timestamp/:timestamp`, `GET /latest/element/:id`, `GET /metrics`, plus
  `1.Merge Segments`, LSM-DB's scheduled merge job, which the agent picked up from the scheduler.
- **Metrics in Prometheus:** JVM memory, GC, threads and CPU; `http_server_request_duration_seconds`; and the span
  metrics. Every starter-dashboard query returned data, for example about 32 writes a second and a 76 ms p99.
- **Logs:** 288 log records from Vert.x, Netty and LSM-DB, with trace ids where a request was in progress.

**It found a bug on the first run.** LSM-DB's own `/metrics` endpoint answers `500 Invalid registry: null`. The
Micrometer registry is never set up, so the metrics route has always been broken. The Collector's scrape logged it,
and the dashboard's error panel showed `GET /metrics` failing.

To repeat it on a Mac with Docker or Podman (LSM-DB must build first: `./gradlew shadowJar`):

```bash
cd ~/code/lsmdb && uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach attach . && podman compose -f .observability/compose.yaml up -d && sleep 60 && (.observability/run-with-otel.sh java -jar build/libs/com.lsmdb-vertx-fat.jar > /tmp/lsmdb-otel.log 2>&1 &) && sleep 20 && for i in $(seq 1 300); do curl -s -o /dev/null -X PUT -H 'Content-Type: application/json' -d "{\"id\":\"k$i\",\"timestamp\":\"2016-01-01T00:00:00Z\"}" "http://localhost:8081/element/k$i/timestamp/2016-01-01T00:00:00Z"; done && uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach verify . --service com.lsmdb
```

## What was verified, and what wasn't

Verified in a Linux workspace without containers:
- The Collector, Jaeger and Prometheus binaries, at the versions the stack pins, accept every generated config. The
  tests run `otelcol-contrib validate`, `jaeger validate` and `promtool check config` against configs for five sample
  projects, in both modes.
- The end-to-end run on LSM-DB above, with the real OpenTelemetry Java agent 2.34.0 downloaded by `get-java-agent.sh`.

Not verified yet:
- `compose.yaml` hasn't been started in containers, because the workspace had no container runtime.
- OpenSearch and Grafana haven't been run: their downloads weren't reachable from the workspace. Their configs follow
  the Astronomy Shop's, but the OpenSearch log path, the Grafana dashboards and Grafana's Jaeger data source need a
  first run on a machine with Docker or Podman (the command above).
- The Python, Node and Go wrappers are generated and checked for shape, but haven't been run against a real service.

## Limits

- **Local use only.** The compose file switches OpenSearch security off and lets anyone into Grafana as admin. Don't
  expose these ports.
- **Recent traces only.** Jaeger keeps traces in memory; Prometheus keeps 7 days.
- **Services must be reachable from the containers.** The Collector scrapes a service's existing `/metrics` on the
  host through `host.docker.internal`. On Podman older than 5, change that to `host.containers.internal`.
- **Detection is heuristic.** Every guess comes with its evidence, and `plan` shows it before anything is written.

## Tests

```bash
uv run python tests/test_detect.py    # one sample project per language, plus LSM-DB if cloned next to this repo
uv run python tests/test_attach.py    # writes only .observability/, everything parses, real binaries validate it
uv run python tests/test_verify.py    # verify against a fake Collector and backends
```

`test_attach.py` uses the Collector, Jaeger and promtool binaries when it finds them (`OTELCOL`, `JAEGER`, `PROMTOOL`).
Without them, it checks that everything parses.

## License

Apache-2.0. The stack's layout and versions follow the OpenTelemetry Astronomy Shop (Apache-2.0); see [NOTICE](NOTICE).
