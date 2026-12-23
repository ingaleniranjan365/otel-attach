"""Read a project and work out what runs in it: languages, build tools, frameworks, entry points, ports, logging, and
any OpenTelemetry or metrics it already has. Files only: it never runs the project or reads the network."""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", "target", "build", "dist", ".gradle", ".idea",
        ".observability", "vendor", ".next", ".cache", "out", "bin", "obj"}

BUILD_FILES = {  # file name -> (language, build tool)
    "build.gradle": ("java", "gradle"), "build.gradle.kts": ("java", "gradle"), "pom.xml": ("java", "maven"),
    "build.sbt": ("scala", "sbt"), "pyproject.toml": ("python", "pip"), "requirements.txt": ("python", "pip"),
    "setup.py": ("python", "pip"), "Pipfile": ("python", "pipenv"), "package.json": ("node", "npm"),
    "go.mod": ("go", "go"), "Cargo.toml": ("rust", "cargo"), "Gemfile": ("ruby", "bundler"),
    "composer.json": ("php", "composer"),
}

FRAMEWORKS = {  # language -> [(framework, substrings that mark it in build files or imports)]
    "java": [("spring-boot", ("spring-boot",)), ("vertx", ("io.vertx",)), ("quarkus", ("io.quarkus",)),
             ("micronaut", ("io.micronaut",)), ("dropwizard", ("io.dropwizard",)), ("spark-java", ("com.sparkjava",)),
             ("ktor", ("io.ktor",)), ("grpc", ("io.grpc",)), ("kafka", ("org.apache.kafka",))],
    "python": [("fastapi", ("fastapi",)), ("flask", ("flask",)), ("django", ("django",)), ("starlette", ("starlette",)),
               ("aiohttp", ("aiohttp",)), ("grpc", ("grpcio",)), ("celery", ("celery",))],
    "node": [("express", ('"express"',)), ("fastify", ('"fastify"',)), ("koa", ('"koa"',)), ("nestjs", ('"@nestjs/core"',)),
             ("next", ('"next"',)), ("grpc", ('"@grpc/grpc-js"',))],
    "go": [("gin", ("gin-gonic/gin",)), ("echo", ("labstack/echo",)), ("fiber", ("gofiber/fiber",)), ("chi", ("go-chi/chi",)),
           ("grpc", ("google.golang.org/grpc",))],
}

OTEL_MARKERS = ("opentelemetry", "io.opentelemetry", "@opentelemetry", "go.opentelemetry.io")
METRICS_MARKERS = {"micrometer": "micrometer", "prometheus-client": "prometheus", "dropwizard-metrics": "io.dropwizard.metrics",
                   "statsd": "statsd"}
LOGGING = {"java": [("logback", ("logback",)), ("log4j2", ("log4j-core", "log4j2", "org.apache.logging.log4j")),
                    ("slf4j", ("slf4j",)), ("jul", ())],
           "python": [("logging", ()), ("structlog", ("structlog",)), ("loguru", ("loguru",))],
           "node": [("pino", ('"pino"',)), ("winston", ('"winston"',)), ("bunyan", ('"bunyan"',)), ("console", ())],
           "go": [("zap", ("go.uber.org/zap",)), ("zerolog", ("rs/zerolog",)), ("slog", ()), ("logrus", ("sirupsen/logrus",))]}

# "port": 8081 or port: 8081 in json/yaml config; server.port=8080 in Spring properties; .listen(8081) / port(8081) /
# :8080" or port=8000 in code; a ("host", 8000) bind address, as Python's http.server, socketserver and asyncio take;
# EXPOSE 8080 in Dockerfiles
PORT_CONFIG = re.compile(r'"?(?:port|http[_.]?port|server[_.]port)"?\s*[:=]\s*"?(\d{2,5})\b', re.I)
PORT_CODE = re.compile(r'(?:\.listen|\blisten|\bport)\s*\(\s*(\d{2,5})\b|"(?:0\.0\.0\.0|localhost)?:(\d{2,5})"|\bport\s*=\s*(\d{2,5})\b|\(\s*["\'](?:0\.0\.0\.0|127\.0\.0\.1|localhost|::|)["\']\s*,\s*(\d{2,5})\s*\)')
# a route that serves Prometheus metrics: .route("/metrics"), @GetMapping("/metrics"), app.get('/metrics'), "/actuator/prometheus"
METRICS_ROUTE = re.compile(r"""['"](/(?:[\w-]+/)*(?:metrics|prometheus))['"]""")
EXPOSE = re.compile(r"^\s*EXPOSE\s+(\d{2,5})", re.M)
JAVA_MAIN = re.compile(r"public\s+static\s+void\s+main\s*\(")
JAVA_PKG = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)
GRADLE_MAIN = re.compile(r"""mainClass(?:Name)?\s*(?:=|\.set\()?\s*['"]([\w.$]+)['"]""")
MAVEN_MAIN = re.compile(r"<mainClass>\s*([\w.$]+)\s*</mainClass>")


