#!/usr/bin/env python3
"""Crowd profiler: discover your ICP from engagement depth tiers."""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from networker.analytics.common import (
    FUNCTION_RULES,
    SENIORITY_RULES,
    assign_tier,
    classify_by_keywords,
    engagement_depth_score,
    pct,
    safe_int,
)
from networker.identity import (
    extract_linkedin_handle,
    looks_like_member_id_handle,
    normalize_text,
    normalize_url,
)
from networker.io import read_rows, write_rows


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


def _aggregate_engagement(
    engagement_csv: Path,
    comments_csv: Path,
    exclude_urls: set[str],
) -> dict[str, dict]:
    """Aggregate per-person engagement from raw reaction and comment rows."""
    engagement_rows = read_rows(engagement_csv) if engagement_csv.exists() else []
    comment_rows = read_rows(comments_csv) if comments_csv.exists() else []

    people: dict[str, dict] = {}

    for row in engagement_rows:
        if (row.get("IsAggregateOnly") or "").strip() == "1":
            continue
        profile_url = normalize_url(row.get("ReactorProfileUrl", ""))
        name = (row.get("ReactorName") or "").strip()
        key = profile_url or f"name:{normalize_text(name)}"
        if not key or profile_url in exclude_urls:
            continue
        p = people.setdefault(key, {
            "full_name": name,
            "profile_url": profile_url,
            "reaction_events": 0,
            "reacted_posts": set(),
            "comment_events": 0,
            "commented_posts": set(),
        })
        p["reaction_events"] += 1
        urn = (row.get("PostUrn") or "").strip()
        if urn:
            p["reacted_posts"].add(urn)

    for row in comment_rows:
        profile_url = normalize_url(row.get("CommenterProfileUrl", ""))
        name = (row.get("CommenterName") or "").strip()
        key = profile_url or f"name:{normalize_text(name)}"
        if not key or profile_url in exclude_urls:
            continue
        p = people.setdefault(key, {
            "full_name": name,
            "profile_url": profile_url,
            "reaction_events": 0,
            "reacted_posts": set(),
            "comment_events": 0,
            "commented_posts": set(),
        })
        p["comment_events"] += 1
        urn = (row.get("PostUrn") or "").strip()
        if urn:
            p["commented_posts"].add(urn)

    # Merge entries with different URLs but same normalized name.
    # Handles LinkedIn dual URL format (member-ID ACoAAA vs slug).
    name_groups: dict[str, list[str]] = defaultdict(list)
    for key, p in people.items():
        nname = normalize_text(p["full_name"])
        if nname:
            name_groups[nname].append(key)

    for nname, keys in name_groups.items():
        if len(keys) <= 1:
            continue
        # Prefer slug URL (non-ACoAAA) as canonical key.
        canonical = keys[0]
        for k in keys:
            handle = extract_linkedin_handle(people[k]["profile_url"])
            if handle and not looks_like_member_id_handle(handle):
                canonical = k
                break
        for k in keys:
            if k == canonical:
                continue
            src = people[k]
            dst = people[canonical]
            dst["reaction_events"] += src["reaction_events"]
            dst["reacted_posts"] |= src["reacted_posts"]
            dst["comment_events"] += src["comment_events"]
            dst["commented_posts"] |= src["commented_posts"]
            if looks_like_member_id_handle(
                extract_linkedin_handle(dst["profile_url"])
            ):
                slug_url = src["profile_url"]
                if slug_url and not looks_like_member_id_handle(
                    extract_linkedin_handle(slug_url)
                ):
                    dst["profile_url"] = slug_url
            del people[k]

    # Flatten sets to counts and compute depth.
    for p in people.values():
        p["reacted_posts_count"] = len(p.pop("reacted_posts"))
        p["commented_posts_count"] = len(p.pop("commented_posts"))
        p["engagement_depth"] = engagement_depth_score(
            p["comment_events"], p["reacted_posts_count"],
        )

    return people


def _load_profile_map(profiles_csv: Path) -> dict[str, dict[str, str]]:
    """Load enriched profiles keyed by normalized URL or name key."""
    if not profiles_csv.exists():
        return {}
    profiles: dict[str, dict[str, str]] = {}
    for row in read_rows(profiles_csv):
        url = normalize_url(row.get("profile_url", ""))
        name = (row.get("full_name") or "").strip()
        key = url or f"name:{normalize_text(name)}"
        if key:
            profiles[key] = row
    return profiles


