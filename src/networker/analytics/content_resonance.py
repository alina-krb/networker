#!/usr/bin/env python3
"""Content resonance: which posts and topics perform best."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from networker.analytics.common import (
    classify_topics,
    pct,
    safe_int,
)
from networker.identity import normalize_text, normalize_url
from networker.io import read_rows, write_rows


def _load_network_urls(network_csv: Path) -> tuple[set[str], set[str]]:
    """Build sets of connection profile URLs and normalized names."""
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


def _compute_per_post_people(
    engagement_csv: Path,
    comments_csv: Path,
    network_urls: set[str],
    network_names: set[str],
    exclude_urls: set[str],
) -> dict[str, dict[str, int]]:
    """Per post URN: total_reactors, outside_reactors, total_commenters, outside_commenters."""
    stats: dict[str, dict[str, int]] = defaultdict(lambda: {
        "total_reactors": 0, "outside_reactors": 0,
        "total_commenters": 0, "outside_commenters": 0,
    })

    seen_reactions: set[tuple[str, str]] = set()
    for row in read_rows(engagement_csv) if engagement_csv.exists() else []:
        if (row.get("IsAggregateOnly") or "").strip() == "1":
            continue
        urn = (row.get("PostUrn") or "").strip()
        url = normalize_url(row.get("ReactorProfileUrl", ""))
        if not urn or url in exclude_urls:
            continue
        dedup = (urn, url or normalize_text(row.get("ReactorName", "")))
        if dedup in seen_reactions:
            continue
        seen_reactions.add(dedup)
        stats[urn]["total_reactors"] += 1
        name = normalize_text(row.get("ReactorName", ""))
        in_net = (url and url in network_urls) or (name and name in network_names)
        if not in_net:
            stats[urn]["outside_reactors"] += 1

    seen_comments: set[tuple[str, str]] = set()
    for row in read_rows(comments_csv) if comments_csv.exists() else []:
        urn = (row.get("PostUrn") or "").strip()
        url = normalize_url(row.get("CommenterProfileUrl", ""))
        if not urn or url in exclude_urls:
            continue
        dedup = (urn, url or normalize_text(row.get("CommenterName", "")))
        if dedup in seen_comments:
            continue
        seen_comments.add(dedup)
        stats[urn]["total_commenters"] += 1
        name = normalize_text(row.get("CommenterName", ""))
        in_net = (url and url in network_urls) or (name and name in network_names)
        if not in_net:
            stats[urn]["outside_commenters"] += 1

    return stats


def build_content_resonance(
    metrics_csv: Path,
    engagement_csv: Path,
    comments_csv: Path,
    network_csv: Path,
    out_csv: Path,
    out_md: Path,
    exclude_urls: set[str] | None = None,
) -> int:
    metrics = read_rows(metrics_csv)
    if not metrics:
        raise SystemExit(f"No post metrics found in {metrics_csv}")

    network_urls, network_names = _load_network_urls(network_csv)
    per_post = _compute_per_post_people(engagement_csv, comments_csv, network_urls, network_names, exclude_urls or set())

    out_rows: list[dict[str, str]] = []
    topic_agg: dict[str, list[dict[str, float]]] = defaultdict(list)

    for row in metrics:
        urn = (row.get("PostUrn") or "").strip()
        impressions = safe_int(row.get("PostImpressions", ""))
        reactions = safe_int(row.get("PostReactions", ""))
        comments = safe_int(row.get("PostComments", ""))
        content = (row.get("PostContent") or "").strip()
        content_preview = content[:120] + ("..." if len(content) > 120 else "")

        engagement_rate = round((reactions + comments) / impressions, 4) if impressions > 0 else 0.0
        depth_ratio = round(comments / reactions, 4) if reactions > 0 else 0.0

        pp = per_post.get(urn, {})
        total_reactors = pp.get("total_reactors", 0)
        outside_reactors = pp.get("outside_reactors", 0)
        outside_pull = round(outside_reactors / total_reactors, 4) if total_reactors > 0 else 0.0

        topics = classify_topics(content)
        topics_str = ",".join(topics)
        primary_topic = topics[0] if topics else "other"

        post_data = {
            "post_urn": urn,
            "post_link": (row.get("PostLink") or "").strip(),
            "post_date": (row.get("PostDateApprox") or row.get("PostDate") or "").strip(),
            "impressions": str(impressions),
            "reactions": str(reactions),
            "comments": str(comments),
            "engagement_rate": f"{engagement_rate:.4f}",
            "depth_ratio": f"{depth_ratio:.4f}",
            "outside_pull": f"{outside_pull:.4f}",
            "total_reactors": str(total_reactors),
            "outside_reactors": str(outside_reactors),
            "topics": topics_str,
            "primary_topic": primary_topic,
            "content_preview": content_preview,
        }
        out_rows.append(post_data)

        for topic in topics:
            topic_agg[topic].append({
                "engagement_rate": engagement_rate,
                "depth_ratio": depth_ratio,
                "outside_pull": outside_pull,
                "impressions": impressions,
            })

    out_rows.sort(key=lambda r: float(r["engagement_rate"]), reverse=True)

    fieldnames = [
        "post_urn", "post_link", "post_date",
        "impressions", "reactions", "comments",
        "engagement_rate", "depth_ratio", "outside_pull",
        "total_reactors", "outside_reactors",
        "topics", "primary_topic", "content_preview",
    ]
    write_rows(out_csv, out_rows, fieldnames)

    # --- Markdown report ---
    lines = [
        "# Content Resonance",
        "",
        f"Posts analyzed: {len(out_rows)}",
        "",
        "## Top Posts by Engagement Rate",
        "",
    ]
    for i, r in enumerate(out_rows[:10], 1):
        er = float(r["engagement_rate"]) * 100
        lines.append(
            f"{i}. [{r['primary_topic']}] {er:.1f}% — "
            f"{r['impressions']} imp, {r['reactions']} react, {r['comments']} comm — "
            f"\"{r['content_preview']}\""
        )
    lines.append("")

    # Top by depth (conversation starters).
    by_depth = sorted(out_rows, key=lambda r: float(r["depth_ratio"]), reverse=True)
    lines.append("## Top Posts by Depth Ratio (conversation starters)")
    lines.append("")
    for i, r in enumerate(by_depth[:5], 1):
        dr = float(r["depth_ratio"])
        lines.append(
            f"{i}. [{r['primary_topic']}] depth={dr:.2f} — "
            f"{r['comments']} comments / {r['reactions']} reactions — "
            f"\"{r['content_preview']}\""
        )
    lines.append("")

    # Top by outside pull (discovery).
    by_outside = sorted(out_rows, key=lambda r: float(r["outside_pull"]), reverse=True)
    lines.append("## Top Posts by Outside Pull (discovery)")
    lines.append("")
    for i, r in enumerate(by_outside[:5], 1):
        op = float(r["outside_pull"]) * 100
        lines.append(
            f"{i}. [{r['primary_topic']}] {op:.0f}% outside — "
            f"{r['outside_reactors']}/{r['total_reactors']} reactors from outside network — "
            f"\"{r['content_preview']}\""
        )
    lines.append("")

    # Topic summary table.
    lines.append("## Topic Performance")
    lines.append("")
    lines.append("| Topic | Posts | Avg EngRate | Avg Depth | Avg OutsidePull |")
    lines.append("|---|---|---|---|---|")
    topic_rows: list[tuple[str, int, float, float, float]] = []
    for topic, data in topic_agg.items():
        n = len(data)
        avg_er = sum(d["engagement_rate"] for d in data) / n * 100
        avg_depth = sum(d["depth_ratio"] for d in data) / n
        avg_outside = sum(d["outside_pull"] for d in data) / n * 100
        topic_rows.append((topic, n, avg_er, avg_depth, avg_outside))
    topic_rows.sort(key=lambda x: x[2], reverse=True)
    for topic, n, avg_er, avg_depth, avg_outside in topic_rows:
        lines.append(f"| {topic} | {n} | {avg_er:.1f}% | {avg_depth:.2f} | {avg_outside:.0f}% |")
    lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return len(out_rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Content resonance: score posts and topics.")
    parser.add_argument("--metrics-csv", default="output/Post_Metrics.csv")
    parser.add_argument("--engagement-csv", default="output/Post_Engagement.csv")
    parser.add_argument("--comments-csv", default="output/Post_Comments.csv")
    parser.add_argument("--network-csv", default="enriched_connections.browser.csv")
    parser.add_argument("--out-csv", default="output/content_resonance.csv")
    parser.add_argument("--out-md", default="output/content_resonance.md")
    parser.add_argument("--exclude-profile-url", default="", help="Your own profile URL to exclude")
    args = parser.parse_args()

    exclude = set()
    if args.exclude_profile_url:
        exclude.add(normalize_url(args.exclude_profile_url))

    count = build_content_resonance(
        metrics_csv=Path(args.metrics_csv).resolve(),
        engagement_csv=Path(args.engagement_csv).resolve(),
        comments_csv=Path(args.comments_csv).resolve(),
        network_csv=Path(args.network_csv).resolve(),
        out_csv=Path(args.out_csv).resolve(),
        out_md=Path(args.out_md).resolve(),
        exclude_urls=exclude,
    )
    print(f"Wrote {Path(args.out_csv).resolve()}")
    print(f"Wrote {Path(args.out_md).resolve()}")
    print(f"Posts analyzed: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
