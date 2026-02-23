"""CSV IO utilities."""

from __future__ import annotations

import csv
from pathlib import Path


def load_rows(path: Path, required_columns: list[str] | None = None) -> list[dict[str, str]]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if not lines:
        return []

    start_idx = 0
    if required_columns:
        for idx, line in enumerate(lines):
            if all(col in line for col in required_columns):
                start_idx = idx
                break

    parsed = "\n".join(lines[start_idx:])
    reader = csv.DictReader(parsed.splitlines())
    if not reader.fieldnames:
        return []
    return [dict(row) for row in reader]


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    return list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))


def write_rows(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
