#!/usr/bin/env python3
"""Save authenticated Luma browser storage state for reuse in scrapers."""

from __future__ import annotations

from pathlib import Path


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise SystemExit("Playwright is required. Install with: python3 -m pip install playwright") from exc

    out = Path('.secrets/luma_storage_state.json').resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto('https://luma.com', wait_until='domcontentloaded', timeout=45000)
        print('Log into Luma in the opened browser, then press Enter here...')
        input()
        context.storage_state(path=str(out))
        context.close()
        browser.close()

    print(f'Saved storage state: {out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
