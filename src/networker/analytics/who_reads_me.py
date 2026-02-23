#!/usr/bin/env python3
"""Audience profiler: who reads me."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from networker.analytics.common import (
    FUNCTION_RULES,
    SENIORITY_RULES,
    classify_by_keywords,
    company_cluster,
    follower_tier,
    identity_key,
    location_country,
    parse_followers_count,
    top_counter_lines,
)
from networker.io import load_rows, read_rows, write_rows


def _read_network_rows(path: Path) -> list[dict[str, str]]:
    rows = load_rows(path, required_columns=["First Name", "Last Name", "URL"])
    if rows:
        out: list[dict[str, str]] = []
        for row in rows:
            first = (row.get("First Name") or "").strip()
            last = (row.get("Last Name") or "").strip()
            out.append(
                {
                    "full_name": f"{first} {last}".strip(),
                    "profile_url": (row.get("URL") or "").strip(),
                    "company": (row.get("Company") or "").strip(),
                    "position": (row.get("Position") or "").strip(),
                    "external_headline": "",
                    "external_location": "",
                    "external_followers_count": "",
                    "in_network": "1",
                }
            )
        return out
    return read_rows(path)


def _canonical_rows(rows: list[dict[str, str]], population: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        full_name = (row.get("full_name") or "").strip()
        profile_url = (row.get("profile_url") or row.get("URL") or "").strip()
        key = identity_key(full_name, profile_url)
        if not key or key in seen:
            continue
        seen.add(key)

        position = (row.get("position") or row.get("Position") or "").strip()
        headline = (row.get("external_headline") or "").strip()
        company = (row.get("company") or row.get("Company") or "").strip()
        location = (row.get("external_location") or "").strip()
        followers_raw = (row.get("external_followers_count") or "").strip()
        title_text = " ".join(part for part in [position, headline] if part).strip()
        followers_num = parse_followers_count(followers_raw)
        if title_text:
            seniority = classify_by_keywords(title_text, SENIORITY_RULES, default="other")
            function = classify_by_keywords(title_text, FUNCTION_RULES, default="other")
        else:
            seniority = "unknown_profile"
            function = "unknown_profile"

        out.append(
            {
                "population": population,
                "full_name": full_name,
                "profile_url": profile_url,
                "in_network": (row.get("in_network") or "").strip(),
                "company": company,
                "position": position,
                "external_headline": headline,
                "external_location": location,
                "external_followers_count": followers_raw,
                "followers_count_num": str(followers_num),
                "seniority": seniority,
                "function": function,
                "country": location_country(location),
                "company_cluster": company_cluster(company, title_text),
                "follower_tier": follower_tier(followers_num),
                "engagement_events_total": (row.get("engagement_events_total") or "").strip(),
            }
        )
    return out


def build_who_reads_me(
    engaged_csv: Path,
    engaged_enriched_csv: Path,
    network_csv: Path,
    out_csv: Path,
    out_md: Path,
) -> tuple[int, int, int]:
    if not engaged_csv.exists():
        raise SystemExit(f"Missing engaged CSV: {engaged_csv}")

    engaged_rows = read_rows(engaged_enriched_csv) if engaged_enriched_csv.exists() else read_rows(engaged_csv)
    network_rows = _read_network_rows(network_csv) if network_csv.exists() else []

    engaged_all = _canonical_rows(engaged_rows, "engaged_all")
    engaged_outside = _canonical_rows(
        [r for r in engaged_rows if (r.get("in_network") or "").strip() != "1"],
        "engaged_outside",
    )
    full_network = _canonical_rows(network_rows, "full_network")

    all_rows = full_network + engaged_all + engaged_outside
    fieldnames = [
        "population",
        "full_name",
        "profile_url",
        "in_network",
        "company",
        "position",
        "external_headline",
        "external_location",
        "external_followers_count",
        "followers_count_num",
        "seniority",
        "function",
        "country",
        "company_cluster",
        "follower_tier",
        "engagement_events_total",
    ]
    write_rows(out_csv, all_rows, fieldnames)

    def _counter(pop: str, col: str) -> Counter[str]:
        return Counter((r.get(col) or "unknown") for r in all_rows if r.get("population") == pop)

    lines = [
        "# Audience Profiler (Who Reads Me)",
        "",
        "## Population Sizes",
        f"- full_network: {len(full_network)}",
        f"- engaged_all: {len(engaged_all)}",
        f"- engaged_outside: {len(engaged_outside)}",
        "",
    ]
    for pop in ("engaged_all", "engaged_outside", "full_network"):
        lines.append(f"## {pop} - Seniority")
        lines.extend(top_counter_lines(_counter(pop, "seniority"), top_n=8))
        lines.append("")
        lines.append(f"## {pop} - Function")
        lines.extend(top_counter_lines(_counter(pop, "function"), top_n=8))
        lines.append("")
        lines.append(f"## {pop} - Countries")
        lines.extend(top_counter_lines(_counter(pop, "country"), top_n=8))
        lines.append("")
        lines.append(f"## {pop} - Company Clusters")
        lines.extend(top_counter_lines(_counter(pop, "company_cluster"), top_n=8))
        lines.append("")
        lines.append(f"## {pop} - Follower Tiers")
        lines.extend(top_counter_lines(_counter(pop, "follower_tier"), top_n=8))
        lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return len(full_network), len(engaged_all), len(engaged_outside)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audience profiler module (who_reads_me).")
    parser.add_argument("--engaged-csv", default="output/engaged_people.csv")
    parser.add_argument("--engaged-enriched-csv", default="output/engaged_people.browser.csv")
    parser.add_argument("--network-csv", default="Data/Connections.csv")
    parser.add_argument("--out-csv", default="output/who_reads_me.csv")
    parser.add_argument("--out-md", default="output/who_reads_me.md")
    args = parser.parse_args()

    full_n, engaged_n, outside_n = build_who_reads_me(
        engaged_csv=Path(args.engaged_csv).resolve(),
        engaged_enriched_csv=Path(args.engaged_enriched_csv).resolve(),
        network_csv=Path(args.network_csv).resolve(),
        out_csv=Path(args.out_csv).resolve(),
        out_md=Path(args.out_md).resolve(),
    )
    print(f"Wrote {Path(args.out_csv).resolve()}")
    print(f"Wrote {Path(args.out_md).resolve()}")
    print(f"Population sizes -> full_network={full_n}, engaged_all={engaged_n}, engaged_outside={outside_n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
