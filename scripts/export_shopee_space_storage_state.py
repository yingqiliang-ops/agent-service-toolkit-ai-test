#!/usr/bin/env python3
"""Export a Playwright storage_state file after a manual Shopee Space login."""

from __future__ import annotations

import argparse
from pathlib import Path


DEFAULT_SITE_URL = (
    "https://space.test.shopee.io/console/rdslivetest/livetest/"
    "database-details/5230937?current=1&pageSize=10&tab=logical&"
    "name=0724&env=live&activeTab=slow-query"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Open Shopee Space, wait for manual login, and save Playwright storage state."
    )
    parser.add_argument("--site-url", default=DEFAULT_SITE_URL)
    parser.add_argument(
        "--output",
        default=".secrets/shopee_space_storage_state.json",
        help="Where to save the authenticated Playwright storage_state JSON.",
    )
    parser.add_argument(
        "--browser",
        choices=["chromium", "firefox", "webkit"],
        default="chromium",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit(
            "Playwright is required. Install it with: "
            "python -m pip install playwright && python -m playwright install chromium"
        ) from exc

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser_type = getattr(playwright, args.browser)
        browser = browser_type.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(args.site_url, wait_until="domcontentloaded")
        print("Browser opened. Please complete Shopee login in the browser window.")
        print("After the target page is loaded, return here and press Enter.")
        input()
        context.storage_state(path=str(output_path))
        browser.close()

    print(f"Saved authenticated storage state to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

