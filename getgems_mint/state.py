from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_state(path: str | Path, defaults: dict[str, Any]) -> dict[str, Any]:
    state_path = Path(path)
    if not state_path.exists():
        return {**defaults, "items": []}

    data = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("State file must contain a JSON object")
    data.setdefault("items", [])
    return data


def save_state(path: str | Path, state: dict[str, Any]) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(state, indent=2, ensure_ascii=True, sort_keys=True) + "\n",
        encoding="utf-8",
    )
