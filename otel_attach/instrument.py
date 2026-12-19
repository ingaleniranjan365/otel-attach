"""Per-language instrumentation, without editing the service's code: an environment file with the standard OTEL_*
settings, and a wrapper that starts the service's usual command with OpenTelemetry attached."""
from __future__ import annotations

from .stack import JAVA_AGENT_VERSION

AGENT_URL = ("https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/"
             f"v{JAVA_AGENT_VERSION}/opentelemetry-javaagent.jar")

SUPPORT = {  # language -> (how, zero-code?)
    "java": ("OpenTelemetry Java agent (-javaagent), the same agent the Astronomy Shop's ad and fraud-detection services use", True),
    "python": ("opentelemetry-instrument from opentelemetry-distro", True),
    "node": ("@opentelemetry/auto-instrumentations-node, loaded with --require", True),
    "go": ("OpenTelemetry Go SDK: a code change (snippet in INSTRUMENT.md), as Go has no runtime agent", False),
}


def env_file(svc: dict, namespace: str) -> str:
    lang = svc["language"]
    lines = [
        f"# OpenTelemetry settings for {svc['name']} (standard OTEL_* variables, see opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/)",
        f"OTEL_SERVICE_NAME={svc['name']}",
        f"OTEL_RESOURCE_ATTRIBUTES=service.namespace={namespace},deployment.environment.name=local",
        "OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318",
        "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf",
        "OTEL_TRACES_EXPORTER=otlp",
        "OTEL_METRICS_EXPORTER=otlp",
        "OTEL_LOGS_EXPORTER=otlp",
        "OTEL_METRIC_EXPORT_INTERVAL=15000",
        "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative",
        "OTEL_SEMCONV_STABILITY_OPT_IN=http",
    ]
    if lang == "python":
        lines += ["OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true", "OTEL_PYTHON_LOG_CORRELATION=true"]
    if lang == "node":
        lines += ["OTEL_NODE_RESOURCE_DETECTORS=env,host,os,process"]
    return "\n".join(lines) + "\n"


def _env_loader() -> str:
    return ('here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
            'set -a; . "$here/otel.env"; set +a\n')


def run_script(svc: dict) -> str | None:
    lang = svc["language"]
    head = ("#!/usr/bin/env bash\n"
            f"# Starts {svc['name']} with OpenTelemetry attached. Usage: .observability/run-with-otel.sh <your usual command>\n"
            f"#   e.g. .observability/run-with-otel.sh {svc.get('run_hint') or '<command>'}\n"
            "set -euo pipefail\n" + _env_loader())
    if lang == "java":
        return head + (
            'agent="$here/agent/opentelemetry-javaagent.jar"\n'
            '[ -f "$agent" ] || "$here/get-java-agent.sh"\n'
            'export JAVA_TOOL_OPTIONS="${JAVA_TOOL_OPTIONS:-} -javaagent:$agent"\n'
            'exec "$@"\n')
    if lang == "python":
        return head + (
            'command -v opentelemetry-instrument >/dev/null || {\n'
            '  echo "install first: pip install opentelemetry-distro opentelemetry-exporter-otlp && opentelemetry-bootstrap -a install" >&2; exit 1; }\n'
            'exec opentelemetry-instrument "$@"\n')
    if lang == "node":
        return head + (
            '[ -d node_modules/@opentelemetry/auto-instrumentations-node ] || {\n'
            '  echo "install first: npm install --save-dev @opentelemetry/api @opentelemetry/auto-instrumentations-node" >&2; exit 1; }\n'
            'export NODE_OPTIONS="${NODE_OPTIONS:-} --require @opentelemetry/auto-instrumentations-node/register"\n'
            'exec "$@"\n')
    if lang == "go":
        return head + 'exec "$@"   # the SDK in your code reads otel.env; see INSTRUMENT.md\n'
    return None


