#!/usr/bin/env python3
"""Browser-based enrichment for LinkedIn profile rows.

Reads an input CSV (for example `enriched_connections.csv` or
`output/engaged_people.csv`) and fills:
- external_location
- external_followers_count
- external_headline
- external_about
- external_profile_image_url
- external_websites
- external_current_role
- external_current_company
- external_recent_posts_visible_count
- external_last_profile_scraped_at
"""

from __future__ import annotations

import argparse
import csv
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _clean(text: str | None) -> str:
    return " ".join((text or "").split()).strip()


def _followers_from_text(text: str) -> str:
    match = re.search(r"([\d,.]+\s*[KMB]?)\s+followers", text, flags=re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _headline_from_top_card_text(top_card_text: str, full_name: str) -> str:
    noise_words = (
        "contact info",
        "connection",
        "mutual",
        "message",
        "follow",
        "1st",
        "2nd",
        "3rd",
    )
    lines = [_clean(line) for line in top_card_text.splitlines() if _clean(line)]
    full_name_clean = _clean(full_name).lower()
    for line in lines:
        lowered = line.lower()
        if full_name_clean and full_name_clean in lowered:
            continue
        if any(word in lowered for word in noise_words):
            continue
        if len(line) < 12:
            continue
        # Keep professional-like headline lines.
        if "," in line or " at " in lowered or "|" in line or "/" in line:
            return line
    return ""


def _location_from_top_card_text(top_card_text: str) -> str:
    lines = [_clean(line) for line in top_card_text.splitlines() if _clean(line)]
    for line in lines:
        lowered = line.lower()
        if "contact info" in lowered or "connection" in lowered or "mutual" in lowered:
            continue
        # Typical LinkedIn location has comma-separated geo parts.
        if line.count(",") >= 1 and len(line) <= 120 and re.search(r"[A-Za-zÀ-ÿ]", line):
            if re.search(r"\b(france|united states|usa|uk|germany|canada|paris|london)\b", lowered) or line.count(",") >= 2:
                return line
    return ""


def _load_backend(backend: str):
    if backend == "patchright":
        try:
            from patchright.sync_api import sync_playwright  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise SystemExit(
                "Patchright backend selected but import failed. "
                "Install patchright first (see README)."
            ) from exc
        return sync_playwright

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "Playwright backend selected but import failed. "
            "Install playwright first (see README)."
        ) from exc
    return sync_playwright


