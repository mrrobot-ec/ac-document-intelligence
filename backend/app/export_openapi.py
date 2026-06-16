"""Dump the FastAPI OpenAPI schema to ``backend/openapi.json`` for the frontend's typed client.

Offline + side-effect-free: importing ``app.api`` builds the app without DB I/O, and
``app.openapi()`` only introspects routes. Run via ``make openapi``; the committed file keeps
``openapi-typescript`` codegen deterministic.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.api import app


def main() -> None:
    out = Path(__file__).resolve().parents[1] / "openapi.json"
    out.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
