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
REVIEW_JOB = "MKPN1.A01.001.0002.A"
NEW_OWNER = "ben.castellano@example.com"


async def permit_step(page, action: str, reference: str):
    stage = page.locator(f'[data-stage-action="{action}"]')
    await stage.locator("summary").focus()
    await page.keyboard.press("Enter")
    await stage.locator('[name="reference"]').fill(reference)
    await click_navigation(page, stage.locator('button[type="submit"]'))


async def director_walkthrough(base, engineer, lead):
    await engineer.goto(f"{base}/intake")
    await engineer.get_by_role("searchbox", name="Job ID").fill("MKPN1.A01.001.0999.A")
    await click_navigation(engineer, engineer.get_by_role("button", name="Find job"))
    await engineer.get_by_label("Vendor", exact=True).fill("Pilot Vendor")
    await engineer.get_by_label("Revision or reference").fill("Director review Rev B")
    await click_navigation(engineer, engineer.get_by_role("button", name="Keep for a manager"))
    await expect(engineer.get_by_role("status").filter(has_text="Saved.")).to_be_visible()

    await lead.goto(f"{base}/manager")
    await click_navigation(lead, lead.get_by_role("link", name="Intake cases"))
    await click_navigation(lead, lead.get_by_role("link", name="Director review Rev B"))
    await click_navigation(lead, lead.get_by_role("button", name="Assign to me"))
    await lead.get_by_label("Search exact job ID or key").fill(REVIEW_JOB)
    await click_navigation(lead, lead.get_by_role("button", name="Search", exact=True))
    await lead.get_by_label("Job and object ID").select_option(REVIEW_JOB)
    await lead.get_by_label("Match reason").fill("Confirmed synthetic job key")
    await click_navigation(lead, lead.get_by_role("button", name="Apply original delivery"))
    await expect(lead.get_by_text("Reopen case", exact=True)).to_be_visible()

    await lead.goto(f"{base}/board/transfer?back=%2Fboard%3Fmarket%3DMKPN1")
    await lead.get_by_label("Additional job keys, one per line").fill(REVIEW_JOB)
    await lead.get_by_label("New engineer").select_option(NEW_OWNER)
    await click_navigation(lead, lead.get_by_role("button", name="Preview assignments"))
    await lead.get_by_label("Reason", exact=True).fill("Balance the synthetic review queue")
    await click_navigation(lead, lead.get_by_role("button", name="Confirm assignments"))
    await expect(lead.get_by_role("status").filter(has_text="1 assignment saved")).to_be_visible()
    job = await lead.request.get(f"{base}/api/items/{REVIEW_JOB}")
    assert (await job.json())["work_item"]["assignees"][0] == NEW_OWNER

    await lead.goto(f"{base}/markets")
    await click_navigation(
        lead,
        lead.get_by_role("link", name="Review removal of Ava Brightwell from MKPN1", exact=True),
    )
    await expect(lead.get_by_role("heading", name="Review roster removal")).to_be_visible()
    await expect(lead.get_by_role("button", name="Confirm removal")).to_be_visible()
    await click_navigation(lead, lead.get_by_role("link", name="Cancel", exact=True))
    await expect(
        lead.get_by_role("link", name="Review removal of Ava Brightwell from MKPN1", exact=True)
    ).to_be_visible()
    add_cover = lead.locator("#cover")
    await add_cover.get_by_label("Market", exact=True).select_option("MKPN1")
    await add_cover.get_by_label("Engineer", exact=True).select_option(NEW_OWNER)
    await click_navigation(lead, add_cover.get_by_role("button", name="Add cover"))
    await click_navigation(
        lead, lead.get_by_role("link", name="Review end of cover by Ben Castellano on MKPN1")
    )
    await expect(lead.get_by_role("heading", name="Review end of cover")).to_be_visible()
    await click_navigation(lead, lead.get_by_role("button", name="Confirm end of cover"))
    await expect(
        lead.get_by_role("link", name="Review end of cover by Ben Castellano on MKPN1")
    ).to_have_count(0)

    await lead.goto(f"{base}/follow-ups?job={REVIEW_JOB}")
    await lead.get_by_label("Internal owner").select_option(NEW_OWNER)
    await lead.get_by_label("Requested outcome").fill("Confirm the route drawing")
    next_check = lead.get_by_label("Next check", exact=True)
    await next_check.fill(await next_check.get_attribute("min"))
    await click_navigation(lead, lead.get_by_role("button", name="Record follow-up"))
    await expect(lead.get_by_text("Confirm the route drawing")).to_be_visible()

    await lead.goto(f"{base}/reconciliation?job={JOB}")
    await expect(lead.get_by_text("Awaiting manual entry", exact=True)).to_be_visible()
    await click_navigation(lead, lead.get_by_role("button", name="Record verification"))
    await expect(lead.get_by_text("Reported applied", exact=True)).to_be_visible()

    await lead.goto(f"{base}/performance/weekly")
    await click_navigation(lead, lead.get_by_role("link", name="Opening backlog"))
    await expect(lead.get_by_role("heading", name="Opening backlog", exact=True)).to_be_visible()
    await lead.get_by_label("Market", exact=True).select_option("MKPN1")
    await click_navigation(lead, lead.get_by_role("button", name="Apply filters"))
    assert "metric=opening" in lead.url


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
        await director_walkthrough(base, page, lead)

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
                assert await lead.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                    path,
                    width,
                )

        await manager.close()
        await engineer.close()
        await browser.close()
        print(
            f"{browser_name}: permit, intake, assignment, follow-up, verification and weekly review passed"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    args = parser.parse_args()
    asyncio.run(run(args.base_url, args.browser))
