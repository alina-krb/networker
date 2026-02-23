"""Helpers for selecting post links to scrape by mode."""

from __future__ import annotations

import csv
from pathlib import Path


def _read_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    return list(csv.DictReader(path.open("r", encoding="utf-8-sig", newline="")))


def _normalize_post_urn(post_link_or_urn: str) -> str:
    text = (post_link_or_urn or "").strip()
    if not text:
        return ""
    if "urn:li:" in text:
        idx = text.find("urn:li:")
        urn = text[idx:]
        return urn.split("/", 1)[0].split("?", 1)[0]
    return ""


def _read_links(path: Path) -> list[str]:
    if not path.exists():
        raise SystemExit(f"Post links file not found: {path}")
    if path.suffix.lower() == ".csv":
        rows = _read_rows(path)
        out: list[str] = []
        for row in rows:
            link = (row.get("PostLink") or row.get("post_link") or row.get("Link") or "").strip()
            if link:
                out.append(link)
        return out
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _processed_post_urns(metrics_path: Path) -> set[str]:
    urns: set[str] = set()
    for row in _read_rows(metrics_path):
        urn = (row.get("PostUrn") or "").strip()
        if not urn:
            urn = _normalize_post_urn(row.get("PostLink", ""))
        if urn:
            urns.add(urn)
    return urns


def select_post_links(
    post_scope: str,
    post_links_file: Path | None,
    metrics_csv: Path,
    max_posts: int,
    old_posts_count: int,
    temp_dir: Path,
) -> tuple[Path | None, bool]:
    """Return (input_post_links_file, resume_flag)."""
    if post_scope == "skip":
        return None, True
    if post_scope == "new":
        return None, True
    if post_scope == "all":
        if post_links_file is None:
            return None, False
        links = _read_links(post_links_file)
        processed = _processed_post_urns(metrics_csv)
        pending = [link for link in links if _normalize_post_urn(link) not in processed]
        if max_posts > 0:
            pending = pending[:max_posts]
        out = temp_dir / "post_links_all_pending.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(pending) + ("\n" if pending else ""), encoding="utf-8")
        return out, False

    if post_links_file is None:
        raise SystemExit("--post-links-file is required when --mode old")
    links = _read_links(post_links_file)
    processed = _processed_post_urns(metrics_csv)
    pending = [link for link in links if _normalize_post_urn(link) not in processed]
    take = old_posts_count if old_posts_count > 0 else max_posts
    if take > 0:
        pending = pending[-take:]
    out = temp_dir / "post_links_old_pending.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(pending) + ("\n" if pending else ""), encoding="utf-8")
    return out, False
