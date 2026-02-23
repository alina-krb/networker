#!/usr/bin/env python3
"""Build engaged-people database from post engagement + comments."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from networker.identity import normalize_text, normalize_url
from networker.io import load_rows


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    return list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))


def _write_rows(path: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _read_connection_rows(path: Path) -> list[dict[str, str]]:
    # LinkedIn archive Connections.csv includes note lines before header.
    rows = load_rows(path, required_columns=["First Name", "Last Name", "URL"])
    if not rows:
        rows = _read_rows(path)

    normalized: list[dict[str, str]] = []
    for row in rows:
        first = (row.get("First Name") or "").strip()
        last = (row.get("Last Name") or "").strip()
        full_name = (row.get("full_name") or f"{first} {last}".strip()).strip()
        profile_url = (row.get("profile_url") or row.get("URL") or "").strip()
        normalized.append(
            {
                "full_name": full_name,
                "profile_url": profile_url,
                "company": (row.get("company") or row.get("Company") or "").strip(),
                "position": (row.get("position") or row.get("Position") or "").strip(),
                "connected_on": (row.get("connected_on") or row.get("Connected On") or "").strip(),
            }
        )
    return normalized


def _build_connection_maps(
    enriched_connections_csv: Path,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]], dict[str, set[str]]]:
    rows = _read_connection_rows(enriched_connections_csv)
    by_url: dict[str, dict[str, str]] = {}
    by_key: dict[str, dict[str, str]] = {}
    by_name: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        profile_url = normalize_url(row.get("profile_url", ""))
        full_name = (row.get("full_name") or "").strip()
        key = normalize_text(full_name)
        if profile_url:
            by_url[profile_url] = row
        if key:
            by_name[key].add(profile_url or key)
        by_key[profile_url or key] = row
    return by_url, by_key, by_name


def _extract_owner_profile_from_activity_url(activity_url: str) -> str:
    text = (activity_url or "").strip()
    m = re.search(r"linkedin\.com/in/([^/?#]+)/", text, flags=re.IGNORECASE)
    if not m:
        return ""
    handle = m.group(1).strip()
    if not handle:
        return ""
    return normalize_url(f"https://www.linkedin.com/in/{handle}")


def _auto_detect_owner_profile_url(state_file: Path) -> str:
    if not state_file.exists():
        return ""
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return ""
    args = state.get("args", {}) if isinstance(state, dict) else {}
    if not isinstance(args, dict):
        return ""
    return _extract_owner_profile_from_activity_url(str(args.get("activity_url", "")))


def build_engaged_people_csv(
    engagement_csv: Path,
    comments_csv: Path,
    enriched_connections_csv: Path,
    out_csv: Path,
    exclude_profile_urls: set[str] | None = None,
    exclude_names: set[str] | None = None,
) -> tuple[int, int]:
    engagement_rows = _read_rows(engagement_csv)
    comment_rows = _read_rows(comments_csv)
    conn_by_url, conn_by_key, conn_by_name = _build_connection_maps(enriched_connections_csv)
    excluded_urls = {normalize_url(u) for u in (exclude_profile_urls or set()) if normalize_url(u)}
    excluded_names = {normalize_text(n) for n in (exclude_names or set()) if normalize_text(n)}

    people: dict[str, dict[str, str | int]] = {}

    for row in engagement_rows:
        if (row.get("IsAggregateOnly") or "").strip() == "1":
            continue
        name = (row.get("ReactorName") or "").strip()
        profile_url = normalize_url(row.get("ReactorProfileUrl", ""))
        if profile_url in excluded_urls or normalize_text(name) in excluded_names:
            continue
        key = profile_url or f"name:{normalize_text(name)}"
        if not key:
            continue
        p = people.setdefault(
            key,
            {
                "full_name": name,
                "profile_url": profile_url,
                "reaction_events": 0,
                "comment_events": 0,
                "engagement_events_total": 0,
            },
        )
        p["reaction_events"] = int(p["reaction_events"]) + 1
        p["engagement_events_total"] = int(p["engagement_events_total"]) + 1

    for row in comment_rows:
        name = (row.get("CommenterName") or "").strip()
        profile_url = normalize_url(row.get("CommenterProfileUrl", ""))
        if profile_url in excluded_urls or normalize_text(name) in excluded_names:
            continue
        key = profile_url or f"name:{normalize_text(name)}"
        if not key:
            continue
        p = people.setdefault(
            key,
            {
                "full_name": name,
                "profile_url": profile_url,
                "reaction_events": 0,
                "comment_events": 0,
                "engagement_events_total": 0,
            },
        )
        p["comment_events"] = int(p["comment_events"]) + 1
        p["engagement_events_total"] = int(p["engagement_events_total"]) + 1

    rows_out: list[dict[str, str]] = []
    for p in people.values():
        profile_url = normalize_url(str(p.get("profile_url", "")))
        full_name = (p.get("full_name") or "").strip()
        name_key = normalize_text(full_name)

        matched: dict[str, str] | None = None
        matched_by = ""
        if profile_url and profile_url in conn_by_url:
            matched = conn_by_url[profile_url]
            matched_by = "url"
        elif name_key and len(conn_by_name.get(name_key, set())) == 1:
            only_key = next(iter(conn_by_name[name_key]))
            matched = conn_by_key.get(only_key)
            matched_by = "name_unique"

        in_network = "1" if matched else "0"
        out = {
            "full_name": full_name or (matched.get("full_name", "") if matched else ""),
            "profile_url": profile_url or (normalize_url(matched.get("profile_url", "")) if matched else ""),
            "in_network": in_network,
            "matched_by": matched_by,
            "reaction_events": str(p.get("reaction_events", 0)),
            "comment_events": str(p.get("comment_events", 0)),
            "engagement_events_total": str(p.get("engagement_events_total", 0)),
            "company": (matched.get("company", "") if matched else ""),
            "position": (matched.get("position", "") if matched else ""),
            "connected_on": (matched.get("connected_on", "") if matched else ""),
            "external_location": (matched.get("external_location", "") if matched else ""),
            "external_followers_count": (matched.get("external_followers_count", "") if matched else ""),
            "external_headline": (matched.get("external_headline", "") if matched else ""),
            "external_about": (matched.get("external_about", "") if matched else ""),
            "external_profile_image_url": (matched.get("external_profile_image_url", "") if matched else ""),
            "external_websites": (matched.get("external_websites", "") if matched else ""),
            "external_current_role": (matched.get("external_current_role", "") if matched else ""),
            "external_current_company": (matched.get("external_current_company", "") if matched else ""),
            "external_recent_posts_visible_count": (matched.get("external_recent_posts_visible_count", "") if matched else ""),
            "external_last_profile_scraped_at": (matched.get("external_last_profile_scraped_at", "") if matched else ""),
        }
        rows_out.append(out)

    rows_out.sort(key=lambda r: int(r.get("engagement_events_total", "0")), reverse=True)
    fieldnames = [
        "full_name",
        "profile_url",
        "in_network",
        "matched_by",
        "reaction_events",
        "comment_events",
        "engagement_events_total",
        "company",
        "position",
        "connected_on",
        "external_location",
        "external_followers_count",
        "external_headline",
        "external_about",
        "external_profile_image_url",
        "external_websites",
        "external_current_role",
        "external_current_company",
        "external_recent_posts_visible_count",
        "external_last_profile_scraped_at",
    ]
    _write_rows(out_csv, rows_out, fieldnames)
    in_network_count = sum(1 for row in rows_out if row.get("in_network") == "1")
    return len(rows_out), in_network_count


def main() -> int:
    parser = argparse.ArgumentParser(description="Build engaged-people DB from post engagement and comments.")
    parser.add_argument("--engagement-csv", default="output/Post_Engagement.csv")
    parser.add_argument("--comments-csv", default="output/Post_Comments.csv")
    parser.add_argument("--connections-csv", default="Data/Connections.csv")
    parser.add_argument("--out", default="output/engaged_people.csv")
    parser.add_argument(
        "--exclude-profile-url",
        action="append",
        default=[],
        help="Profile URL to exclude from engaged people (repeatable).",
    )
    parser.add_argument(
        "--exclude-full-name",
        action="append",
        default=[],
        help="Full name to exclude from engaged people (repeatable).",
    )
    parser.add_argument(
        "--state-file",
        default="output/state/post_pipeline_state.json",
        help="Post pipeline state file used to auto-detect owner profile URL.",
    )
    parser.add_argument(
        "--no-auto-exclude-owner",
        action="store_true",
        help="Disable owner auto-exclusion based on post pipeline state.",
    )
    args = parser.parse_args()

    engagement_csv = Path(args.engagement_csv).resolve()
    comments_csv = Path(args.comments_csv).resolve()
    connections_csv = Path(args.connections_csv).resolve()
    out_csv = Path(args.out).resolve()
    state_file = Path(args.state_file).resolve()

    if not engagement_csv.exists():
        raise SystemExit(f"Missing engagement CSV: {engagement_csv}")
    if not comments_csv.exists():
        raise SystemExit(f"Missing comments CSV: {comments_csv}")

    if not connections_csv.exists():
        raise SystemExit(f"Missing connections CSV: {connections_csv}")

    exclude_urls = set(args.exclude_profile_url or [])
    exclude_names = set(args.exclude_full_name or [])
    auto_owner_url = ""
    if not args.no_auto_exclude_owner:
        auto_owner_url = _auto_detect_owner_profile_url(state_file)
        if auto_owner_url:
            exclude_urls.add(auto_owner_url)

    total, in_network = build_engaged_people_csv(
        engagement_csv=engagement_csv,
        comments_csv=comments_csv,
        enriched_connections_csv=connections_csv,
        out_csv=out_csv,
        exclude_profile_urls=exclude_urls,
        exclude_names=exclude_names,
    )
    print(f"Wrote {out_csv}")
    if auto_owner_url:
        print(f"Auto-excluded owner profile: {auto_owner_url}")
    print(f"Engaged people: {total}")
    print(f"In network: {in_network}")
    print(f"Outside network: {max(total - in_network, 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
