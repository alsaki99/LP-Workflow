#!/usr/bin/env python3
"""Use the running app like a hostile, impatient user: sign in as every role, follow every link,
then hammer every page with odd query strings and every form with odd input.

It reports what a person would call a bug: server errors, broken links, raw JSON or stack traces
shown on a web page, pages with no heading, slow pages, and sign-in or role leaks.

    bash scripts/demo.sh
    CADENCE_DATABASE_URL=sqlite:///data/demo.db make run      # another terminal
    python3 scripts/brute_force.py --base-url http://127.0.0.1:8000

Exit status is 1 if anything is reported.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from collections import deque
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse

import httpx

USERS = {
    "engineer": "engineer.two@example.com",
    "engineer-1": "engineer.one@example.com",
    "permitting": "permit.one@example.com",
    "manager": "manager.one@example.com",
    "admin": "admin.one@example.com",
}
WEIRD = [
    "",
    " ",
    "   ",
    "-1",
    "0",
    "999999999999999999999",
    "abc",
    "1.5",
    "None",
    "null",
    "true",
    "%",
    "%%",
    "%00",
    "'",
    '"',
    "' OR 1=1 --",
    "\\",
    "<script>alert(1)</script>",
    "{{7*7}}",
    "${7}",
    "../../etc/passwd",
    "a" * 5000,
    "ü€😀",
    "\n",
    "\t",
    "&",
    "=",
    "?",
    "#",
    "MKTA1.A01",
    "mkta1",
    "[]",
    "{}",
    "A.B.C.D.E",
    "..",
    "*",
    "_",
]
PARAMS = [
    "tab",
    "market",
    "vendor",
    "action",
    "stale",
    "q",
    "court",
    "stage",
    "page",
    "code",
    "tag",
    "start",
    "end",
    "engineer",
    "sort",
]
PAGES = [
    "/",
    "/manager",
    "/exceptions",
    "/lessons",
    "/admin/imports",
    "/find",
    "/api/queue",
    "/api/exceptions",
    "/api/manager/summary",
]


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.h1, self.text_links = [], 0, []
        self._a = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "h1":
            self.h1 += 1
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
            self._a = [a["href"], ""]

    def handle_data(self, d):
        if self._a is not None:
            self._a[1] += d

    def handle_endtag(self, tag):
        if tag == "a" and self._a:
            self.text_links.append(tuple(self._a))
            self._a = None


def signin(base: str, uid: str) -> httpx.Client:
    c = httpx.Client(base_url=base, follow_redirects=False, timeout=30)
    html = c.get("/login").text
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    r = c.post("/login", data={"user_id": uid, "csrf": tok, "next": "/"})
    assert r.status_code == 303, f"sign in failed for {uid}: {r.status_code}"
    return c


def looks_broken(path: str, r: httpx.Response) -> list[str]:
    out = []
    ct = r.headers.get("content-type", "")
    body = r.text if ("text" in ct or "json" in ct) else ""
    if r.status_code >= 500:
        out.append(f"server error {r.status_code}")
    if "Traceback" in body or "jinja2." in body or "sqlalchemy." in body:
        out.append("stack trace or internals shown")
    disposition = r.headers.get("content-disposition", "").split(";", 1)[0].strip().lower()
    attachment = r.is_success and disposition == "attachment"
    if not path.startswith(("/api/", "/export", "/health")) and r.status_code < 500:
        if "json" in ct and r.status_code != 303 and not attachment:
            out.append(f"raw JSON ({r.status_code}) on a web page")
    return out


def run(base: str, max_pages: int, quick: bool = False) -> list[str]:
    groups: dict[str, list] = {}

    def report(msg: str):
        """Group repeats of one cause: same role, route, parameter and problem."""
        key = re.sub(r"=<.*?>:", "=<...>:", re.sub(r"<[^<>]*?>:", "<...>:", msg))
        key = (
            re.sub(r"\[(?:admin|manager|engineer|engineer-1|permitting|anonymous)\]", "[role]", key)
            if "link leads to" not in key
            else key
        )
        groups.setdefault(key, []).append(msg)

    # ---- 1. crawl as each role
    for role, uid in USERS.items():
        c = signin(base, uid)
        queue, seen = deque(["/"]), set()
        n = 0
        while queue and n < max_pages:
            path = queue.popleft()
            if (
                path in seen
                or path.startswith("/logout")
                or "/api/docs" in path
                or "/api/openapi" in path
            ):
                continue
            seen.add(path)
            t = time.perf_counter()
            r = c.get(path)
            dt = time.perf_counter() - t
            n += 1
            for p in looks_broken(path, r):
                report(f"[{role}] GET {path[:90]}: {p}")
            if dt > 1.5:
                report(f"[{role}] GET {path[:90]}: slow ({dt:.1f}s)")
            if r.status_code == 303:
                loc = r.headers.get("location", "")
                if loc.startswith("/") and loc not in seen:
                    queue.append(loc)
                continue
            if r.status_code in (403, 404) and path != "/":
                report(f"[{role}] link leads to {r.status_code}: {path[:90]}")
            ct = r.headers.get("content-type", "")
            if "html" in ct and r.status_code == 200:
                p = Links()
                p.feed(r.text)
                if p.h1 != 1:
                    report(f"[{role}] {path[:80]}: {p.h1} page headings")
                for href, text in p.text_links:
                    if not text.strip():
                        report(f"[{role}] {path[:60]}: link with no text -> {href[:60]}")
                for href in p.links:
                    u = urljoin(base + path, href)
                    pu = urlparse(u)
                    if pu.netloc == urlparse(base).netloc and not pu.path.startswith("/static"):
                        queue.append(pu.path + (f"?{pu.query}" if pu.query else ""))
        print(f"  crawled {n} pages as {role}", file=sys.stderr)

    # ---- 2. odd query strings on every page, every role
    for role, uid in [] if quick else USERS.items():
        c = signin(base, uid)
        for page in PAGES:
            for prm in PARAMS:
                for v in WEIRD:
                    path = f"{page}?{prm}={quote(v, safe='')}"
                    try:
                        r = c.get(path)
                    except httpx.HTTPError as e:
                        report(
                            f"[{role}] GET {page}?{prm}=<{v[:20]!r}>: connection problem {type(e).__name__}"
                        )
                        continue
                    for p in looks_broken(page, r):
                        report(f"[{role}] GET {page}?{prm}=<{v[:24]!r}>: {p}")
            # several odd params at once
            r = c.get(
                page + "?page=-5&tab=%00&stale=zz&q=" + quote("a" * 300) + "&court=nope&stage=nope"
            )
            for p in looks_broken(page, r):
                report(f"[{role}] GET {page} with many odd params: {p}")
        # odd item and engineer keys
        for key in [
            "NOPE",
            "A.B",
            "",
            "%00",
            "../x",
            "MKTA1.A01.001.0001.A#999999",
            "x" * 400,
            "MKTA1.A01.001.0001.A%23",
            "😀",
        ]:
            for pre in ("/items/", "/api/items/", "/manager/engineer/", "/api/manager/engineer/"):
                r = c.get(pre + quote(key, safe=""))
                for p in looks_broken(pre, r):
                    report(f"[{role}] GET {pre}<{key[:20]!r}>: {p}")

    # ---- 3. forms with odd input
    admin = signin(base, USERS["admin"])
    tok = re.search(r'name="csrf" value="([^"]+)"', admin.get("/admin/imports").text).group(1)
    for name, content in {
        "empty.json": b"",
        "empty-list.json": b"[]",
        "null.json": b"null",
        "bad.json": b"{oops",
        "binary.json": bytes(range(256)) * 50,
        "wrongtype.csv": b"a,b\n1,2\n",
        "bom.csv": b"\xef\xbb\xbfobjectid,permitname\n1,x\n",
        "rows-not-objects.json": b"[1,2,3]",
        "../../evil.json": b"[]",
        "x" * 300 + ".json": b"[]",
        "noext": b"[]",
        "x.exe": b"MZ",
    }.items():
        r = admin.post("/admin/imports", data={"csrf": tok}, files={"file": (name, content)})
        for p in looks_broken("/admin/imports", r):
            report(f"[admin] upload {name[:30]!r}: {p}")
        if r.status_code not in (200, 400, 413):
            report(f"[admin] upload {name[:30]!r}: unexpected status {r.status_code}")
    for bad in ["x", "<b>", "1' OR '1'='1", "a" * 3000, "", "../"]:
        r = admin.post("/login", data={"user_id": bad, "csrf": "nope"})
        for p in looks_broken("/login", r):
            report(f"[anonymous] POST /login {bad[:20]!r}: {p}")
        r = admin.post("/lessons/1/tag", data={"csrf": tok, "reason_tag": bad})
        for p in looks_broken("/lessons", r):
            report(f"[admin] tag {bad[:20]!r}: {p}")
    for lid in ["abc", "-1", "0", "99999999999"]:
        r = admin.post(f"/lessons/{lid}/tag", data={"csrf": tok, "reason_tag": ""})
        for p in looks_broken("/lessons", r):
            report(f"[admin] tag lesson {lid}: {p}")

    # ---- 3b. the workflow forms (decisions, forecasts, notes, coverage, re-engineering)
    mgr = signin(base, USERS["manager"])
    job = next(iter(mgr.get("/api/queue?court=any&limit=1").json()["items"]), None)
    if job:
        key = quote(job["job_key"], safe="")
        mtok = re.search(r'name="csrf" value="([^"]+)"', mgr.get(f"/items/{key}").text).group(1)
        odd = ["", "x", "<b>", "1' OR '1'='1", "a" * 3000, "../", "\x00", "2026-02-30", "-1", "😀"]
        for bad in odd:
            for path, data in (
                (f"/items/{key}/decide", {"action": bad}),
                (f"/items/{key}/decide", {"action": "approve", "reason_code": bad, "seen_decision": "x"}),
                (f"/items/{key}/forecast", {"forecast_on": bad}),
                (f"/items/{key}/note", {"reason_code": bad}),
                (f"/items/{key}/delivery", {"action": bad, "reference": bad, "received_at": bad, "vendor": bad}),
                (f"/items/{key}/delivery", {"action": "submit_drawings", "reference": bad, "received_at": bad}),
                (f"/items/{key}/outside", {"action": bad, "reference": bad, "effective_on": bad, "reason_code": bad}),
                ("/intake/unmatched", {"job_id": bad, "reference": bad, "received_at": bad, "vendor": bad, "note": bad}),
                ("/coverage/add", {"market": bad, "engineer": bad, "starts_on": bad}),
                (f"/coverage/{quote(bad, safe='') or '0'}/end", {}),
                (f"/reengineering/{quote(bad, safe='') or '0'}/triage", {"owner": bad}),
                (f"/reengineering/{quote(bad, safe='') or '0'}/close", {"note_text": bad}),
            ):
                r = mgr.post(path, data={"csrf": mtok, **data})
                for p in looks_broken(path, r):
                    report(f"[manager] POST {path[:40]} {bad[:12]!r}: {p}")
                if r.status_code >= 500:
                    report(f"[manager] POST {path[:40]} {bad[:12]!r}: server error {r.status_code}")
        r = mgr.post(f"/items/{key}/note", data={"csrf": mtok, "reason_code": "other",
                                                  "reason_text": "<script>alert(1)</script>"})
        if "<script>alert(1)</script>" in mgr.get(f"/items/{key}").text:
            report("[manager] a note's text reached the page unescaped")
        for bad in odd:
            for path, data in (
                ("/markets/add", {"code": bad, "name": bad}),
                ("/markets/MKTA1/people", {"action": bad, "person": bad, "role": bad}),
                (f"/markets/{quote(bad, safe='') or 'X'}/people", {"action": "link", "person": bad, "role": "engineer"}),
                (f"/items/{key}/assign", {"role": bad, "person": bad}),
                (f"/items/{key}/assign", {"role": "vendor", "person": bad, "reason_code": "other", "reason_text": bad}),
                ("/views/save", {"name": bad, "query": bad}),
                (f"/views/{quote(bad, safe='') or '0'}/delete", {}),
            ):
                r = mgr.post(path, data={"csrf": mtok, **data})
                for p in looks_broken(path, r):
                    report(f"[manager] POST {path[:40]} {bad[:12]!r}: {p}")
                if r.status_code >= 500:
                    report(f"[manager] POST {path[:40]} {bad[:12]!r}: server error {r.status_code}")
        for bad in odd:
            for path in ("/intake?job_id=" + quote(bad, safe=""), "/intake?kept=" + quote(bad, safe="")):
                r = mgr.get(path)
                if r.status_code >= 500:
                    report(f"[manager] GET {path[:50]}: server error {r.status_code}")
        for path in ("/performance?days=abc", "/performance?days=-1", "/performance?days=99999"):
            r = mgr.get(path)
            if r.status_code >= 500:
                report(f"[manager] GET {path}: server error {r.status_code}")
        eng = signin(base, USERS["engineer"])
        for path in ("/markets", "/todo", "/performance", "/api/manager/performance", "/admin/lp-updates.csv"):
            if eng.get(path).status_code != 403:
                report(f"[engineer] {path} should be managers only")

    # ---- 4. who can see what
    anon = httpx.Client(base_url=base, follow_redirects=False, timeout=30)
    for path in [
        "/",
        "/manager",
        "/exceptions",
        "/admin/imports",
        "/lessons",
        "/api/queue",
        "/api/me",
        "/items/x",
    ]:
        r = anon.get(path)
        if r.status_code not in (303, 401):
            report(f"[anonymous] {path} returned {r.status_code}, expected a sign-in redirect")
    for role in ("engineer", "permitting"):
        c = signin(base, USERS[role])
        for path in [
            "/manager",
            "/exceptions",
            "/admin/imports",
            "/api/manager/summary",
            "/api/exceptions",
        ]:
            if c.get(path).status_code != 403:
                report(f"[{role}] {path} did not return 403")
    return [
        f"{len(v)}x {k}\n        e.g. {v[0]}" if len(v) > 1 else v[0] for k, v in groups.items()
    ]


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--max-pages", type=int, default=300)
    ap.add_argument(
        "--quick", action="store_true", help="crawl and forms only; skip the query-string fuzzing"
    )
    args = ap.parse_args()
    found = run(args.base_url.rstrip("/"), args.max_pages, args.quick)
    print(f"\n{len(found)} problem(s) found")
    for f in found:
        print("  -", f)
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
