"""plan: what attach would write, without writing it. attach: write the overlay into <project>/.observability/.
Nothing outside .observability/ is touched."""
from __future__ import annotations

import os
from pathlib import Path

from . import instrument, stack
from .detect import detect

DIR = ".observability"


def _pick(services: list[dict], name: str | None) -> list[dict]:
    if not name:
        return services
    chosen = [s for s in services if s["name"] == name or s["path"] == name]
    if not chosen:
        raise ValueError(f"no service named {name!r}; found: {', '.join(s['name'] for s in services) or 'none'}")
    return chosen


def _files(found: dict, services: list[dict], mode: str, backends: tuple[str, ...]) -> dict[str, tuple[str, str]]:
    """relative path -> (purpose, content)"""
    ns = Path(found["project"]).name
    f: dict[str, tuple[str, str]] = {
        "otelcol-config.yaml": ("OpenTelemetry Collector: OTLP in, traces/metrics/logs out to the backends",
                                stack.collector_config(services, mode, backends)),
    }
    if "jaeger" in backends:
        f["jaeger-config.yaml"] = ("Jaeger v2 (traces, in memory)", stack.jaeger_config(mode))
    if "prometheus" in backends:
        f["prometheus.yaml"] = ("Prometheus (metrics, pushed by the Collector over OTLP)", stack.prometheus_config(mode))
    if "grafana" in backends:
        f["grafana/provisioning/datasources/otel-attach.yaml"] = ("Grafana data sources: Prometheus, Jaeger, OpenSearch",
                                                                  stack.grafana_datasources(mode, backends))
        f["grafana/provisioning/dashboards/otel-attach.yaml"] = ("Grafana dashboard provider", stack.grafana_dashboard_provider())
        f["grafana/provisioning/dashboards/otel-attach/overview.json"] = (
            "Starter dashboard: rate, errors, latency per operation" + (", JVM" if any(s["language"] == "java" for s in services) else ""),
            stack.grafana_dashboard(services))
    if mode == "compose":
        f["compose.yaml"] = ("The stack in containers: " + ", ".join(["otel-collector", *backends]),
                             stack.compose_file(services, backends))
    multi = len(services) > 1
    for s in services:
        sub = f"{s['name']}/" if multi else ""
        f[f"{sub}otel.env"] = (f"OTEL_* settings for {s['name']}", instrument.env_file(s, ns))
        run = instrument.run_script(s)
        if run:
            f[f"{sub}run-with-otel.sh"] = (f"Starts {s['name']}'s usual command with OpenTelemetry attached", run)
        if s["language"] == "java":
            f[f"{sub}get-java-agent.sh"] = (f"Downloads the OpenTelemetry Java agent v{stack.JAVA_AGENT_VERSION}",
                                            instrument.java_agent_script())
        f[f"{sub}INSTRUMENT.md"] = (f"How {s['name']} is instrumented, and what it sends", instrument.guide(s))
    f["README.md"] = ("What was attached and how to start it", _readme(found, services, mode, backends))
    f[".gitignore"] = ("Keeps the downloaded agent and local data out of git", "agent/\ndata/\n")
    return f


def _readme(found: dict, services: list[dict], mode: str, backends: tuple[str, ...]) -> str:
    urls = {"jaeger": "Jaeger UI: http://localhost:16686", "prometheus": "Prometheus: http://localhost:9090",
            "opensearch": "OpenSearch: http://localhost:9200 (index otel-logs-*)", "grafana": "Grafana: http://localhost:3000"}
    start = ("docker compose -f .observability/compose.yaml up -d      # or: podman compose -f ... up -d" if mode == "compose" else
             "otelcol-contrib --config .observability/otelcol-config.yaml   # and the backends, each with its config here")
    lines = [f"# Observability for {Path(found['project']).name}", "", stack.ATTRIBUTION, "",
             "Nothing outside this folder was changed.", "", "## Start", "", "```bash", start]
    for s in services:
        sub = f"{s['name']}/" if len(services) > 1 else ""
        lines.append(f".observability/{sub}run-with-otel.sh {s.get('run_hint') or '<your usual command>'}")
    lines += ["otel-attach verify .            # sends a test span, metric and log, then checks each backend", "```", "",
              "## Where to look", "", *[f"- {urls[b]}" for b in backends],
              "", "## Services", ""]
    for s in services:
        lines.append(f"- **{s['name']}** ({s['language']}, {s['build_tool']}{', ' + ', '.join(s['frameworks']) if s['frameworks'] else ''}): "
                     f"{instrument.SUPPORT.get(s['language'], ('guidance only', False))[0]}")
    return "\n".join(lines) + "\n"


def plan(project: str | Path, service: str | None = None, mode: str = "compose", backends=stack.BACKENDS) -> dict:
    found = detect(project)
    services = _pick(found["services"], service)
    files = _files(found, services, mode, tuple(backends))
    out = Path(found["project"]) / DIR
    return {"project": found["project"], "write_to": str(out), "mode": mode, "backends": list(backends),
            "services": [{k: s[k] for k in ("name", "path", "language", "build_tool", "frameworks", "entry", "run_hint",
                                             "main_port", "logging", "existing_otel", "metrics_endpoint")} for s in services],
            "files": [{"path": f"{DIR}/{p}", "purpose": why, "exists": (out / p).exists()} for p, (why, _) in files.items()],
            "source_changes": "none",
            "warnings": ([f"{s['name']} already uses OpenTelemetry ({', '.join(s['existing_otel'])}): the agent may double-instrument; "
                          "point its exporter at the Collector instead" for s in services if s["existing_otel"]] +
                         [f"{s['name']}: no port found; the Collector won't scrape it" for s in services
                          if s.get("metrics_endpoint") and not s.get("ports")])}


def attach(project: str | Path, service: str | None = None, mode: str = "compose", backends=stack.BACKENDS,
           force: bool = False) -> dict:
    p = plan(project, service, mode, backends)
    found = detect(project)
    services = _pick(found["services"], service)
    out = Path(p["write_to"])
    clash = [f["path"] for f in p["files"] if f["exists"]]
    if clash and not force:
        raise FileExistsError(f"{len(clash)} files already exist in {out} (e.g. {clash[0]}); pass force=True to overwrite")
    written = []
    for rel, (_, content) in _files(found, services, mode, tuple(backends)).items():
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)
        if rel.endswith(".sh"):
            os.chmod(dest, 0o755)
        written.append(str(dest.relative_to(out.parent)))
    (out / "data").mkdir(exist_ok=True)
    return {**p, "written": written}
