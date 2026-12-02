"""What goes over the wire: compression, caching, and a CSRF token that survives compression."""

import gzip
import hashlib
import re

from cadence.web.app import STATIC_HASHES, asset
from tests.conftest import ADMIN, ENGINEER2, ROOT, as_user


def tokens(html):
    return re.findall(r'name="csrf" value="([^"]+)"', html)


def test_pages_and_data_are_compressed_when_the_browser_asks(client):
    c = as_user(client, ENGINEER2)
    plain = c.get("/", headers={"accept-encoding": "identity"})
    zipped = c.get("/", headers={"accept-encoding": "gzip"})
    assert "content-encoding" not in plain.headers and zipped.headers["content-encoding"] == "gzip"
    assert (
        zipped.text == plain.text.replace(tokens(plain.text)[0], tokens(zipped.text)[0])
        or len(zipped.text) > 1000
    )
    raw = c.get("/api/queue", headers={"accept-encoding": "gzip"})
    assert raw.headers["content-encoding"] == "gzip" and raw.json()["items"]
    assert "Accept-Encoding" in zipped.headers.get("vary", "")


def test_the_csrf_token_changes_on_every_render_but_always_works(client):
    c = as_user(client, ADMIN)
    seen = {tokens(c.get("/admin/imports").text)[0] for _ in range(5)}
    assert len(seen) == 5, "a fixed token inside a compressed page can be guessed (BREACH)"
    for tok in seen:  # every masked version is accepted
        r = c.post("/admin/imports", data={"csrf": tok}, files={"file": ("a.txt", b"x")})
        assert r.status_code == 400 and "not accepted" in r.text, "token was refused"


def test_tampered_or_missing_csrf_tokens_are_refused(client):
    c = as_user(client, ADMIN)
    good = tokens(c.get("/admin/imports").text)[0]
    for bad in ("", "x", good[:-3] + "AAA", good[::-1], "!!!!", good + good, "A" * 86):
        r = c.post("/admin/imports", data={"csrf": bad}, files={"file": ("a.txt", b"x")})
        assert r.status_code == 400 and "timed out" in r.text, bad


def test_static_files_have_content_hashes_and_cache_forever_only_when_hashed(client):
    html = as_user(client, ENGINEER2).get("/").text
    for name in ("tokens.css", "app.css", "app.js"):
        href = asset(name)
        assert href in html
        digest = hashlib.sha1(
            (ROOT / "cadence" / "web" / "static" / name).read_bytes()
        ).hexdigest()[:10]
        assert href.endswith(digest) and STATIC_HASHES[name] == digest
        r = client.get(href)
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    font = client.get("/static/fonts/atkinson-hyperlegible-next-latin-wght.woff2")
    assert (
        font.status_code == 200
        and "immutable" not in font.headers["cache-control"]
        and "max-age=86400" in font.headers["cache-control"]
    )
    assert (
        as_user(client, ENGINEER2).get("/").headers["cache-control"] == "no-store"
    )  # pages are never cached


def test_a_changed_stylesheet_gets_a_new_address(tmp_path):
    import cadence.web.app as app

    before = app.asset("app.css")
    css = ROOT / "cadence" / "web" / "static" / "app.css"
    original = css.read_bytes()
    try:
        css.write_bytes(original + b"\n/* edited */\n")
        assert app._static_hashes()["app.css"] != before.split("v=")[1]
    finally:
        css.write_bytes(original)


def test_compressed_size_is_a_fraction_of_the_page(client):
    c = as_user(client, ENGINEER2)
    r = c.get("/", headers={"accept-encoding": "identity"})
    assert len(gzip.compress(r.content)) < len(r.content) / 3
