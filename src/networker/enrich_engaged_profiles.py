#!/usr/bin/env python3
"""Enrich engaged people profiles in a separate, controlled step."""

from __future__ import annotations

import argparse
from pathlib import Path

from networker import enrichment


def main() -> int:
    parser = argparse.ArgumentParser(description="Enrich engaged profiles from LinkedIn in a separate step.")
    parser.add_argument("--input", default="output/engaged_people.csv")
    parser.add_argument("--output", default="output/engaged_people.browser.csv")
    parser.add_argument("--storage-state", default=".secrets/linkedin_storage_state.json")
    parser.add_argument("--backend", choices=["playwright", "patchright"], default="playwright")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--max-profiles", type=int, default=100)
    parser.add_argument("--rescrape-incomplete", action="store_true")
    args = parser.parse_args()

    input_csv = Path(args.input).resolve()
    output_csv = Path(args.output).resolve()
    storage_state = Path(args.storage_state).resolve()

    if not input_csv.exists():
        raise SystemExit(f"Input CSV not found: {input_csv}")
    if input_csv == output_csv:
        raise SystemExit(
            "Output CSV must be different from input CSV. "
            "Use --output output/engaged_people.browser.csv"
        )
    if not storage_state.exists():
        raise SystemExit(f"Storage state not found: {storage_state}")

    enrichment.enrich(
        input_csv=input_csv,
        output_csv=output_csv,
        storage_state=storage_state,
        backend=args.backend,
        headless=args.headless,
        max_profiles=args.max_profiles,
        delay_ms_min=1400,
        delay_ms_max=2600,
        cooldown_every=0,
        cooldown_ms_min=30000,
        cooldown_ms_max=90000,
        rescrape_incomplete=args.rescrape_incomplete,
        checkpoint_every=20,
    )
    print(f"Wrote {output_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
