import json
from http.cookiejar import Cookie

import pytest

from tiny_tiktok_downloader import gdl, sync


def reply(ids, more):
    return json.dumps({"statusCode": 0, "hasMore": more,
                       "itemList": [{"id": i} for i in ids]}).encode()


def test_pages_are_merged_until_the_last_one():
    saved = gdl.SavedList()
    saved.feed(200, reply(["1", "2"], True))
    saved.feed(200, reply(["1", "2"], True))     # TikTok may send a page twice
    assert not saved.complete
    saved.feed(200, reply(["3"], False))
    assert saved.complete and list(saved.items) == ["1", "2", "3"]


def test_empty_list_is_complete_but_empty_reply_is_not():
    saved = gdl.SavedList()
    saved.feed(200, b"")
    assert not saved.complete and "0 bytes" in saved.error
    saved.feed(200, b'{"statusCode": 0, "hasMore": false}')
    assert saved.complete and not saved.items and not saved.error
    bad = gdl.SavedList()
    bad.feed(200, b'{"statusCode": 10222}')
    assert not bad.complete and "10222" in bad.error


class Log:
    def __init__(self):
        self.lines = []

    def info(self, msg, *args):
        self.lines.append("[tiktok][info] " + msg % args)

    def error(self, msg, *args):
        self.lines.append("[tiktok][error] " + msg % args)


class Request:
    items = None


class Extractor:
    cookies = ()

    def __init__(self):
        self.log = Log()


def run(monkeypatch, browser):
    monkeypatch.setattr(gdl, "read_saved_list", browser)
    request, extractor = Request(), Extractor()
    ok = gdl._execute(request, extractor, "https://www.tiktok.com/@me", {})
    return ok, request, extractor.log.lines


def test_incomplete_list_keeps_items_and_is_detected_by_sync(monkeypatch):
    def browser(url, cookies, result, log):
        result.feed(200, reply(["1"], True))
        raise RuntimeError("page closed\ndetails")

    ok, request, lines = run(monkeypatch, browser)
    assert not ok and list(request.items) == ["1"]
    assert sync.LIST_FAILED.search(lines[-1]) and "page closed" in lines[-1]


def test_complete_list(monkeypatch):
    ok, request, lines = run(monkeypatch,
                             lambda u, c, result, log: result.feed(200, reply(["7"], False)))
    assert ok and list(request.items) == ["7"]
    assert not any("[error]" in line for line in lines)


def test_only_tiktok_cookies_reach_the_browser():
    def cookie(domain):
        return Cookie(0, "n", "v", None, False, domain, True, True, "/", True, True,
                      2000000000, False, None, None, {})

    assert [c["domain"] for c in gdl.playwright_cookies(
        [cookie(".tiktok.com"), cookie(".example.com")])] == [".tiktok.com"]


def test_devtools_url_resolves_names_but_keeps_ips_and_tls(monkeypatch):
    monkeypatch.setattr(gdl.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("172.20.0.3", 9222))])
    assert gdl.devtools_url("http://browser:9222") == "http://172.20.0.3:9222"
    for url in ("http://10.0.0.5:9222", "https://browser.example:443", "wss://b/x?token=1"):
        assert gdl.devtools_url(url) == url


class Chromium:
    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def connect_over_cdp(self, url, timeout):
        self.calls.append(("cdp", url))
        if len(self.calls) <= self.fail:
            raise ConnectionError("refused " + url)
        return Browser()

    def launch(self, **kwargs):
        self.calls.append(("launch",))
        return Browser()


class Browser:
    closed = False

    def close(self):
        self.closed = True


@pytest.mark.parametrize("env, expected", [("", "launch"), ("http://127.0.0.1:9222", "cdp")])
def test_remote_browser_is_used_when_configured(monkeypatch, env, expected):
    monkeypatch.setenv(gdl.BROWSER_ENV, env)
    chromium = Chromium()
    with gdl.open_browser(type("P", (), {"chromium": chromium}), Log()) as browser:
        pass
    assert chromium.calls[0][0] == expected and browser.closed


def test_connect_waits_for_a_starting_browser_and_hides_the_url(monkeypatch):
    monkeypatch.setattr(gdl.time, "sleep", lambda s: None)
    chromium = Chromium(fail=2)
    gdl.connect(chromium, "http://127.0.0.1:9222", Log())
    assert len(chromium.calls) == 3
    monkeypatch.setattr(gdl, "CONNECT_TIMEOUT", 0)
    with pytest.raises(RuntimeError, match="cannot reach the browser") as error:
        gdl.connect(Chromium(fail=9), "http://user:secret@127.0.0.1:9222", Log())
    assert "secret" not in str(error.value)
