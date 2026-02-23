#!/usr/bin/env python3
"""Open Luma event page, let user open attendees popup, inject scraper JS, and save CSV download."""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> int:
    try:
        from playwright.sync_api import TimeoutError as PWTimeoutError
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "Playwright is required. Install with: python3 -m pip install playwright"
        ) from exc

    parser = argparse.ArgumentParser(description="Run browser-console style Luma attendee scraper JS")
    parser.add_argument("--event-url", required=True)
    parser.add_argument("--script", default="src/luma_attendee_scraper.js")
    parser.add_argument("--output", default="output/luma_attendees_with_socials.csv")
    parser.add_argument("--storage-state", default=".secrets/luma_storage_state.json")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--download-timeout-sec", type=int, default=1800)
    parser.add_argument("--keep-open", action="store_true")
    args = parser.parse_args()

    script_path = Path(args.script).resolve()
    if not script_path.exists():
        raise SystemExit(f"Scraper JS not found: {script_path}")

    out_path = Path(args.output).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    storage_state_path = Path(args.storage_state).resolve() if args.storage_state else None
    if storage_state_path and not storage_state_path.exists():
        storage_state_path = None

    script_text = script_path.read_text(encoding="utf-8")

    with sync_playwright() as p:
        launch_kwargs = {"headless": args.headless}
        browser = None

        # Try system Chrome first to match the requested manual-console flow.
        try:
            browser = p.chromium.launch(channel="chrome", **launch_kwargs)
            print("Opened system Chrome.")
        except Exception:
            browser = p.chromium.launch(**launch_kwargs)
            print("Opened Playwright Chromium (system Chrome unavailable).")

        context_kwargs = {"accept_downloads": True}
        if storage_state_path:
            context_kwargs["storage_state"] = str(storage_state_path)
            print(f"Using storage state: {storage_state_path}")
        else:
            print("No storage state provided/found. You may see only partial attendees.")

        context = browser.new_context(**context_kwargs)
        page = context.new_page()
        page.goto(args.event_url, wait_until="domcontentloaded", timeout=60000)
        print("Browser ready. Please click the attendees list popup in the opened page.")
        input("When attendees popup is open, press Enter to inject scraper JS...")

        try:
            with page.expect_download(timeout=max(args.download_timeout_sec, 1) * 1000) as dl_info:
                page.evaluate(script_text)
            download = dl_info.value
            download.save_as(str(out_path))
            print(f"Saved CSV to: {out_path}")
        except PWTimeoutError:
            print(
                "Timed out waiting for CSV download. Ensure attendees popup is open and rerun."
            )
            return 1
        finally:
            if args.keep_open:
                input("Press Enter to close browser...")

        context.close()
        browser.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
