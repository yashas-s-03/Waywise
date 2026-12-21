"""Export API OpenAPI and realtime JSON Schema contracts.

Run from ``apps/api``:
    .venv/bin/python -m scripts.export_contracts

Writes deterministic JSON into ``packages/contracts/schema/``. No database
connection is made; imports only build the FastAPI schema and Pydantic models.
"""

from __future__ import annotations

import json
import os
from functools import reduce
from operator import or_
from pathlib import Path
from typing import Any

# Importing the FastAPI app validates JWT_SECRET eagerly. Use a deterministic
# non-secret placeholder when not set in the caller's environment.
os.environ.setdefault(
    "JWT_SECRET", "contract-export-placeholder-secret-at-least-32-bytes"
)

from pydantic import TypeAdapter

from app.main import app
from app.realtime_schemas import ALL_REALTIME_MESSAGE_MODELS

SCHEMA_DIR = (
    Path(__file__).resolve().parents[3] / "packages" / "contracts" / "schema"
)


def _write_json(name: str, payload: dict[str, Any]) -> None:
    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    path = SCHEMA_DIR / name
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {path}")


def export_openapi() -> None:
    _write_json("openapi.json", app.openapi())


def export_realtime() -> None:
    union = reduce(or_, ALL_REALTIME_MESSAGE_MODELS)
    schema = TypeAdapter(union).json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "WaywiseRealtimeMessages"
    _write_json("realtime.json", schema)


def main() -> None:
    export_openapi()
    export_realtime()


if __name__ == "__main__":
    main()
