#!/usr/bin/env python3
"""Tribe analysis: deep dive on your most engaged people."""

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


def _build_person_posts(
    engagement_csv: Path,
    comments_csv: Path,
    tribe_keys: set[str],
    name_to_key: dict[str, str],
) -> dict[str, set[str]]:
    """For each tribe member, collect the set of PostUrns they engaged with."""
    person_posts: dict[str, set[str]] = defaultdict(set)

    for row in read_rows(engagement_csv) if engagement_csv.exists() else []:
        if (row.get("IsAggregateOnly") or "").strip() == "1":
            continue
        url = normalize_url(row.get("ReactorProfileUrl", ""))
        name = (row.get("ReactorName") or "").strip()
        key = url or f"name:{normalize_text(name)}"
        # Fall back to name-based lookup when URL key doesn't match
        # (handles ACoAAA URLs merged to slug URLs in crowd_profile).
        if key not in tribe_keys:
            nname = normalize_text(name)
            key = name_to_key.get(nname, key)
        if key not in tribe_keys:
            continue
        urn = (row.get("PostUrn") or "").strip()
        if urn:
            person_posts[key].add(urn)

    for row in read_rows(comments_csv) if comments_csv.exists() else []:
        url = normalize_url(row.get("CommenterProfileUrl", ""))
        name = (row.get("CommenterName") or "").strip()
        key = url or f"name:{normalize_text(name)}"
        if key not in tribe_keys:
            nname = normalize_text(name)
            key = name_to_key.get(nname, key)
        if key not in tribe_keys:
            continue
        urn = (row.get("PostUrn") or "").strip()
        if urn:
            person_posts[key].add(urn)

    return person_posts


def _load_post_topics(metrics_csv: Path) -> dict[str, list[str]]:
    """PostUrn -> list of topic labels."""
    topics: dict[str, list[str]] = {}
    for row in read_rows(metrics_csv) if metrics_csv.exists() else []:
        urn = (row.get("PostUrn") or "").strip()
        content = (row.get("PostContent") or "").strip()
        if urn:
            topics[urn] = classify_topics(content)
    return topics


