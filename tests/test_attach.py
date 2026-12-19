"""plan writes nothing; attach writes only .observability/, every YAML and JSON file parses, and the Collector,
Jaeger and Prometheus accept the configs when their binaries are available (OTELCOL, JAEGER, PROMTOOL)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixtures import FILES, make  # noqa: E402
from otel_attach import attach as att  # noqa: E402

BINS = {"otelcol": os.environ.get("OTELCOL", "/tmp/bins/otelcol-contrib"),
        "jaeger": os.environ.get("JAEGER", "/tmp/bins/jaeger-2.23.0-linux-amd64/jaeger"),
        "promtool": os.environ.get("PROMTOOL", "/tmp/bins/prometheus-3.16.0.linux-amd64/promtool")}


def tree(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


def check_parse(obs: Path) -> None:
    for p in obs.rglob("*"):
        if p.suffix in (".yaml", ".yml"):
            assert isinstance(yaml.safe_load(p.read_text()), dict), p
        elif p.suffix == ".json":
            json.loads(p.read_text())


def validate(obs: Path) -> list[str]:
    done = []
    runs = {"otelcol": [BINS["otelcol"], "validate", f"--config={obs / 'otelcol-config.yaml'}"],
            "jaeger": [BINS["jaeger"], "validate", f"--config={obs / 'jaeger-config.yaml'}"],
            "promtool": [BINS["promtool"], "check", "config", str(obs / "prometheus.yaml")]}
    for name, cmd in runs.items():
        if Path(cmd[0]).exists() and Path(cmd[-1].split("=")[-1]).exists():
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, (name, r.stdout[-500:], r.stderr[-500:])
            done.append(name)
    return done


def main() -> None:
    validated = set()
    for name in FILES:
        root = make(name)
        before = tree(root)
        plan = att.plan(root)
        assert plan["source_changes"] == "none" and not (root / ".observability").exists(), "plan must not write"
        for mode, backends in (("compose", ("jaeger", "prometheus", "opensearch", "grafana")), ("host", ("jaeger", "prometheus"))):
            res = att.attach(root, mode=mode, backends=backends, force=True)
            obs = root / ".observability"
            assert tree(root) - before == {f for f in tree(root) if f.startswith(".observability/")}, "wrote outside .observability"
            assert before <= tree(root), "removed a project file"
            check_parse(obs)
            assert (obs / "otel.env").read_text().count("OTEL_SERVICE_NAME=") == 1
            run = obs / "run-with-otel.sh"
            assert run.exists() and os.access(run, os.X_OK)
            assert ("compose.yaml" in "".join(res["written"])) == (mode == "compose")
            validated |= set(validate(obs))
            if mode == "compose":
                c = yaml.safe_load((obs / "compose.yaml").read_text())
                assert set(c["services"]) == {"otel-collector", "jaeger", "prometheus", "opensearch", "grafana"}
                col = yaml.safe_load((obs / "otelcol-config.yaml").read_text())
                assert col["service"]["pipelines"]["logs"]["exporters"] == ["debug", "opensearch"]
            else:
                col = yaml.safe_load((obs / "otelcol-config.yaml").read_text())
                assert "file/logs" in col["service"]["pipelines"]["logs"]["exporters"]
        try:
            att.attach(root)
            raise AssertionError("attach overwrote without force")
        except FileExistsError:
            pass
        if name == "java-vertx":
            assert (root / ".observability/get-java-agent.sh").exists()
            col = yaml.safe_load((root / ".observability/otelcol-config.yaml").read_text())
            job = col["receivers"]["prometheus/services"]["config"]["scrape_configs"][0]
            assert job["metrics_path"] == "/metrics" and job["static_configs"][0]["targets"] == ["127.0.0.1:8081"], job
        shutil.rmtree(root)
    print(f"ALL OK (attach){' — validated by ' + ', '.join(sorted(validated)) if validated else ' — binaries not found, parse checks only'}")


if __name__ == "__main__":
    main()
