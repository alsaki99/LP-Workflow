#!/usr/bin/env python3
"""Walk the app the way an engineer and a manager do, in a real browser, and fail if a step is awkward.

Each journey is a short story with assertions about what the person sees. It needs the same setup as
scripts/ui_audit.py (Playwright, demo data, the app running):

    bash scripts/demo.sh
    CADENCE_DATABASE_URL=sqlite:///data/demo.db make run          # another terminal
    python3 scripts/user_journeys.py --base-url http://127.0.0.1:8000

Exit status is 1 if any step fails.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urljoin

ENGINEER = "engineer.two@example.com"
MANAGER = "manager.one@example.com"
RESULTS: list[tuple[str, bool, str]] = []
BROWSER = "chromium"  # set in main(); Firefox has no mobile emulation flag


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{'' if ok else '  -> ' + detail}")


async def sign_in(browser, base, uid, **ctx):
    context = await browser.new_context(accept_downloads=True, **ctx)
    page = await context.new_page()
    await page.goto(f"{base}/login")
    await page.click(f'button[value="{uid}"]')
    await page.wait_for_load_state("networkidle")
    return context, page


async def click_navigation(page, target) -> None:
    # WebKit can return from a click before the next document starts loading.
    async with page.expect_navigation(wait_until="domcontentloaded"):
        await target.click()


async def save_csv_response(page, path: Path) -> None:
    """Check the linked CSV response; browser download handling varies by engine."""
    options = page.locator("details.list-options")
    if await options.count() and await options.get_attribute("open") is None:
        await options.locator("summary").click()
    href = await page.get_by_role("link", name="Download Light Plan CSV", exact=True).get_attribute(
        "href"
    )
    if not href or not href.startswith("/export/queue.csv"):
        raise AssertionError(f"Unexpected CSV link: {href!r}")
    response = await page.request.get(urljoin(page.url, href))
    if not response.ok:
        raise AssertionError(f"CSV export returned HTTP {response.status}")
    disposition = response.headers.get("content-disposition", "").lower()
    if "attachment" not in disposition or not disposition.endswith('.csv"'):
        raise AssertionError(f"Unexpected CSV Content-Disposition: {disposition!r}")
    path.write_bytes(await response.body())


async def engineer_journeys(browser, base, out: Path):
    print("\nEngineer: working through the list")
    context, page = await sign_in(browser, base, ENGINEER, viewport={"width": 1280, "height": 900})

    # 1. narrow the list, open a job, step to the next one, come back to the same place
    await click_navigation(page, page.get_by_role("link", name="Waiting on others"))
    await page.locator("details.filter-fold > summary").click()
    await page.select_option("#f-stale", "only")
    await click_navigation(page, page.get_by_role("button", name="Apply filters"))
    list_url = page.url
    check(
        "filters live in the address bar",
        "tab=waiting" in list_url and "stale=only" in list_url,
        list_url,
    )
    rows = await page.locator("table.grid tbody tr").count()
    check("the filtered list has something to walk through", rows >= 2, f"{rows} rows")
    # On a wide screen a job opens in the review pane beside the list, and Previous and Next load in place.
    await page.locator("a.jid").first.click()
    pane = page.locator("#review-pane .pane-body")
    await pane.wait_for()
    check(
        "a job opens in the review pane beside the list",
        await page.locator("table.grid").is_visible()
        and f"Job 1 of {rows}" in await pane.inner_text(),
        page.url,
    )
    check(
        "the address bar names the job and keeps the list",
        "/items/" in page.url
        and "tab=waiting" in unquote(page.url)
        and "stale=only" in unquote(page.url),
        page.url,
    )
    await page.locator("#review-pane a[rel=next]").click()
    await pane.locator(".pager-info", has_text="Job 2 of").wait_for()
    check(
        "Next in the pane opens the second job in that list",
        f"Job 2 of {rows}" in await pane.inner_text(),
    )
    await page.locator("#review-pane a[rel=prev]").click()
    await pane.locator(".pager-info", has_text="Job 1 of").wait_for()
    check(
        "Previous in the pane goes back to the first", f"Job 1 of {rows}" in await pane.inner_text()
    )
    await page.keyboard.press("Escape")
    await page.locator("#review-pane").wait_for(state="hidden")
    check(
        "Escape closes the pane and keeps the filtered list",
        "stale=only" in unquote(page.url),
        page.url,
    )

    # The full job page is still there: Open full page, Back, Next, and k.
    await page.locator("a.jid").first.click()
    await pane.wait_for()
    await click_navigation(page, page.get_by_role("link", name="Open full page"))
    check(
        "the job page says where you are in the list",
        f"Job 1 of {rows}" in await page.inner_text("body"),
        page.url,
    )
    back = await page.get_attribute(".crumb a", "href")
    check(
        "Back points at the same tab and filters",
        "tab=waiting" in back and "stale=only" in back,
        back,
    )
    await click_navigation(page, page.locator("a[rel=next]"))
    check(
        "Next opens the second job in that list",
        f"Job 2 of {rows}" in await page.inner_text("body"),
    )
    previous = await page.get_attribute('a[rel="prev"]', "href")
    previous_url = f"{base.rstrip('/')}{previous}"
    await page.keyboard.press("k")
    await page.wait_for_url(previous_url)
    await page.wait_for_load_state("networkidle")
    job_body = await page.inner_text("body")
    check(
        "pressing k goes to the previous job",
        f"Job 1 of {rows}" in job_body and page.url == previous_url,
        f"url={page.url}; expected={previous_url}",
    )
    await click_navigation(page, page.locator(".crumb a"))
    check(
        "Back lands on the same filtered list",
        "stale=only" in page.url and "tab=waiting" in page.url,
        page.url,
    )

    # 2. keyboard on the list
    await page.goto(f"{base}/")
    await page.keyboard.press("j")
    await page.keyboard.press("j")
    await page.keyboard.press("k")
    focused = await page.locator("tr.is-focused").count()
    check("j and k move a visible highlight down the list", focused == 1)
    await page.keyboard.press("o")
    await page.wait_for_load_state("networkidle")
    check("o opens the highlighted job", "/items/" in page.url, page.url)

    # 3. find a job from an email: any case, dashes for dots
    await page.goto(f"{base}/")
    hrefs = await page.locator("a.jid").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    key = next(h for h in hrefs if "%23" not in h).split("/items/")[1].split("?")[0]
    await page.keyboard.press("/")
    focus_id = await page.evaluate("document.activeElement && document.activeElement.id")
    check("/ puts the cursor in the Find box", focus_id == "find-q", str(focus_id))
    await page.keyboard.type(key.lower().replace(".", "-"))
    await page.keyboard.press("Enter")
    await page.wait_for_load_state("networkidle")
    check(
        "a pasted ID (lower case, dashes) opens the job",
        "/items/" in page.url and key.split(".")[0] in page.url,
        page.url,
    )

    await page.goto(f"{base}/")
    await page.fill("#find-q", "Town")
    await page.keyboard.press("Enter")
    await page.wait_for_load_state("networkidle")
    n = await page.locator("a.jid").count()
    check("searching a town lists matching jobs", "/find" in page.url and n >= 2, f"{page.url} {n}")

    # 4. take the list into a spreadsheet
    await page.goto(f"{base}/?tab=actions")
    path = out / "journey-engineer.csv"
    listed = await page.locator("table.grid tbody tr").count()
    await save_csv_response(page, path)
    rows_csv = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    market_col = rows_csv[0].index("market")
    check(
        "the CSV has one row per job in the list",
        len(rows_csv) - 1 == listed,
        f"{len(rows_csv) - 1} vs {listed}",
    )
    osp_col = rows_csv[0].index("osp_engineer")
    mine = {r[market_col] for r in rows_csv[1:]}
    check(
        "the CSV holds this engineer's market, and other markets only where Light Plan names them",
        "MKTB1" in mine
        and all(r[market_col] == "MKTB1" or r[osp_col] == "Engineer Two" for r in rows_csv[1:]),
        str(mine),
    )
    await context.close()


async def manager_journeys(browser, base, out: Path):
    print("\nManager: finding where work is stuck")
    context, page = await sign_in(browser, base, MANAGER, viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/manager")

    # 1. a stop on the route opens exactly those jobs
    label = (await page.locator(".route .stop-name").nth(1).inner_text()).strip()
    count = (await page.locator(".route .stop-count").nth(1).inner_text()).strip()
    await page.locator(".route .stop-count").nth(1).click()
    await page.wait_for_load_state("networkidle")
    heading = (await page.inner_text("h1")).strip()
    total = re.search(r"(\d+) items?", await page.inner_text(".lead"))
    check(
        "a stop's count opens that stop's jobs",
        heading == label and total and total.group(1) == count,
        f"{heading!r} {count} {total and total.group(1)}",
    )

    # 2. one engineer's stale work, from the Team page
    await page.goto(f"{base}/manager")
    pill = page.locator("a.stale-pill").first
    if await pill.count():
        name = (await pill.locator("xpath=ancestor::tr//a[1]").first.inner_text()).strip()
        count = (await pill.inner_text()).strip()
        await pill.click()
        await page.wait_for_load_state("networkidle")
        # The jobs list is table[data-rows]; the workload table above it is not part of the count.
        stale_rows = await page.locator("table[data-rows] tbody tr.row-stale").count()
        all_rows = await page.locator("table[data-rows] tbody tr").count()
        caption = await page.locator("table[data-rows] caption").inner_text()
        total = re.search(r"(\d+) jobs", caption)
        check(
            "a stale count opens that engineer's stale jobs",
            stale_rows == all_rows > 0 and total and total.group(1) == count,
            f"{name!r} {stale_rows}/{all_rows} listed, {total and total.group(1)} total, count {count}",
        )
    else:
        check(
            "a stale count opens that engineer's stale jobs", True, "no stale work in the demo data"
        )

    # 3. a vendor's work
    await page.goto(f"{base}/manager")
    vlink = page.locator("section[aria-labelledby=vend-h] tbody tr td.num a").first
    vendor = (
        await page.locator("section[aria-labelledby=vend-h] tbody tr td").first.inner_text()
    ).strip()
    n = (await vlink.inner_text()).strip()
    await vlink.click()
    await page.wait_for_load_state("networkidle")
    rows = await page.locator("table.grid tbody tr").count()
    # The vendor is the first line under the project name.
    vend_cells = await page.locator(
        "table.grid tbody tr td.queue-job .sub.waiting-on:not(.pane-id)"
    ).evaluate_all("els => els.map(e => e.textContent)")
    check(
        "a vendor's count opens that vendor's jobs",
        rows == int(n) and set(v.strip() for v in vend_cells) == {vendor},
        f"{rows} vs {n}, {set(vend_cells)}",
    )

    # 4. export what is on screen
    path = out / "journey-manager.csv"
    await save_csv_response(page, path)
    rows_csv = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
    check(
        "the manager's CSV matches the vendor list",
        len(rows_csv) - 1 == rows,
        f"{len(rows_csv) - 1} vs {rows}",
    )

    # 3b. the workload board: lanes by engineer, each showing what they review now
    await page.goto(f"{base}/board")
    lanes = await page.locator(".board .lane").count()
    check(
        "the workload page opens on a board of engineer lanes",
        "Workload" in await page.inner_text("h1") and lanes >= 2,
        f"{lanes} lanes",
    )
    check(
        "each lane has a Reviewing now section",
        await page.get_by_role("heading", name="Reviewing now").count() == lanes,
    )

    # 3b2. a card transfers in one form and the board says what moved
    await page.goto(f"{base}/board")
    tcard = page.locator(".lane .board-card:has(form.transfer-form)").first
    if await tcard.count():
        await tcard.locator("details.card-more summary").click()
        await tcard.locator("select[name=person]").select_option(index=1)
        await tcard.locator("select[name=reason_code]").select_option(index=1)
        await tcard.locator("form.transfer-form button[type=submit]").click()
        await page.wait_for_load_state("networkidle")
        check(
            "a card transfer stays on the board with a confirmation",
            "/board" in page.url and "Moved " in await page.locator("#board-notice").inner_text(),
            page.url,
        )
    else:
        check("a card transfer stays on the board with a confirmation", False, "no card")

    # 3c. the comparison keeps the counts side by side; a count opens exactly those jobs
    await page.get_by_role("link", name="Table", exact=True).first.click()
    await page.wait_for_load_state("networkidle")
    check(
        "the comparison table is one click away",
        await page.locator("table.workload").count() == 1,
        page.url,
    )
    wl_link = page.locator("table.workload tbody td.num a").first
    if await wl_link.count():
        wl_n = (await wl_link.inner_text()).strip()
        await click_navigation(page, wl_link)
        wl_rows = await page.locator("#jobs table.grid tbody tr").count()
        wl_total = re.search(
            r"(\d+) jobs?\b", await page.locator("#jobs table.grid caption").inner_text()
        )
        check(
            "a workload count opens the matching jobs",
            wl_rows >= 1 and wl_total and wl_total.group(1) == wl_n and wl_rows <= int(wl_n),
            f"count {wl_n}, rows {wl_rows}, caption {wl_total and wl_total.group(1)}",
        )
    else:
        check("a workload count opens the matching jobs", False, "no counts in the comparison")

    # 3d. a card opens its job; the waiting section is folded
    await page.goto(f"{base}/board")
    check(
        "waiting on others starts folded",
        await page.locator("details.lane-waiting[open]").count() == 0
        and await page.locator("details.lane-waiting").count() >= 1,
    )
    card = page.locator(".lane .board-card a.jid").first
    if await card.count():
        await click_navigation(page, card)
        await page.wait_for_load_state("networkidle")
        check("a board card opens its job page", "/items/" in page.url, page.url)
    else:
        check("a board card opens its job page", False, "no cards on the board")

    # 3e. Priority One: set from a card's More menu and it comes first in its lane
    await page.goto(f"{base}/board")
    lane = page.locator(".lane:has(.lane-body > ul .board-card:nth-child(2))").first
    cards = lane.locator(".lane-body > ul:first-of-type > .board-card")
    target = cards.nth(1)
    target_key = (await target.locator("a.jid").first.get_attribute("href")).split("?")[0]
    await target.locator("details.card-more summary").click()
    await target.locator("input[name=reason]").fill("Journey check")
    await click_navigation(page, target.get_by_role("button", name="Set Priority One"))
    first_card = page.locator(
        f".lane:has(a.jid[href^='{target_key}']) .lane-body > ul:first-of-type > .board-card"
    ).first
    first_href = (await first_card.locator("a.jid").first.get_attribute("href")).split("?")[0]
    check(
        "a Priority One job is first in its lane and tagged",
        first_href == target_key and await first_card.locator(".priority-tag").count() >= 1,
        f"{first_href} vs {target_key}",
    )
    await first_card.locator("details.card-more summary").click()
    await click_navigation(page, first_card.get_by_role("button", name="Clear Priority One"))
    check(
        "Priority One can be cleared again",
        await page.locator(f".board-card:has(a.jid[href^='{target_key}']) .priority-tag").count()
        == 0,
    )

    # 5. an item from exceptions goes back to exceptions
    await page.goto(f"{base}/exceptions?code=DUPLICATE_ACTIVE_JOB_ID")
    link = page.locator("a.jid").first
    if await link.count():
        await link.click()
        await page.wait_for_load_state("networkidle")
        back = await page.get_attribute(".crumb a", "href")
        check(
            "from Exceptions, Back returns to the same exception filter",
            back and back.startswith("/exceptions?code=DUPLICATE_ACTIVE_JOB_ID"),
            str(back),
        )
    await context.close()


async def workflow_journeys(browser, base, out: Path):
    print("\nDeciding in LP Flow")
    context, page = await sign_in(browser, base, ENGINEER, viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/?action=Review+submission")
    before = await page.locator("table.grid tbody tr").count()
    if before == 0:
        check("there is a submission to review in the demo data", False, "none left")
        await context.close()
        return
    job = await page.locator("a.jid").first.get_attribute("href")
    await page.locator("a.jid").first.click()
    pane = page.locator("#review-pane .pane-body")
    await pane.wait_for()
    check(
        "the decision forms are in the pane beside the list",
        await pane.locator(".stage-actions").is_visible(),
    )
    approval = pane.locator('[data-stage-action="approve"] > summary')
    return_action = pane.locator('[data-stage-action="send_back"] > summary')
    check(
        "the pane offers Approve and Send back",
        await approval.is_visible() and await return_action.is_visible(),
    )
    await approval.press("Enter")
    check(
        "approval previews its next handoff",
        await page.get_by_role("button", name="Confirm approval").is_visible(),
    )
    await return_action.press("Enter")
    check(
        "choosing a redline closes the approval form",
        not await page.get_by_role("button", name="Confirm approval").is_visible(),
    )
    await page.select_option("#r-send_back", value="other")
    check(
        "a custom redline requires a note",
        await page.locator("#t-send_back").get_attribute("required") is not None,
    )
    await page.select_option("#r-send_back", index=1)
    await pane.locator("form.act-card:has(#r-send_back) button[type=submit]").click()
    await page.locator("[data-review-done]").wait_for()
    check(
        "saving shows who has the job now",
        "This job is now with" in await page.locator("[data-review-done]").inner_text(),
    )
    body = await page.locator("#review-pane").inner_text()
    check("a send-back shows as decided and waiting for Light Plan", "Sent back in LP Flow" in body)
    check("the redline due date is shown", "Redline due back" in body)
    if before >= 2:
        done_title = await page.locator("#pane-title").inner_text()
        await page.get_by_role("link", name="Review next").click()
        await page.locator("[data-review-done]").wait_for(state="detached")
        check(
            "Review next opens a different job in the pane",
            await page.locator("#review-pane .stage-actions").is_visible()
            and await page.locator("#pane-title").inner_text() != done_title,
        )
    await page.goto(f"{base}/?action=Review+submission")
    after = await page.locator("table.grid tbody tr").count()
    check("the job leaves the engineer's list at once", after == before - 1, f"{before} -> {after}")
    await page.goto(f"{base}{job}")
    check(
        "the decision is in the job's record",
        "Recorded in LP Flow" in await page.inner_text("body"),
    )
    await context.close()

    context, page = await sign_in(browser, base, MANAGER, viewport={"width": 1280, "height": 900})
    await page.goto(f"{base}/todo")
    rows = page.locator("#unassigned ~ div table tbody tr")
    before = await rows.count()
    check("the manager's to-do lists jobs nobody holds", before > 0, f"{before} rows")
    if before:
        await page.locator("form.assign-inline select").first.select_option(index=1)
        await click_navigation(page, page.locator("form.assign-inline button").first)
        after = await page.locator("#unassigned ~ div table tbody tr").count()
        check(
            "assigning from the to-do takes the job off it",
            after == before - 1,
            f"{before} -> {after}",
        )
    await page.goto(f"{base}/performance")
    body = await page.inner_text("body")
    check(
        "Team performance shows engineers, vendors and trends",
        all(t in body for t in ("Engineers", "Vendors", "Trends")),
    )
    await page.goto(f"{base}/?court=any")
    await page.locator("details.filter-fold > summary").click()
    await page.click("details.more-filters > summary")
    await page.select_option("#f-status", "Engineering Received")
    await click_navigation(page, page.get_by_role("button", name="Apply filters"))
    check("More filters narrow the list", "status=Engineering+Received" in page.url, page.url)
    await page.fill("#sv-name", "Submissions")
    await click_navigation(page, page.locator("form.save-view button"))
    check(
        "a saved view appears on the list",
        await page.locator(".saved-view a", has_text="Submissions").count() == 1,
    )
    await click_navigation(page, page.get_by_role("link", name="Remove filter Engineering status"))
    check(
        "removing one filter keeps the all-work scope",
        "court=any" in page.url and "status=" not in page.url,
        page.url,
    )
    await page.goto(f"{base}/markets")
    await page.select_option("#cv-market", "MKTA1")
    await page.select_option("#cv-engineer", ENGINEER)
    await click_navigation(page, page.get_by_role("button", name="Add cover"))
    end = page.locator("#m-MKTA1").get_by_role("link", name="Review end of cover")
    check("a manager adds cover to a market", await end.count() == 1)
    await click_navigation(page, end)
    check(
        "a manager can review the end of temporary cover",
        await page.get_by_role("heading", name="Review end of cover").is_visible(),
    )
    await click_navigation(page, page.get_by_role("button", name="Confirm end of cover"))
    check("and ends it again", await end.count() == 0)
    await context.close()


async def phone_journeys(browser, base, out: Path):
    mobile = BROWSER != "firefox"
    print("\nEngineer on a phone")
    context, page = await sign_in(
        browser,
        base,
        ENGINEER,
        viewport={"width": 390, "height": 800},
        **({"is_mobile": True, "has_touch": True} if mobile else {}),
    )
    await page.goto(f"{base}/")
    check("the Find box is on screen", await page.locator("#find-q").is_visible())
    check(
        "the active role is visible on a phone",
        await page.locator(".mobile-role", has_text="Engineer").is_visible(),
    )
    open_attr = await page.evaluate("document.querySelector('details.filter-fold').open")
    check("the filters start folded away", open_attr is False)
    await page.click("details.filter-fold > summary")
    check(
        "tapping Filters opens them",
        await page.evaluate("document.querySelector('details.filter-fold').open"),
    )
    await page.goto(f"{base}/")
    wide = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    check("no sideways scrolling", wide <= 0, f"{wide}px")
    first = await page.locator("a.jid").first.bounding_box()
    check("job links are big enough to tap", first and first["height"] >= 20, str(first))
    await page.fill("#find-q", "Town")
    await page.keyboard.press("Enter")
    await page.wait_for_load_state("networkidle")
    check("searching works on a phone", "/find" in page.url)
    await context.close()


async def main(args) -> int:
    from playwright.async_api import async_playwright

    global BROWSER
    BROWSER = args.browser
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await getattr(p, args.browser).launch()
        for journey in (engineer_journeys, manager_journeys, workflow_journeys, phone_journeys):
            try:
                await journey(browser, args.base_url.rstrip("/"), out)
            except Exception as e:  # a journey that cannot finish is itself a failure
                check(f"{journey.__name__} finished", False, f"{type(e).__name__}: {str(e)[:200]}")
        await browser.close()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} steps passed")
    return 1 if failed else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    ap.add_argument("--out", default="ui-report")
    sys.exit(asyncio.run(main(ap.parse_args())))