def build_tribe(
    crowd_csv: Path,
    engagement_csv: Path,
    comments_csv: Path,
    metrics_csv: Path,
    out_csv: Path,
    out_md: Path,
) -> int:
    crowd = read_rows(crowd_csv)
    if not crowd:
        raise SystemExit(f"No crowd profile data in {crowd_csv}")

    # Filter to superfan + regular.
    tribe_rows = [r for r in crowd if r.get("tier") in ("superfan", "regular")]
    if not tribe_rows:
        raise SystemExit("No superfan or regular tier members found.")

    tribe_keys = set()
    name_to_key: dict[str, str] = {}
    for r in tribe_rows:
        key = r.get("person_key", "")
        if key:
            tribe_keys.add(key)
        nname = normalize_text(r.get("full_name", ""))
        if nname and key:
            name_to_key[nname] = key

    person_posts = _build_person_posts(engagement_csv, comments_csv, tribe_keys, name_to_key)
    post_topics = _load_post_topics(metrics_csv)

    # Build output rows with per-person topic affinity.
    out_rows: list[dict[str, str]] = []
    for r in tribe_rows:
        key = r.get("person_key", "")
        posts = person_posts.get(key, set())
        person_topics: Counter[str] = Counter()
        for urn in posts:
            for topic in post_topics.get(urn, []):
                person_topics[topic] += 1
        top_topics = ",".join(t for t, _ in person_topics.most_common(3)) or "unknown"

        out_rows.append({
            "person_key": key,
            "full_name": r.get("full_name", ""),
            "profile_url": r.get("profile_url", ""),
            "in_network": r.get("in_network", ""),
            "tier": r.get("tier", ""),
            "engagement_depth": r.get("engagement_depth", ""),
            "reaction_events": r.get("reaction_events", ""),
            "comment_events": r.get("comment_events", ""),
            "reacted_posts_count": r.get("reacted_posts_count", ""),
            "commented_posts_count": r.get("commented_posts_count", ""),
            "seniority": r.get("seniority", ""),
            "function": r.get("function", ""),
            "company": r.get("company", ""),
            "posts_engaged": str(len(posts)),
            "favorite_topics": top_topics,
        })

    out_rows.sort(key=lambda r: safe_int(r["engagement_depth"]), reverse=True)

    fieldnames = [
        "person_key", "full_name", "profile_url", "in_network",
        "tier", "engagement_depth",
        "reaction_events", "comment_events",
        "reacted_posts_count", "commented_posts_count",
        "seniority", "function", "company",
        "posts_engaged", "favorite_topics",
    ]
    write_rows(out_csv, out_rows, fieldnames)

    # --- Markdown report ---
    total = len(out_rows)
    superfans = [r for r in out_rows if r["tier"] == "superfan"]
    regulars = [r for r in out_rows if r["tier"] == "regular"]
    in_net = sum(1 for r in out_rows if r["in_network"] == "1")
    commenters = sum(1 for r in out_rows if safe_int(r["comment_events"]) > 0)
    reactors_only = total - commenters

    seniority_counter: Counter[str] = Counter(r["seniority"] for r in out_rows)
    function_counter: Counter[str] = Counter(r["function"] for r in out_rows)

    # Which posts does the tribe love most?
    post_tribe_count: Counter[str] = Counter()
    for key in tribe_keys:
        for urn in person_posts.get(key, set()):
            post_tribe_count[urn] += 1

    # Which topics does the tribe love?
    tribe_topic_count: Counter[str] = Counter()
    for key in tribe_keys:
        for urn in person_posts.get(key, set()):
            for topic in post_topics.get(urn, []):
                tribe_topic_count[topic] += 1

    lines = [
        "# Your Tribe",
        "",
        "## Overview",
        f"- Tribe size (superfan + regular): {total}",
        f"- Superfans: {len(superfans)}",
        f"- Regulars: {len(regulars)}",
        f"- In-network: {in_net} ({pct(in_net, total)})",
        f"- Outside-network: {total - in_net} ({pct(total - in_net, total)})",
        f"- Commenters (higher signal): {commenters} ({pct(commenters, total)})",
        f"- Reactor-only: {reactors_only} ({pct(reactors_only, total)})",
        "",
        "## Tribal Profile — Seniority",
    ]
    for label, count in seniority_counter.most_common(8):
        if label in ("unknown", "unknown_profile"):
            continue
        lines.append(f"- {label}: {count} ({pct(count, total)})")
    lines.append("")
    lines.append("## Tribal Profile — Function")
    for label, count in function_counter.most_common(8):
        if label in ("unknown", "unknown_profile"):
            continue
        lines.append(f"- {label}: {count} ({pct(count, total)})")
    lines.append("")

    lines.append("## Top Tribe Members")
    lines.append("")
    for i, r in enumerate(out_rows[:15], 1):
        mode = "commenter" if safe_int(r["comment_events"]) > 0 else "reactor"
        net = "in-net" if r["in_network"] == "1" else "outside"
        lines.append(
            f"{i}. **{r['full_name']}** — depth={r['engagement_depth']}, "
            f"{r['reaction_events']}r/{r['comment_events']}c on {r['posts_engaged']} posts, "
            f"{mode}, {net}, {r['seniority']}/{r['function']}"
        )
    lines.append("")

    lines.append("## What Your Tribe Loves (topics)")
    lines.append("")
    for topic, count in tribe_topic_count.most_common(8):
        tribe_who_engaged = sum(1 for k in tribe_keys if any(
            topic in post_topics.get(urn, []) for urn in person_posts.get(k, set())
        ))
        lines.append(f"- {topic}: {tribe_who_engaged} tribe members engaged ({pct(tribe_who_engaged, total)} of tribe)")
    lines.append("")

    lines.append("## Most Popular Posts with Tribe")
    lines.append("")
    for urn, count in post_tribe_count.most_common(5):
        topics_str = ",".join(post_topics.get(urn, ["unknown"]))
        lines.append(f"- {urn}: {count} tribe members engaged [{topics_str}]")
    lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description="Tribe analysis: deep dive on top engagers.")
    parser.add_argument("--crowd-csv", default="output/crowd_profile.csv")
    parser.add_argument("--engagement-csv", default="output/Post_Engagement.csv")
    parser.add_argument("--comments-csv", default="output/Post_Comments.csv")
    parser.add_argument("--metrics-csv", default="output/Post_Metrics.csv")
    parser.add_argument("--out-csv", default="output/tribe.csv")
    parser.add_argument("--out-md", default="output/tribe.md")
    args = parser.parse_args()

    total = build_tribe(
        crowd_csv=Path(args.crowd_csv).resolve(),
        engagement_csv=Path(args.engagement_csv).resolve(),
        comments_csv=Path(args.comments_csv).resolve(),
        metrics_csv=Path(args.metrics_csv).resolve(),
        out_csv=Path(args.out_csv).resolve(),
        out_md=Path(args.out_md).resolve(),
    )
    print(f"Wrote {Path(args.out_csv).resolve()}")
    print(f"Wrote {Path(args.out_md).resolve()}")
    print(f"Tribe size: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
