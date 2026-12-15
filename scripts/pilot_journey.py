#!/usr/bin/env python3
"""Exercise the private synthetic initial-import pilot with independent browser sessions."""

from __future__ import annotations

import argparse
import asyncio

from playwright.async_api import async_playwright, expect
from user_journeys import click_navigation, sign_in

ENGINEER = "hugo.jessop@example.com"
MANAGER = "marta.lindqvist@example.com"
JOB = "MKPH1.A06.001.0001.A"


async def permit_step(page, action: str, reference: str):
    stage = page.locator(f'[data-stage-action="{action}"]')
    await stage.locator("summary").focus()
    await page.keyboard.press("Enter")
    await stage.locator('[name="reference"]').fill(reference)
    await click_navigation(page, stage.locator('button[type="submit"]'))


async def run(base, browser_name):
    async with async_playwright() as playwright:
        browser = await getattr(playwright, browser_name).launch()
        engineer, page = await sign_in(browser, base, ENGINEER, reduced_motion="reduce")
        manager, lead = await sign_in(browser, base, MANAGER)
        await page.goto(f"{base}/items/{JOB}")
        for action in ("submit_permit", "approve_permit", "issue_permit"):
            await permit_step(page, action, f"LP-PILOT-{action}")
        state = await engineer.request.get(f"{base}/api/items/{JOB}")
        assert (await state.json())["record"]["permit_status"] == "Permit Issued"
        assert (await engineer.request.get(f"{base}/performance/weekly")).status == 403

        await lead.goto(f"{base}/items/{JOB}")
        await expect(lead.get_by_role("heading", name="Changes", exact=True)).to_be_visible()
        changed = await manager.request.get(f"{base}/manager/changes?format=xlsx")
        assert changed.ok and (await changed.body()).startswith(b"PK")

        for width, color in ((1440, "light"), (1024, "dark"), (768, "light"), (390, "dark")):
            await lead.set_viewport_size({"width": width, "height": 900})
            await lead.emulate_media(color_scheme=color, reduced_motion="reduce")
            for path, title in (
                ("/intake/cases", "Intake cases"),
                ("/board/transfer", "Transfer jobs"),
                ("/follow-ups", "Follow-ups"),
                ("/reconciliation", "Light Plan verification"),
                ("/performance/weekly", "Weekly review"),
            ):
                response = await lead.goto(f"{base}{path}")
                assert response and response.ok, path
                await expect(lead.get_by_role("heading", name=title, exact=True)).to_be_visible()
                assert await lead.evaluate("document.documentElement.scrollWidth <= innerWidth"), (path, width)

        await manager.close()
        await engineer.close()
        await browser.close()
        print(f"{browser_name}: initial-import permit actions, shared state, exports and manager layouts passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    args = parser.parse_args()
    asyncio.run(run(args.base_url, args.browser))