def _load_network_urls(network_csv: Path) -> tuple[set[str], set[str]]:
    """Build sets of connection profile URLs and normalized names.

    Returns (url_set, name_set) for matching across LinkedIn URL formats.
    """
    if not network_csv.exists():
        return set(), set()
    urls: set[str] = set()
    names: set[str] = set()
    for row in read_rows(network_csv):
        url = normalize_url(row.get("profile_url") or row.get("URL") or "")
        if url:
            urls.add(url)
        name = normalize_text(
            (row.get("full_name") or "").strip()
            or f"{(row.get('first_name') or '').strip()} {(row.get('last_name') or '').strip()}".strip()
        )
        if name:
            names.add(name)
    return urls, names


def _tier_distribution(rows: list[dict[str, str]], dimension: str) -> dict[str, Counter[str]]:
    """Return {tier: Counter of dimension values}."""
    dist: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        tier = row.get("tier", "")
        value = row.get(dimension, "") or "unknown"
        dist[tier][value] += 1
    return dist


def _over_index_lines(rows: list[dict[str, str]], dimension: str) -> list[str]:
    """Compute over-index of superfan vs passerby for a dimension."""
    dist = _tier_distribution(rows, dimension)
    sf = dist.get("superfan", Counter())
    pb = dist.get("passerby", Counter())
    sf_total = sum(sf.values()) or 1
    pb_total = sum(pb.values()) or 1

    items: list[tuple[str, float, float, float]] = []
    all_labels = set(sf.keys()) | set(pb.keys())
    for label in all_labels:
        if label in ("unknown", "unknown_profile", "other"):
            continue
        sf_pct = sf[label] / sf_total
        pb_pct = pb[label] / pb_total
        ratio = sf_pct / pb_pct if pb_pct > 0 else (10.0 if sf_pct > 0 else 0.0)
        if ratio >= 1.3:
            items.append((label, ratio, sf_pct, pb_pct))

    items.sort(key=lambda x: x[1], reverse=True)
    lines: list[str] = []
    for label, ratio, sf_pct, pb_pct in items[:10]:
        lines.append(f"- {label}: {ratio:.1f}x ({round(sf_pct * 100)}% of superfans vs {round(pb_pct * 100)}% of passersby)")
    return lines


def _tier_table(rows: list[dict[str, str]], dimension: str, top_n: int = 8) -> list[str]:
    """Build a markdown table showing dimension distribution per tier."""
    tiers = ["superfan", "regular", "casual", "passerby"]
    dist = _tier_distribution(rows, dimension)
    tier_totals = {t: sum(dist.get(t, Counter()).values()) or 1 for t in tiers}

    all_labels: Counter[str] = Counter()
    for c in dist.values():
        all_labels.update(c)
    top_labels = [label for label, _ in all_labels.most_common(top_n)
                  if label not in ("unknown", "unknown_profile")]

    lines = [f"| | {' | '.join(tiers)} |", f"|---|{'---|' * len(tiers)}"]
    for label in top_labels:
        cells: list[str] = []
        for t in tiers:
            count = dist.get(t, Counter())[label]
            total = tier_totals[t]
            cells.append(f"{pct(count, total)} ({count})")
        lines.append(f"| {label} | {' | '.join(cells)} |")
    return lines


