"""Remembers which jobs were already scored, so each job is scored (and paid for) once.
Stored in data/seen.json, which the GitHub Action commits back to the repo after each run."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "seen.json"
KEEP_DAYS = 60


class Seen:
    def __init__(self, path: Path = PATH):
        self.path = path
        self.data: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}

    def __contains__(self, key: str) -> bool:
        return key in self.data

    def add(self, *keys: str) -> None:
        today = date.today().isoformat()
        for k in keys:
            self.data[k] = today

    def save(self) -> None:
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        self.data = {k: v for k, v in self.data.items() if v >= cutoff}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=0, sort_keys=True))
