"""Detection on one sample project per language, and on LSM-DB when a clone is next to this repo."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fixtures import make  # noqa: E402
from otel_attach.detect import detect  # noqa: E402


def one(name):
    found = detect(make(name))
    assert len(found["services"]) == 1, found["services"]
    return found["services"][0]


def main() -> None:
    j = one("java-vertx")
    assert (j["name"], j["language"], j["build_tool"]) == ("kv-store", "java", "gradle"), j
    assert j["frameworks"] == ["vertx"] and j["entry"] == "com.example.Main", j
    assert j["other_entries"] == ["com.example.Tool"], j["other_entries"]
    assert j["main_port"] == 8081 and "slf4j" in j["logging"], j
    assert j["existing_metrics"] == ["micrometer"] and j["metrics_endpoint"] == "/metrics", j
    assert j["run_hint"].startswith("java -jar build/libs/"), j["run_hint"]

    p = one("python-fastapi")
    assert p["language"] == "python" and "fastapi" in p["frameworks"] and p["entry"] == "app/main.py", p
    assert p["main_port"] == 8000, p

    n = one("node-express")
    assert (n["name"], n["frameworks"], n["main_port"]) == ("web", ["express"], 3001), n
    assert n["logging"] == ["pino"] and n["run_hint"].startswith("npm start"), n

    g = one("go-gin")
    assert (g["name"], g["frameworks"], g["entry"], g["main_port"]) == ("catalog", ["gin"], "./cmd/server", 9000), g

    o = detect(make("already-otel"))
    assert o["already_observable"] and o["services"][0]["existing_otel"] == ["opentelemetry"], o

    lsmdb = Path(os.environ.get("LSMDB", Path(__file__).resolve().parents[2] / "lsmdb"))
    if (lsmdb / "build.gradle").exists():
        s = detect(lsmdb)["services"][0]
        assert s["language"] == "java" and "vertx" in s["frameworks"] and s["main_port"] == 8081, s
        assert s["metrics_endpoint"] == "/metrics", s
        print(f"  LSM-DB: entry {s['entry']}, port {s['main_port']}, frameworks {s['frameworks']}")
    print("ALL OK (detect)")


if __name__ == "__main__":
    main()
