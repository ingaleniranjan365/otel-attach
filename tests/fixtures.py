"""Small sample projects, written to a temp folder, one per supported language."""
from __future__ import annotations

import tempfile
from pathlib import Path

FILES = {
    "java-vertx": {
        "settings.gradle": "rootProject.name = 'kv-store'\n",
        "build.gradle": ("plugins { id 'java'; id 'application'; id 'com.gradleup.shadow' version '9.0.0' }\n"
                         "dependencies { implementation 'io.vertx:vertx-web:4.5.10'\n"
                         "  implementation 'io.vertx:vertx-micrometer-metrics:4.5.10' }\n"
                         "application { mainClass = 'com.example.Main' }\n"),
        "conf/config.json": '{"http": {"host": "0.0.0.0", "port": 8081}}\n',
        "src/main/java/com/example/Main.java": ("package com.example;\nimport org.slf4j.Logger;\n"
                                                "public class Main { public static void main(String[] a) {} }\n"),
        "src/main/java/com/example/Routes.java": ('package com.example;\nimport io.vertx.micrometer.PrometheusScrapingHandler;\n'
                                                  'class Routes { void r() { router.route("/metrics"); } }\n'),
        "src/main/java/com/example/Tool.java": "package com.example;\npublic class Tool { public static void main(String[] a) {} }\n",
    },
    "python-fastapi": {
        "pyproject.toml": '[project]\nname = "orders"\ndependencies = ["fastapi", "uvicorn"]\n',
        "app/main.py": 'from fastapi import FastAPI\nimport uvicorn\napp = FastAPI()\nif __name__ == "__main__":\n    uvicorn.run(app, port=8000)\n',
    },
    "node-express": {
        "package.json": '{"name": "web", "main": "index.js", "scripts": {"start": "node index.js"}, "dependencies": {"express": "^4", "pino": "^9"}}\n',
        "index.js": 'const app = require("express")();\napp.listen(3001);\n',
    },
    "go-gin": {
        "go.mod": "module github.com/example/catalog\n\nrequire github.com/gin-gonic/gin v1.10.0\n",
        "cmd/server/main.go": 'package main\nimport "github.com/gin-gonic/gin"\nfunc main() { r := gin.Default(); r.Run(":9000") }\n',
        "Dockerfile": "FROM golang\nEXPOSE 9000\n",
    },
    "already-otel": {
        "requirements.txt": "flask\nopentelemetry-distro\n",
        "app.py": "from flask import Flask\napp = Flask(__name__)\nif __name__ == '__main__':\n    app.run(port=5000)\n",
    },
}


def make(name: str) -> Path:
    root = Path(tempfile.mkdtemp(prefix=f"otel-attach-{name}-"))
    for rel, text in FILES[name].items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root
