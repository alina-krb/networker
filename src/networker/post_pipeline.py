#!/usr/bin/env python3
"""Simplified pipeline for post scraping only."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import csv

from networker import scraping
from networker.dates import parse_date
from networker.post_selection import select_post_links


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    return list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))


def _dt(value: str) -> datetime | None:
    return parse_date((value or "").strip())


def _iso(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC") if dt else ""


def _post_scrape_status(
    metrics_csv: Path,
    engagement_csv: Path,
    comments_csv: Path,
) -> dict[str, object]:
    metrics = _read_rows(metrics_csv)
    engagements = _read_rows(engagement_csv)
    comments = _read_rows(comments_csv)
    if not metrics:
        return {
            "posts_scraped": 0,
            "last_scraped_at": "",
            "last_scraped_post_urn": "",
            "first_scraped_post_date": "",
            "oldest_scraped_post_urn": "",
            "reactions_rows": len(engagements),
            "comments_rows": len(comments),
        }

    by_scraped = sorted(
        metrics,
        key=lambda r: _dt(r.get("ScrapedAt", "")) or datetime.min,
    )
    latest_by_scraped = by_scraped[-1]

    def _post_date(row: dict[str, str]) -> datetime | None:
        return _dt(row.get("PostDateApprox", "")) or _dt(row.get("PostDate", "")) or _dt(row.get("ScrapedAt", ""))

    by_post_date = sorted(metrics, key=lambda r: _post_date(r) or datetime.min)
    oldest_by_post_date = by_post_date[0]

    return {
        "posts_scraped": len(metrics),
        "last_scraped_at": _iso(_dt(latest_by_scraped.get("ScrapedAt", ""))),
        "last_scraped_post_urn": (latest_by_scraped.get("PostUrn") or "").strip(),
        "first_scraped_post_date": _iso(_post_date(oldest_by_post_date)),
        "oldest_scraped_post_urn": (oldest_by_post_date.get("PostUrn") or "").strip(),
        "reactions_rows": len(engagements),
        "comments_rows": len(comments),
    }


def _print_status(path: Path) -> int:
    if not path.exists():
        print(f"No state file yet: {path}")
        return 0
    state = json.loads(path.read_text(encoding="utf-8"))
    print(f"State file: {path}")
    print(f"Generated at: {state.get('generated_at', '')}")
    scrape = state.get("scrape_status", {}) if isinstance(state, dict) else {}
    if scrape:
        print(f"Posts scraped: {scrape.get('posts_scraped', 0)}")
        print(f"Last scraped at: {scrape.get('last_scraped_at', '')}")
        print(f"Last scraped post: {scrape.get('last_scraped_post_urn', '')}")
        print(f"First scraped post date: {scrape.get('first_scraped_post_date', '')}")
        print(f"Oldest scraped post: {scrape.get('oldest_scraped_post_urn', '')}")
        print(f"Reaction rows: {scrape.get('reactions_rows', 0)}")
        print(f"Comment rows: {scrape.get('comments_rows', 0)}")
    counts = state.get("counts", {}) if isinstance(state, dict) else {}
    if counts:
        print(f"Posts scraped: {counts.get('posts_scraped', 0)}")
        print(f"Reaction rows: {counts.get('reactions_rows', 0)}")
        print(f"Comment rows: {counts.get('comments_rows', 0)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run post scraping pipeline.")
    parser.add_argument("--mode", choices=["new", "old", "all", "skip"], default="new")
    parser.add_argument("--max-posts", type=int, default=30)
    parser.add_argument("--post-links-file", default="")
    parser.add_argument(
        "--activity-url",
        default="",
        help="Your LinkedIn activity URL used to discover posts when links file is not provided.",
    )
    parser.add_argument("--old-posts-count", type=int, default=50)
    parser.add_argument("--backend", choices=["playwright", "patchright"], default="playwright")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--storage-state", default=".secrets/linkedin_storage_state.json")
    parser.add_argument("--output-dir", default="output")
    parser.add_argument("--status", action="store_true", help="Print current pipeline state and exit")
    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    storage_state = Path(args.storage_state).resolve()
    post_links_file = Path(args.post_links_file).resolve() if args.post_links_file else None
    state_file = output_dir / "state" / "post_pipeline_state.json"
    if args.status:
        return _print_status(state_file)

    if args.mode != "skip" and not storage_state.exists():
        raise SystemExit(f"Storage state not found: {storage_state}")
    if args.mode in {"new", "all"} and post_links_file is None and not args.activity_url.strip():
        raise SystemExit("--activity-url is required for --mode new/all when --post-links-file is not provided")

    output_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = output_dir / "state"

    post_engagement_csv = output_dir / "Post_Engagement.csv"
    post_comments_csv = output_dir / "Post_Comments.csv"
    post_metrics_csv = output_dir / "Post_Metrics.csv"
    if args.mode != "skip":
        input_links, resume = select_post_links(
            post_scope=args.mode,
            post_links_file=post_links_file,
            metrics_csv=post_metrics_csv,
            max_posts=args.max_posts,
            old_posts_count=args.old_posts_count,
            temp_dir=temp_dir,
        )
        scraping.scrape_post_engagement(
            output_csv=post_engagement_csv,
            comments_output_csv=post_comments_csv,
            metrics_output_csv=post_metrics_csv,
            storage_state=storage_state,
            backend=args.backend,
            headless=args.headless,
            activity_url=args.activity_url.strip() or "https://www.linkedin.com/me/recent-activity/all/",
            input_post_links=input_links,
            max_posts=args.max_posts,
            max_reactors_per_post=0,
            max_comments_per_post=0,
            delay_ms_min=4000,
            delay_ms_max=9000,
            append=True,
            resume=resume,
            include_reposts=False,
        )

    scrape_status = _post_scrape_status(
        metrics_csv=post_metrics_csv,
        engagement_csv=post_engagement_csv,
        comments_csv=post_comments_csv,
    )

    state = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "args": vars(args),
        "outputs": {
            "post_engagement_csv": str(post_engagement_csv),
            "post_comments_csv": str(post_comments_csv),
            "post_metrics_csv": str(post_metrics_csv),
        },
        "counts": {
            "posts_scraped": scrape_status.get("posts_scraped", 0),
            "reactions_rows": scrape_status.get("reactions_rows", 0),
            "comments_rows": scrape_status.get("comments_rows", 0),
        },
        "scrape_status": scrape_status,
    }
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")

    print(f"Wrote {post_engagement_csv}")
    print(f"Wrote {post_comments_csv}")
    print(f"Wrote {post_metrics_csv}")
    print(f"Wrote {state_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
