"""Общие пути и утилиты опытов."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SCHEMES_DIR = ROOT / "schemes"
REFERENCE = ROOT / "reference" / "expected.json"
RESULTS = ROOT / "results"
USER_LOGIC = ROOT / "experiments" / "user_logic"
RESULTS.mkdir(exist_ok=True)


def scheme_files() -> list[Path]:
    return sorted(SCHEMES_DIR.glob("*.json"))


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
