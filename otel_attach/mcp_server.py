"""otel-attach as an MCP server, so a coding agent can make the project it works on observable.

Run:  uvx --from git+https://github.com/ingaleniranjan365/otel-attach otel-attach-mcp   (stdio)
"""
from __future__ import annotations

import json

import anyio
from mcp.server.mcpserver import MCPServer

from . import attach as att
from . import stack
from .detect import detect
from .verify import verify

PLAYBOOK = """otel-attach adds standard OpenTelemetry observability to a project without editing its code.
1. detect_project: what runs here (languages, frameworks, entry points, ports, logging, existing OpenTelemetry).
2. plan_observability: the files it would write into .observability/, and why. Show the developer before writing.
3. attach_observability: write them. Then start the stack (the compose command in .observability/README.md) and run
   the service through .observability/run-with-otel.sh with its usual command.
4. verify_observability: a test span, metric and log go through the Collector; each backend is checked, and with
   service=..., the service's own spans, metrics and logs are listed."""

mcp = MCPServer("otel-attach", instructions=PLAYBOOK)


def _j(x) -> str:
    return json.dumps(x, indent=2, default=str)


def _b(without: str) -> tuple[str, ...]:
    drop = {b.strip() for b in without.split(",") if b.strip()}
    return tuple(b for b in stack.BACKENDS if b not in drop)


@mcp.tool()
async def detect_project(project_dir: str = ".") -> str:
    """Read the project (files only, no network, nothing run): services with language, build tool, frameworks,
    main entry point and other candidates, ports, logging library, existing OpenTelemetry and metrics endpoints."""
    return await anyio.to_thread.run_sync(lambda: _j(detect(project_dir)))


@mcp.tool()
async def plan_observability(project_dir: str = ".", service: str = "", mode: str = "compose", without: str = "") -> str:
    """The files attach_observability would write into <project>/.observability/, each with its purpose. Writes nothing.
    mode: compose (the stack in containers, default) or host (configs for binaries on this machine).
    without: backends to leave out, comma-separated (jaeger, prometheus, opensearch, grafana)."""
    return await anyio.to_thread.run_sync(lambda: _j(att.plan(project_dir, service or None, mode, _b(without))))


@mcp.tool()
async def attach_observability(project_dir: str = ".", service: str = "", mode: str = "compose", without: str = "",
                               force: bool = False) -> str:
    """Write the overlay into <project>/.observability/: Collector, Jaeger, Prometheus, OpenSearch and Grafana configs,
    a compose file, and per service an otel.env, a run-with-otel.sh wrapper and INSTRUMENT.md. Never edits source files.
    Refuses to overwrite existing files unless force is true."""
    return await anyio.to_thread.run_sync(lambda: _j(att.attach(project_dir, service or None, mode, _b(without), force)))


@mcp.tool()
async def verify_observability(project_dir: str = ".", service: str = "", without: str = "", wait_s: float = 45) -> str:
    """Send a test span, metric and log to the Collector on localhost:4318 and check that Jaeger, Prometheus, OpenSearch
    (or the logs file) and Grafana got them. With service, also list that service's span names, metric names and logs."""
    return await anyio.to_thread.run_sync(lambda: _j(verify(project_dir, service or None, "compose", wait_s, _b(without))))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