@dataclass
class Service:
    name: str
    path: str                      # relative to the project root ("." for the root)
    language: str
    build_tool: str
    frameworks: list[str] = field(default_factory=list)
    entry: str | None = None       # main class, script or module
    other_entries: list[str] = field(default_factory=list)
    run_hint: str | None = None    # how it is probably started
    ports: list[int] = field(default_factory=list)
    main_port: int | None = None   # the port the service most likely serves on: config first, then code, then EXPOSE
    logging: list[str] = field(default_factory=list)
    existing_otel: list[str] = field(default_factory=list)
    existing_metrics: list[str] = field(default_factory=list)
    metrics_endpoint: str | None = None   # a Prometheus scrape path the service already serves
    evidence: list[str] = field(default_factory=list)


def _walk(root: Path, max_files: int = 20000):
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP and not d.startswith("."))
        for f in sorted(filenames):
            n += 1
            if n > max_files:
                return
            yield Path(dirpath) / f


def _read(p: Path, limit: int = 400_000) -> str:
    try:
        return p.read_text(errors="ignore")[:limit]
    except OSError:
        return ""


def _source_files(svc_dir: Path, lang: str) -> list[Path]:
    ext = {"java": (".java", ".kt"), "scala": (".scala",), "python": (".py",), "node": (".js", ".ts", ".mjs", ".cjs"),
           "go": (".go",), "rust": (".rs",), "ruby": (".rb",), "php": (".php",)}.get(lang, ())
    return [p for p in _walk(svc_dir) if p.suffix in ext][:4000]


def _ports(svc_dir: Path, sources: list[Path]) -> tuple[list[int], list[str], int | None]:
    found: dict[int, str] = {}
    for p in _walk(svc_dir):
        rel = p.relative_to(svc_dir)
        if p.name.startswith("Dockerfile"):
            for m in EXPOSE.finditer(_read(p)):
                found.setdefault(int(m.group(1)), f"EXPOSE in {rel}")
        elif p.suffix in (".json", ".yaml", ".yml", ".properties", ".toml", ".conf") and p.stat().st_size < 200_000 \
                and p.name not in ("package.json", "package-lock.json", "tsconfig.json"):
            for m in PORT_CONFIG.finditer(_read(p)):
                found.setdefault(int(m.group(1)), f"config {rel}")
    for p in sources[:1500]:
        for m in PORT_CODE.finditer(_read(p, 100_000)):
            v = int(m.group(1) or m.group(2) or m.group(3) or m.group(4))
            found.setdefault(v, f"code {p.relative_to(svc_dir)}")
    ports = [p for p in found if 80 <= p <= 65535]
    rank = lambda p: (0 if found[p].startswith("config") else 1 if found[p].startswith("code") else 2, p)
    return sorted(ports), [f"port {p}: {found[p]}" for p in sorted(ports)], min(ports, key=rank) if ports else None


def _java(svc: Service, d: Path, build_text: str, sources: list[Path]) -> None:
    mains = []
    for p in sources:
        t = _read(p, 200_000)
        if JAVA_MAIN.search(t):
            pkg = JAVA_PKG.search(t)
            mains.append(f"{pkg.group(1) + '.' if pkg else ''}{p.stem}")
    m = GRADLE_MAIN.search(build_text) or MAVEN_MAIN.search(build_text)
    svc.entry = m.group(1) if m else (mains[0] if len(mains) == 1 else None)
    svc.other_entries = [x for x in mains if x != svc.entry]
    if m:
        svc.evidence.append(f"main class {svc.entry} from the build file")
    shadow = "shadow" in build_text or "maven-shade" in build_text or "spring-boot" in build_text
    if svc.build_tool == "gradle":
        jars = sorted((d / "build/libs").glob("*.jar")) if (d / "build/libs").exists() else []
        jar = str(jars[-1].relative_to(d)) if jars else "build/libs/<app>.jar"
        svc.run_hint = f"java -jar {jar}" if shadow else (f"./gradlew run" if "application" in build_text else f"java -cp ... {svc.entry}")
    else:
        svc.run_hint = "java -jar target/<app>.jar" if shadow else f"mvn exec:java -Dexec.mainClass={svc.entry}"
    res = d / "src/main/resources"
    for name, logger in (("logback.xml", "logback"), ("logback-spring.xml", "logback"), ("log4j2.xml", "log4j2")):
        if (res / name).exists() and logger not in svc.logging:
            svc.logging.insert(0, logger)
            svc.evidence.append(f"logging config src/main/resources/{name}")


def _python(svc: Service, d: Path, build_text: str, sources: list[Path]) -> None:
    n = re.search(r'^\[project\][^\[]*?^name\s*=\s*"([^"]+)"', build_text, re.M | re.S)
    if n:
        svc.name = n.group(1)
    m = re.search(r"\[project\.scripts\]\s*\n\s*([\w-]+)\s*=\s*\"([^\"]+)\"", build_text)
    if m:
        svc.entry, svc.run_hint = m.group(2), m.group(1)
        return
    for p in sources:
        t = _read(p, 100_000)
        if "uvicorn.run(" in t or "__main__" in t or "app.run(" in t:
            svc.entry = str(p.relative_to(d))
            svc.run_hint = f"python {svc.entry}"
            return
    if "fastapi" in svc.frameworks:
        svc.run_hint = "uvicorn <module>:app"


