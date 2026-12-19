"""otel-attach: attach standard OpenTelemetry observability to a project.

    otel-attach detect [path]                 what runs here: languages, frameworks, entry points, ports, logging
    otel-attach plan   [path] [--service S]   the files attach would write, and why (writes nothing)
    otel-attach attach [path] [--service S]   writes them into <path>/.observability/ (never touches your code)
    otel-attach verify [path] [--service S]   sends a test span, metric and log, checks every backend got it
"""
from __future__ import annotations

import argparse
import json
import sys

from . import attach as att
from . import stack
from .detect import detect
from .verify import verify


def _backends(without: str) -> tuple[str, ...]:
    drop = {b.strip() for b in without.split(",") if b.strip()}
    unknown = drop - set(stack.BACKENDS)
    if unknown:
        sys.exit(f"unknown backend(s): {', '.join(sorted(unknown))}; choose from {', '.join(stack.BACKENDS)}")
    return tuple(b for b in stack.BACKENDS if b not in drop)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="otel-attach", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("detect", "plan", "attach", "verify"):
        p = sub.add_parser(name)
        p.add_argument("path", nargs="?", default=".")
        if name != "detect":
            p.add_argument("--service", help="one service, by name or path (default: all found)")
            p.add_argument("--mode", choices=("compose", "host"), default="compose",
                           help="compose: the stack in containers (default); host: configs for binaries on this machine")
            p.add_argument("--without", default="", help="backends to leave out, e.g. opensearch,grafana")
        if name == "attach":
            p.add_argument("--force", action="store_true", help="overwrite files in .observability/")
        if name == "verify":
            p.add_argument("--wait", type=float, default=45, help="seconds to wait for each backend")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "detect":
            res = detect(a.path)
        elif a.cmd == "plan":
            res = att.plan(a.path, a.service, a.mode, _backends(a.without))
        elif a.cmd == "attach":
            res = att.attach(a.path, a.service, a.mode, _backends(a.without), a.force)
        else:
            res = verify(a.path, a.service, a.mode, a.wait, _backends(a.without))
    except (ValueError, FileExistsError) as e:
        sys.exit(f"otel-attach: {e}")
    print(json.dumps(res, indent=2))
    if a.cmd == "verify" and not res["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
