"""gallery-dl, with the list of saved videos fetched by a headless browser.

TikTok answers gallery-dl's request for the saved list with an empty reply. The request TikTok's
own web page makes carries signatures created by its scripts, so we open the Favorites tab in
Chromium and read the replies the page receives. Everything else (downloading, file names,
archive) stays plain gallery-dl. Without Playwright installed gallery-dl is used unchanged.

The browser is either started locally or, with ``TIKTOK_BROWSER_URL`` set, runs somewhere else
(the ``browser`` container in docker-compose.yml) and is controlled over the DevTools protocol.

Run like gallery-dl: ``python -m tiny_tiktok_downloader.gdl [gallery-dl arguments]``
"""

from __future__ import annotations

import contextlib
import importlib.util
import ipaddress
import json
import os
import socket
import sys
import time
from urllib.parse import urlsplit, urlunsplit

LIST_PATH = "/api/user/collect/item_list"
TAB = '[data-e2e="favorites-tab"]'
PAGE_TIMEOUT = 60_000      # ms
IDLE_TIMEOUT = 45          # seconds of scrolling without a new page before giving up
STEP = 1_000               # ms between scroll steps
BROWSER_ENV = "TIKTOK_BROWSER_URL"
CONNECT_TIMEOUT = 30       # seconds to wait for a remote browser, e.g. one that is still starting


class SavedList:
    """Collects the pages of the saved list as the browser receives them."""

    def __init__(self) -> None:
        self.items: dict[str, dict] = {}
        self.pages = 0
        self.complete = False
        self.error = ""

    def feed(self, status: int, body: bytes) -> None:
        try:
            data = json.loads(body)
            code = data.get("statusCode", data.get("status_code", 0))
        except (ValueError, AttributeError):
            self.error = f"unreadable reply (HTTP {status}, {len(body)} bytes)"
            return
        if status != 200 or code:
            self.error = f"TikTok returned an error (HTTP {status}, status code {code})"
            return
        self.error = ""
        self.pages += 1
        for item in data.get("itemList") or []:
            self.items[item["id"]] = item
        self.complete = not data.get("hasMore")


def playwright_cookies(jar) -> list[dict]:
    cookies = []
    for c in jar:
        if "tiktok" not in c.domain:
            continue
        cookie = {"name": c.name, "value": c.value or "", "domain": c.domain,
                  "path": c.path, "secure": bool(c.secure)}
        if c.expires:
            cookie["expires"] = float(c.expires)
        cookies.append(cookie)
    return cookies


def devtools_url(url: str) -> str:
    """Chromium only accepts DevTools requests addressed to an IP or localhost, not to a name."""
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "ws") or not host:
        return url   # https/wss: the name is needed to check the certificate
    try:
        ipaddress.ip_address(host)
        return url
    except ValueError:
        pass
    address = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    netloc = address if parts.port is None else f"{address}:{parts.port}"
    return urlunsplit(parts._replace(netloc=netloc))


def connect(chromium, url: str, log):
    deadline = time.monotonic() + CONNECT_TIMEOUT
    while True:
        try:
            return chromium.connect_over_cdp(devtools_url(url), timeout=10_000)
        except Exception as exc:
            if time.monotonic() >= deadline:
                # the URL is left out, it may contain a password or token
                raise RuntimeError(
                    f"cannot reach the browser set in {BROWSER_ENV}; is the browser container "
                    f"running? (see docker-compose.yml) [{type(exc).__name__}]") from None
            log.info("waiting for the browser")
            time.sleep(2)


@contextlib.contextmanager
def open_browser(playwright, log):
    remote = os.environ.get(BROWSER_ENV, "").strip()
    if remote:
        browser = connect(playwright.chromium, remote, log)
    else:   # /dev/shm is tiny in containers
        browser = playwright.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
    try:
        yield browser
    finally:
        browser.close()   # a remote browser keeps running, we only disconnect


def read_saved_list(profile_url: str, cookies: list[dict], result: SavedList, log) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw, open_browser(pw, log) as browser:
        # a separate context: our cookies never mix with others and are dropped afterwards
        context = None
        try:
            major = browser.version.split(".")[0]
            context = browser.new_context(
                # the default says "HeadlessChrome"
                user_agent=f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                           f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36",
                viewport={"width": 1366, "height": 900}, locale="en-US")
            context.add_cookies(cookies)
            page = context.new_page()
            replies = []
            page.on("response", lambda r: replies.append(r)
                    if urlsplit(r.url).path.rstrip("/") == LIST_PATH else None)
            page.goto(profile_url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT)
            try:
                page.locator(TAB).first.click(timeout=PAGE_TIMEOUT)
            except Exception:
                result.error = ("no Favorites tab on the profile page. It is only shown on your "
                                "own profile: login required (export fresh cookies and check "
                                "TIKTOK_USERNAME), or TikTok is showing a captcha")
                return
            idle = 0.0
            while not result.complete and idle < IDLE_TIMEOUT:
                page.mouse.wheel(0, -600)    # a short way up and down again re-triggers
                page.mouse.wheel(0, 20_000)  # loading if the page is already at the bottom
                page.wait_for_timeout(STEP)
                idle += STEP / 1000
                while replies:
                    reply = replies.pop(0)
                    try:
                        body = reply.body()
                    except Exception:
                        continue
                    before = result.pages
                    result.feed(reply.status, body)
                    if result.pages > before:
                        idle = 0.0
                        log.info("saved list page %d (%d posts)", result.pages, len(result.items))
        finally:
            if context is not None:
                context.close()


def _execute(request, extractor, url, query_parameters) -> bool:
    """Replacement for TiktokSavedPostItemListRequest.execute()."""
    result = SavedList()
    extractor.log.info("%s: reading the saved list with a headless browser", url)
    try:
        read_saved_list(url, playwright_cookies(extractor.cookies), result, extractor.log)
    except Exception as exc:
        result.error = f"browser failed: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}"
    request.items = result.items   # download what we got, even if the list is incomplete
    if result.complete:
        return True
    extractor.log.error("%s: failed to retrieve user/collect/item_list page %d: %s", url,
                        result.pages + 1, result.error or "no further reply from TikTok")
    return False


def install() -> bool:
    if importlib.util.find_spec("playwright") is None:
        return False
    from gallery_dl.extractor import tiktok

    tiktok.TiktokSavedPostItemListRequest.execute = _execute
    return True


def main() -> int:
    import gallery_dl

    install()
    return gallery_dl.main()


if __name__ == "__main__":
    sys.exit(main())