def build_crowd_profile(
    engagement_csv: Path,
    comments_csv: Path,
    profiles_csv: Path,
    network_csv: Path,
    out_csv: Path,
    out_md: Path,
    exclude_urls: set[str] | None = None,
) -> int:
    people = _aggregate_engagement(engagement_csv, comments_csv, exclude_urls or set())
    if not people:
        raise SystemExit("No engaged people found.")

    profiles = _load_profile_map(profiles_csv)
    network_urls, network_names = _load_network_urls(network_csv)

    # Sort by depth descending, assign tiers.
    sorted_keys = sorted(people.keys(), key=lambda k: people[k]["engagement_depth"], reverse=True)
    total = len(sorted_keys)

    out_rows: list[dict[str, str]] = []
    for rank, key in enumerate(sorted_keys):
        p = people[key]
        rank_pct = rank / total
        tier = assign_tier(rank_pct)

        profile = profiles.get(key, {})
        position = (profile.get("position") or "").strip()
        headline = (profile.get("external_headline") or "").strip()
        company = (profile.get("company") or "").strip()
        title_text = " ".join(part for part in [position, headline] if part)

        profile_url = p["profile_url"]
        person_name = normalize_text(p["full_name"])
        url_match = profile_url and profile_url in network_urls
        name_match = person_name and person_name in network_names
        in_network = "1" if url_match or name_match else (profile.get("in_network") or "0")

        if title_text:
            seniority = classify_by_keywords(title_text, SENIORITY_RULES, default="other")
            function = classify_by_keywords(title_text, FUNCTION_RULES, default="other")
        else:
            seniority = "unknown_profile"
            function = "unknown_profile"

        out_rows.append({
            "person_key": key,
            "full_name": p["full_name"] or profile.get("full_name", ""),
            "profile_url": profile_url,
            "in_network": in_network,
            "reaction_events": str(p["reaction_events"]),
            "reacted_posts_count": str(p["reacted_posts_count"]),
            "comment_events": str(p["comment_events"]),
            "commented_posts_count": str(p["commented_posts_count"]),
            "engagement_depth": str(p["engagement_depth"]),
            "tier": tier,
            "seniority": seniority,
            "function": function,
            "company": company,
            "position": position,
            "external_headline": headline,
        })

    fieldnames = [
        "person_key", "full_name", "profile_url", "in_network",
        "reaction_events", "reacted_posts_count",
        "comment_events", "commented_posts_count",
        "engagement_depth", "tier",
        "seniority", "function", "company", "position", "external_headline",
    ]
    write_rows(out_csv, out_rows, fieldnames)

    # --- Markdown report ---
    tier_counts = Counter(r["tier"] for r in out_rows)
    in_net = sum(1 for r in out_rows if r["in_network"] == "1")

    lines = [
        "# Crowd Profile",
        "",
        "## Overview",
        f"- Total engaged people: {total}",
        f"- In-network: {in_net} ({pct(in_net, total)})",
        f"- Outside-network: {total - in_net} ({pct(total - in_net, total)})",
        "",
        "## Tier Sizes",
    ]
    for t in ("superfan", "regular", "casual", "passerby"):
        lines.append(f"- {t}: {tier_counts.get(t, 0)}")
    lines.append("")

    # ICP signal.
    lines.append("## ICP Signal (Superfan vs Passerby over-index)")
    lines.append("")
    lines.append("### By Seniority")
    idx_lines = _over_index_lines(out_rows, "seniority")
    lines.extend(idx_lines or ["- Not enough data"])
    lines.append("")
    lines.append("### By Function")
    idx_lines = _over_index_lines(out_rows, "function")
    lines.extend(idx_lines or ["- Not enough data"])
    lines.append("")

    # In-network ratio by tier.
    lines.append("### In-network ratio by tier")
    for t in ("superfan", "regular", "casual", "passerby"):
        tier_rows = [r for r in out_rows if r["tier"] == t]
        tier_in = sum(1 for r in tier_rows if r["in_network"] == "1")
        lines.append(f"- {t}: {pct(tier_in, len(tier_rows))} in-network ({tier_in}/{len(tier_rows)})")
    lines.append("")

    # Detailed tables.
    lines.append("## Seniority by Tier")
    lines.append("")
    lines.extend(_tier_table(out_rows, "seniority"))
    lines.append("")
    lines.append("## Function by Tier")
    lines.append("")
    lines.extend(_tier_table(out_rows, "function"))
    lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description="Crowd profiler: discover ICP from engagement depth.")
    parser.add_argument("--engagement-csv", default="output/Post_Engagement.csv")
    parser.add_argument("--comments-csv", default="output/Post_Comments.csv")
    parser.add_argument("--profiles-csv", default="output/engaged_people.browser.csv")
    parser.add_argument("--network-csv", default="enriched_connections.browser.csv")
    parser.add_argument("--out-csv", default="output/crowd_profile.csv")
    parser.add_argument("--out-md", default="output/crowd_profile.md")
    parser.add_argument(
        "--exclude-profile-url",
        action="append",
        default=[],
        help="Profile URL to exclude from analysis (repeatable).",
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

    exclude = set()
    for u in args.exclude_profile_url or []:
        nu = normalize_url(u)
        if nu:
            exclude.add(nu)
    auto_owner_url = ""
    if not args.no_auto_exclude_owner:
        auto_owner_url = _auto_detect_owner_profile_url(Path(args.state_file).resolve())
        if auto_owner_url:
            exclude.add(auto_owner_url)

    total = build_crowd_profile(
        engagement_csv=Path(args.engagement_csv).resolve(),
        comments_csv=Path(args.comments_csv).resolve(),
        profiles_csv=Path(args.profiles_csv).resolve(),
        network_csv=Path(args.network_csv).resolve(),
        out_csv=Path(args.out_csv).resolve(),
        out_md=Path(args.out_md).resolve(),
        exclude_urls=exclude,
    )
    print(f"Wrote {Path(args.out_csv).resolve()}")
    print(f"Wrote {Path(args.out_md).resolve()}")
    if auto_owner_url:
        print(f"Auto-excluded owner profile: {auto_owner_url}")
    print(f"Total engaged people profiled: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
