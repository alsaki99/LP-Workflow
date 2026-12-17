#!/usr/bin/env python3
"""Look at the running app the way a person would, and check it the way a tool can.

For every page, role, colour scheme and width this takes a screenshot and runs the axe-core
accessibility engine. It also fails on horizontal scrolling, broken fonts, and any console error
(which is where a Content-Security-Policy violation shows up).

Setup (one time, development machines only; none of this ships with the app):
    pip install -r requirements-ui.txt && playwright install chromium
    node and npm on the PATH (to fetch axe-core), or pass --axe /path/to/axe.min.js

Use:
    bash scripts/demo.sh
    CADENCE_DATABASE_URL=sqlite:///data/demo.db make run        # in another terminal
    make ui-audit                                               # reports in ui-report/

Exit status is 1 if axe finds a serious or critical problem or any check above fails.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

AXE_VERSION = "4.14.0"  # at least two weeks old; pinned like every other dependency
ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".ui-cache"

# (role user id, [(name, path)]); the job page is found from the list.
PLAN = [
    (None, [("login", "/login")]),
    (
        "engineer.two@example.com",
        [
            ("list", "/"),
            ("waiting", "/?tab=waiting"),
            ("item", "ITEM"),
            ("find", "/find?q=A0"),
            ("reengineering", "/reengineering?show=all"),
        ],
    ),
    (
        "manager.one@example.com",
        [
            ("team", "/manager"),
            ("stage", "/?stage=review"),
            ("one-engineer", "/?engineer=engineer.two%40example.com"),
            ("exceptions", "/exceptions"),
            ("exceptions-filtered", "/exceptions?code=BAD_DATE"),
            ("lessons", "/lessons"),
            ("markets", "/markets"),
            ("todo", "/todo"),
            ("board", "/board"),
            ("board-late-vendor", "/board?court=vendor&late=1"),
            ("board-comparison", "/board?view=comparison"),
            ("board-one-lane", "/board?lane=engineer.two%40example.com"),
            ("performance", "/performance?days=365"),
            ("more-filters", "/?court=any&older=3&status=Engineering+Received"),
        ],
    ),
    ("admin.one@example.com", [("imports", "/admin/imports")]),
]
VIEWS = [  # (scheme, width, height)
    ("light", 1280, 900),
    ("dark", 1280, 900),
    ("light", 768, 1000),
    ("light", 390, 800),
]
WEBKIT_SCREENSHOT_CSP_WARNING = (
    "Refused to apply a stylesheet because its hash, its nonce, or 'unsafe-inline' "
    "does not appear in the style-src directive of the Content Security Policy."
)


def fetch_axe(explicit: str | None) -> str:
    if explicit:
        return Path(explicit).read_text(encoding="utf-8")
    target = CACHE / f"axe-core-{AXE_VERSION}" / "package" / "axe.min.js"
    if not target.exists():
        CACHE.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["npm", "pack", f"axe-core@{AXE_VERSION}", "--silent"],
                cwd=tmp,
                check=True,
                capture_output=True,
            )
            tgz = next(Path(tmp).glob("axe-core-*.tgz"))
            (CACHE / f"axe-core-{AXE_VERSION}").mkdir(exist_ok=True)
            with tarfile.open(tgz) as t:
                t.extractall(CACHE / f"axe-core-{AXE_VERSION}")  # noqa: S202 - our own pinned download
    return target.read_text(encoding="utf-8")


async def login(page, base: str, uid: str | None) -> None:
    if uid is None:
        return
    await page.goto(f"{base}/login")
    await page.click(f'button[value="{uid}"]')
    await page.wait_for_load_state("networkidle")


async def run(args) -> int:
    from playwright.async_api import async_playwright

    axe_src = fetch_axe(args.axe)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    axe_rows: list[dict] = []

    async with async_playwright() as p:
        browser = await getattr(p, args.browser).launch()
        for scheme, width, height in VIEWS:
            for uid, pages in PLAN:
                ctx = await browser.new_context(
                    viewport={"width": width, "height": height},
                    color_scheme=scheme,
                    reduced_motion="reduce",
                )
                page = await ctx.new_page()
                console: list[str] = []
                page.on(
                    "console", lambda m, c=console: c.append(m.text) if m.type == "error" else None
                )
                page.on("pageerror", lambda e, c=console: c.append(str(e)))
                await login(page, args.base_url, uid)
                for name, path in pages:
                    if path == "ITEM":
                        await page.goto(f"{args.base_url}/")
                        href = await page.get_attribute("a.jid", "href")
                        path = href or "/"
                    await page.goto(f"{args.base_url}{path}")
                    await page.wait_for_load_state("networkidle")
                    tag = f"{name}-{scheme}-{width}"
                    screenshot_console_start = len(console)
                    await page.screenshot(path=str(out / f"{tag}.png"), full_page=True)
                    if args.browser == "webkit":
                        # Playwright WebKit injects a stylesheet during screenshots; the app's
                        # strict CSP blocks it and logs this tool-generated error once per capture.
                        console[screenshot_console_start:] = [
                            message
                            for message in console[screenshot_console_start:]
                            if message != WEBKIT_SCREENSHOT_CSP_WARNING
                        ]

                    overflow = await page.evaluate(
                        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
                    )
                    if overflow > 0:
                        problems.append(f"{tag}: scrolls sideways by {overflow}px")
                    font_ok = await page.evaluate(
                        "document.fonts.ready.then(() => [...document.fonts].some(face => "
                        "face.family.includes('IBM Plex Sans') && face.status === 'loaded'))"
                    )
                    if not font_ok:
                        problems.append(f"{tag}: IBM Plex Sans did not load")

                    await page.evaluate(axe_src)
                    result = await page.evaluate(
                        "() => axe.run(document, {runOnly: {type: 'tag', values: "
                        "['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa','best-practice']}})"
                    )
                    for v in result["violations"]:
                        axe_rows.append(
                            {
                                "page": tag,
                                "id": v["id"],
                                "impact": v["impact"],
                                "help": v["help"],
                                "nodes": len(v["nodes"]),
                                "target": v["nodes"][0]["target"] if v["nodes"] else None,
                                "summary": (v["nodes"][0].get("failureSummary") or "")[:300],
                            }
                        )
                await ctx.close()
                for msg in console:
                    problems.append(
                        f"{uid or 'anonymous'} {scheme} {width}: console error: {msg[:160]}"
                    )
        await browser.close()

    (out / "axe.json").write_text(json.dumps(axe_rows, indent=1))
    serious = [r for r in axe_rows if r["impact"] in ("serious", "critical")]
    print(
        f"\n{len(axe_rows)} axe findings ({len(serious)} serious or critical); screenshots in {out}/"
    )
    seen = set()
    for r in sorted(
        axe_rows,
        key=lambda r: (
            {"critical": 0, "serious": 1, "moderate": 2, "minor": 3}[r["impact"]],
            r["id"],
        ),
    ):
        key = (r["id"], str(r["target"]))
        if key in seen:
            continue
        seen.add(key)
        print(
            f"  [{r['impact']}] {r['id']}: {r['help']} ({r['page']}, {r['nodes']} nodes) {r['target']}"
        )
    for msg in sorted(set(problems)):
        print(f"  [check] {msg}")
    return 1 if serious or problems else 0


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    ap.add_argument("--out", default=str(ROOT / "ui-report"))
    ap.add_argument("--axe", help="path to axe.min.js (otherwise fetched with npm)")
    sys.exit(asyncio.run(run(ap.parse_args())))


if __name__ == "__main__":
    main()