def _extract_profile_fields(page: Any) -> dict[str, str]:
    page.wait_for_timeout(1500)

    headline = ""
    location = ""
    followers = ""
    about = ""
    profile_image_url = ""
    websites = ""
    current_role = ""
    current_company = ""
    recent_posts_visible_count = ""

    full_name = _clean(page.locator("h1").first.inner_text(timeout=2000)) if page.locator("h1").count() > 0 else ""

    # Headline: prefer top-card scoped candidates; page-level class can hit wrong nodes.
    headline_candidates = [
        "main section:first-of-type div.text-body-medium.break-words",
        "main section:first-of-type div.text-body-medium",
        "main section:first-of-type .pv-text-details__left-panel div.text-body-medium",
    ]
    for selector in headline_candidates:
        loc = page.locator(selector)
        if loc.count() > 0:
            for i in range(min(loc.count(), 4)):
                candidate = _clean(loc.nth(i).inner_text(timeout=2000))
                if len(candidate) >= 12:
                    headline = candidate
                    break
        if headline:
            break

    # Location: usually top card small text.
    location_loc = page.locator("span.text-body-small.inline.t-black--light.break-words")
    if location_loc.count() > 0:
        location = _clean(location_loc.first.inner_text(timeout=3000))

    # Fallback from top-card text when CSS selectors vary by locale/layout.
    top_card_text = ""
    top_card = page.locator("main section").first
    if top_card.count() > 0:
        # Keep line breaks for fallback parsing.
        top_card_text = top_card.inner_text(timeout=3000)
    if not headline and top_card_text:
        headline = _headline_from_top_card_text(top_card_text, full_name)
    if not location and top_card_text:
        location = _location_from_top_card_text(top_card_text)

    # Followers: from page text fallback.
    body_text = page.inner_text("body", timeout=5000)
    followers = _followers_from_text(body_text)

    # About section.
    about_section = page.locator("section:has(#about)")
    if about_section.count() == 0:
        about_section = page.locator("section:has-text('About')")
    if about_section.count() > 0:
        about = _clean(about_section.first.inner_text(timeout=3000))
        about = re.sub(r"^About\s*", "", about)

    # Profile photo (best effort).
    image_candidates = [
        "img.pv-top-card-profile-picture__image",
        "img.profile-photo-edit__preview",
        "img.evi-image.lazy-image",
        "main img",
    ]
    for selector in image_candidates:
        loc = page.locator(selector)
        if loc.count() > 0:
            src = (loc.first.get_attribute("src", timeout=2000) or "").strip()
            if src and "data:image" not in src:
                profile_image_url = src
                break

    # Current role/company (best effort from top card + experience first item).
    top_card_text = _clean(page.locator("main").first.inner_text(timeout=3000))
    role_match = re.search(
        r"(?:experience|expérience)\s+(.+?)\s+at\s+(.+?)(?:\s{2,}|education|formation|skills|compétences|$)",
        top_card_text,
        flags=re.IGNORECASE,
    )
    if role_match:
        current_role = _clean(role_match.group(1))
        current_company = _clean(role_match.group(2))

    if not current_role:
        exp_item = page.locator("section:has(#experience) li .display-flex.flex-wrap.align-items-center.full-height")
        if exp_item.count() > 0:
            blocks = exp_item.first.locator("span[aria-hidden='true']")
            if blocks.count() > 0:
                current_role = _clean(blocks.nth(0).inner_text(timeout=2000))
            if blocks.count() > 1:
                current_company = _clean(blocks.nth(1).inner_text(timeout=2000))

    # Personal websites: profile links that are not LinkedIn domains.
    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
    external_links: list[str] = []
    for href in hrefs or []:
        text = (href or "").strip()
        if not text:
            continue
        lowered = text.lower()
        if "linkedin.com" in lowered:
            continue
        if lowered.startswith("mailto:") or lowered.startswith("tel:"):
            continue
        if text not in external_links:
            external_links.append(text)
    websites = ",".join(external_links[:5])

    # Recent posts visible count (best effort on loaded DOM).
    recent_posts_visible_count = str(
        len(
            set(
                re.findall(
                    r"https://www\\.linkedin\\.com/feed/update/urn%3Ali%3A(?:activity|ugcPost)%3A\\d+",
                    body_text,
                    flags=re.IGNORECASE,
                )
            )
        )
    )

    return {
        "external_headline": headline,
        "external_location": location,
        "external_followers_count": followers,
        "external_about": about,
        "external_profile_image_url": profile_image_url,
        "external_websites": websites,
        "external_current_role": current_role,
        "external_current_company": current_company,
        "external_recent_posts_visible_count": recent_posts_visible_count,
        "external_last_profile_scraped_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }


def _ensure_columns(rows: list[dict[str, str]], columns: list[str]) -> list[str]:
    existing = list(rows[0].keys())
    for row in rows:
        for col in columns:
            row.setdefault(col, "")
    return existing + [col for col in columns if col not in existing]


def _sleep_ms(delay_ms_min: int, delay_ms_max: int) -> int:
    if delay_ms_max <= 0:
        return 0
    ms = random.randint(delay_ms_min, delay_ms_max)
    if ms > 0:
        time.sleep(ms / 1000)
    return ms


def _write_snapshot(output_csv: Path, rows: list[dict[str, str]], fieldnames: list[str]) -> None:
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def enrich(
    input_csv: Path,
    output_csv: Path,
    storage_state: Path,
    backend: str,
    headless: bool,
    max_profiles: int,
    delay_ms_min: int,
    delay_ms_max: int,
    cooldown_every: int,
    cooldown_ms_min: int,
    cooldown_ms_max: int,
    rescrape_incomplete: bool,
    checkpoint_every: int = 20,
) -> None:
    rows = list(csv.DictReader(input_csv.open("r", encoding="utf-8-sig", newline="")))
    if not rows:
        raise SystemExit(f"No rows found in {input_csv}")

    target_columns = [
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
    fieldnames = _ensure_columns(rows, target_columns)

    sync_playwright = _load_backend(backend)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(storage_state=str(storage_state))
        page = context.new_page()

        done = 0
        attempted = 0
        for row in rows:
            if max_profiles > 0 and done >= max_profiles:
                break

            profile_url = (row.get("profile_url") or "").strip()
            if not profile_url:
                continue

            already_scraped = bool((row.get("external_last_profile_scraped_at") or "").strip())
            if already_scraped and not rescrape_incomplete:
                continue

            missing_any = any(
                not (row.get(k) or "").strip()
                for k in [
                    "external_location",
                    "external_followers_count",
                    "external_headline",
                    "external_about",
                    "external_profile_image_url",
                    "external_websites",
                    "external_current_role",
                    "external_current_company",
                ]
            )
            if not missing_any and not rescrape_incomplete:
                continue

            if not profile_url.startswith("http"):
                profile_url = "https://" + profile_url.lstrip("/")

            try:
                page.goto(profile_url, wait_until="domcontentloaded", timeout=30000)
                if "login" in page.url.lower() or "checkpoint" in page.url.lower():
                    raise RuntimeError("Session not authenticated; redirected to login/checkpoint")

                fields = _extract_profile_fields(page)
                row.update({k: (v or row.get(k, "")) for k, v in fields.items()})
                done += 1
                print(
                    f"[{done}] {row.get('full_name','')} -> "
                    f"headline={'yes' if fields['external_headline'] else 'no'}, "
                    f"location={'yes' if fields['external_location'] else 'no'}, "
                    f"followers={'yes' if fields['external_followers_count'] else 'no'}, "
                    f"about={'yes' if fields['external_about'] else 'no'}, "
                    f"photo={'yes' if fields['external_profile_image_url'] else 'no'}, "
                    f"web={'yes' if fields['external_websites'] else 'no'}"
                )
            except Exception as exc:
                print(f"skip {row.get('full_name','')} ({profile_url}): {exc}")
            finally:
                attempted += 1

            delay_used = _sleep_ms(delay_ms_min, delay_ms_max)
            if delay_used > 0:
                print(f"  delay {delay_used}ms")

            if cooldown_every > 0 and done > 0 and done % cooldown_every == 0:
                cooldown_used = _sleep_ms(cooldown_ms_min, cooldown_ms_max)
                if cooldown_used > 0:
                    print(f"  cooldown after {done} profiles: {cooldown_used}ms")

            if checkpoint_every > 0 and attempted % checkpoint_every == 0:
                _write_snapshot(output_csv=output_csv, rows=rows, fieldnames=fieldnames)
                print(f"  checkpoint saved ({attempted} attempted profiles)")

        context.close()
        browser.close()

    _write_snapshot(output_csv=output_csv, rows=rows, fieldnames=fieldnames)


def init_login(storage_state: Path, backend: str) -> None:
    sync_playwright = _load_backend(backend)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")
        input("Log in to LinkedIn in the opened browser, then press Enter here to save session... ")
        storage_state.parent.mkdir(parents=True, exist_ok=True)
        context.storage_state(path=str(storage_state))
        print(f"Saved login state to {storage_state}")
        context.close()
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Enrich LinkedIn connections with browser scraping.")
    parser.add_argument("--input", default="enriched_connections.csv", help="Input CSV path")
    parser.add_argument("--output", default="enriched_connections.browser.csv", help="Output CSV path")
    parser.add_argument("--storage-state", default=".secrets/linkedin_storage_state.json", help="Playwright/Patchright storage state JSON")
    parser.add_argument("--backend", choices=["playwright", "patchright"], default="playwright")
    parser.add_argument("--headless", action="store_true", help="Run browser headless")
    parser.add_argument("--max-profiles", type=int, default=50, help="Limit number of profiles to process (0 = no limit)")
    parser.add_argument("--delay-ms", type=int, default=1500, help="Fixed delay between profiles in ms (legacy option)")
    parser.add_argument("--delay-ms-min", type=int, default=None, help="Minimum random delay between profiles in ms")
    parser.add_argument("--delay-ms-max", type=int, default=None, help="Maximum random delay between profiles in ms")
    parser.add_argument("--cooldown-every", type=int, default=0, help="Pause after every N processed profiles (0 disables)")
    parser.add_argument("--cooldown-ms-min", type=int, default=30000, help="Minimum cooldown pause in ms")
    parser.add_argument("--cooldown-ms-max", type=int, default=90000, help="Maximum cooldown pause in ms")
    parser.add_argument("--checkpoint-every", type=int, default=20, help="Save output every N attempted profiles (0 disables)")
    parser.add_argument("--init-login", action="store_true", help="Open browser for manual login and save session state")
    parser.add_argument(
        "--rescrape-incomplete",
        action="store_true",
        help="Revisit previously scraped rows if some external fields are still empty.",
    )
    args = parser.parse_args()

    input_csv = Path(args.input).resolve()
    output_csv = Path(args.output).resolve()
    storage_state = Path(args.storage_state).resolve()

    if args.init_login:
        init_login(storage_state, args.backend)
        return 0

    if not input_csv.exists():
        raise SystemExit(f"Input CSV not found: {input_csv}")
    if not storage_state.exists():
        raise SystemExit(
            f"Storage state not found: {storage_state}\n"
            "Run with --init-login first."
        )

    delay_ms_min = args.delay_ms if args.delay_ms_min is None else args.delay_ms_min
    delay_ms_max = args.delay_ms if args.delay_ms_max is None else args.delay_ms_max
    if delay_ms_min < 0 or delay_ms_max < 0:
        raise SystemExit("Delay values must be >= 0")
    if delay_ms_min > delay_ms_max:
        raise SystemExit("--delay-ms-min must be <= --delay-ms-max")
    if args.cooldown_every < 0:
        raise SystemExit("--cooldown-every must be >= 0")
    if args.cooldown_ms_min < 0 or args.cooldown_ms_max < 0:
        raise SystemExit("Cooldown values must be >= 0")
    if args.cooldown_ms_min > args.cooldown_ms_max:
        raise SystemExit("--cooldown-ms-min must be <= --cooldown-ms-max")
    if args.checkpoint_every < 0:
        raise SystemExit("--checkpoint-every must be >= 0")

    enrich(
        input_csv=input_csv,
        output_csv=output_csv,
        storage_state=storage_state,
        backend=args.backend,
        headless=args.headless,
        max_profiles=args.max_profiles,
        delay_ms_min=delay_ms_min,
        delay_ms_max=delay_ms_max,
        cooldown_every=args.cooldown_every,
        cooldown_ms_min=args.cooldown_ms_min,
        cooldown_ms_max=args.cooldown_ms_max,
        rescrape_incomplete=args.rescrape_incomplete,
        checkpoint_every=args.checkpoint_every,
    )
    print(f"Wrote enriched CSV to {output_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