def java_agent_script() -> str:
    return ("#!/usr/bin/env bash\n"
            f"# Downloads the OpenTelemetry Java agent v{JAVA_AGENT_VERSION} (the version the Astronomy Shop pins).\n"
            "set -euo pipefail\n"
            'here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
            'mkdir -p "$here/agent"\n'
            f'curl -fL --retry 3 -o "$here/agent/opentelemetry-javaagent.jar.part" "{AGENT_URL}"\n'
            'mv "$here/agent/opentelemetry-javaagent.jar.part" "$here/agent/opentelemetry-javaagent.jar"\n'
            'echo "agent: $here/agent/opentelemetry-javaagent.jar"\n')


def guide(svc: dict) -> str:
    lang, name = svc["language"], svc["name"]
    how, zero = SUPPORT.get(lang, ("no automatic instrumentation for this language yet", False))
    out = [f"# Instrumenting {name} ({lang})", "", f"How: {how}.", ""]
    if lang == "java":
        logs = ", ".join(svc.get("logging") or []) or "your logging library"
        out += ["Run your usual command through the wrapper:", "", "```bash",
                f".observability/run-with-otel.sh {svc.get('run_hint') or 'java -jar <app>.jar'}", "```", "",
                "The agent creates server and client spans for the libraries it knows (HTTP servers and clients, Vert.x,",
                "Spring, JDBC, Kafka, gRPC and more), exports JVM metrics (memory, GC, threads, CPU), and sends log",
                f"records from Logback, Log4j 2 and java.util.logging with the trace id attached. Detected logging: {logs}.",
                "No logging config change is needed: the agent installs its appenders at runtime.", "",
                "Custom spans later: add io.opentelemetry:opentelemetry-api and use @WithSpan, or",
                "GlobalOpenTelemetry.getTracer(...). Turn a library off with OTEL_INSTRUMENTATION_<NAME>_ENABLED=false."]
        if svc.get("existing_metrics"):
            out += ["", f"The service already serves Prometheus metrics at {svc.get('metrics_endpoint') or '(path not found)'}; "
                    "the Collector scrapes it too (receiver prometheus/services), so those metrics land next to the agent's."]
    elif lang == "python":
        out += ["```bash", "pip install opentelemetry-distro opentelemetry-exporter-otlp", "opentelemetry-bootstrap -a install",
                f".observability/run-with-otel.sh {svc.get('run_hint') or 'python app.py'}", "```", "",
                "opentelemetry-bootstrap installs the instrumentations for the libraries it finds (Flask, FastAPI, Django,",
                "requests, SQLAlchemy...). Logs from the standard logging module are exported with trace context.",
                "Under uvicorn or gunicorn with several workers, start with one worker, or use the post-fork hook."]
    elif lang == "node":
        out += ["```bash", "npm install --save-dev @opentelemetry/api @opentelemetry/auto-instrumentations-node",
                f".observability/run-with-otel.sh {svc.get('run_hint') or 'node index.js'}", "```", "",
                "This loads the auto-instrumentations (http, express, fastify, pg, redis, grpc...) before your code.",
                "Logs from pino, winston and bunyan get trace ids and are sent as OpenTelemetry logs."]
    elif lang == "go":
        out += ["Go needs a small code change. In main():", "", "```go",
                'import (',
                '  "go.opentelemetry.io/contrib/exporters/autoexport"',
                '  "go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"',
                '  "go.opentelemetry.io/otel"',
                '  sdktrace "go.opentelemetry.io/otel/sdk/trace"',
                ')', "",
                "exp, _ := autoexport.NewSpanExporter(ctx)        // reads OTEL_* from otel.env",
                "tp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exp))",
                "otel.SetTracerProvider(tp); defer tp.Shutdown(ctx)",
                'http.ListenAndServe(addr, otelhttp.NewHandler(mux, "server"))', "```", "",
                "Metrics: autoexport.NewMetricReader plus the runtime instrumentation; logs: the otelslog bridge.",
                "The Astronomy Shop's checkout and product-catalog services show the full setup."]
    else:
        out += ["otel-attach can't instrument this language automatically yet. The stack still works: point the",
                "language's OpenTelemetry SDK at OTEL_EXPORTER_OTLP_ENDPOINT from otel.env."]
    if not zero and lang in SUPPORT:
        out += ["", "This is the one case where otel-attach suggests a code change; it never makes it for you."]
    return "\n".join(out) + "\n"