def _node(svc: Service, d: Path, build_text: str) -> None:
    try:
        pkg = json.loads(build_text)
    except json.JSONDecodeError:
        return
    svc.name = pkg.get("name") or svc.name
    svc.entry = pkg.get("main")
    start = (pkg.get("scripts") or {}).get("start")
    svc.run_hint = f"npm start  ({start})" if start else (f"node {svc.entry}" if svc.entry else None)


def _go(svc: Service, d: Path, build_text: str, sources: list[Path]) -> None:
    m = re.search(r"^module\s+(\S+)", build_text, re.M)
    if m:
        svc.name = m.group(1).rsplit("/", 1)[-1]
    mains = sorted({str(p.parent.relative_to(d)) for p in sources if re.search(r"^package main\b", _read(p, 20_000), re.M)})
    svc.entry = ("./" + mains[0]) if mains else None
    svc.other_entries = ["./" + x for x in mains[1:]]
    svc.run_hint = f"go run {svc.entry}" if svc.entry else "go run ."


def _settings_name(d: Path) -> str | None:
    for n in ("settings.gradle", "settings.gradle.kts"):
        m = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"]+)", _read(d / n))
        if m:
            return m.group(1)
    return None


def detect(root: str | Path) -> dict:
    root = Path(root).resolve()
    services: list[Service] = []
    seen_dirs: set[Path] = set()
    build_files = [p for p in _walk(root) if p.name in BUILD_FILES]
    for bf in sorted(build_files, key=lambda p: (len(p.parts), p.name != "build.gradle")):
        d = bf.parent
        if d in seen_dirs:
            continue
        lang, tool = BUILD_FILES[bf.name]
        if any(d != s and s in d.parents and lang in ("java", "scala") for s in seen_dirs):
            continue  # a Gradle or Maven submodule of a project already found
        seen_dirs.add(d)
        build_text = "\n".join(_read(d / n) for n in BUILD_FILES if (d / n).exists() and BUILD_FILES[n][0] == lang)
        if tool == "gradle" and "kotlin" in bf.name:
            lang = "java"
        if lang == "python" and (d / "uv.lock").exists():
            tool = "uv"
        if lang == "node":
            tool = "pnpm" if (d / "pnpm-lock.yaml").exists() else "yarn" if (d / "yarn.lock").exists() else "npm"
        name = _settings_name(d) or (d.name if d != root else root.name)
        svc = Service(name=name, path=str(d.relative_to(root)) or ".", language=lang, build_tool=tool,
                      evidence=[f"build file {bf.relative_to(root)}"])
        sources = _source_files(d, lang)
        imports = "\n".join(_read(p, 30_000) for p in sources[:300]) if lang in ("python", "go", "java", "node") else ""
        haystack = build_text + "\n" + imports
        svc.frameworks = [fw for fw, marks in FRAMEWORKS.get(lang, []) if any(m in haystack for m in marks)]
        svc.existing_otel = sorted({m for m in OTEL_MARKERS if m in haystack})
        svc.existing_metrics = [k for k, m in METRICS_MARKERS.items() if m in haystack]
        if svc.existing_metrics:
            for p in sources[:1500]:
                t = _read(p, 100_000)
                m = METRICS_ROUTE.search(t)
                if m and ("Prometheus" in t or "prometheus" in t or "metrics" in m.group(1)):
                    svc.metrics_endpoint = m.group(1)
                    svc.evidence.append(f"metrics endpoint {m.group(1)} in {p.relative_to(d)}")
                    break
            if not svc.metrics_endpoint and "spring-boot" in svc.frameworks and "micrometer-registry-prometheus" in build_text:
                svc.metrics_endpoint = "/actuator/prometheus"
        svc.logging = [lg for lg, marks in LOGGING.get(lang, []) if marks and any(m in haystack for m in marks)]
        if lang == "java":
            _java(svc, d, build_text, sources)
        elif lang == "python":
            _python(svc, d, build_text, sources)
        elif lang == "node":
            _node(svc, d, build_text)
        elif lang == "go":
            _go(svc, d, build_text, sources)
        if not svc.logging and LOGGING.get(lang):
            svc.logging = [next(lg for lg, marks in LOGGING[lang] if not marks)]
        svc.ports, port_evidence, svc.main_port = _ports(d, sources)
        svc.evidence += port_evidence
        services.append(svc)
    compose = [str(p.relative_to(root)) for p in _walk(root) if re.fullmatch(r"(docker-)?compose(\.[\w-]+)?\.ya?ml", p.name)]
    return {"project": str(root), "services": [asdict(s) for s in services], "compose_files": compose,
            "already_observable": any(s.existing_otel for s in services)}
