"""Framing policy of the dashboard page: only the page itself and OCV's origins may put it in an iframe.

The header says who may DISPLAY the page. It must not change who may CALL the server: the Host check and
the X-Companion / Origin guard stay as they were (the last tests pin that). Everything runs in-process on a
throwaway database: nothing here talks to Schwab, sends an order or opens a port.
"""
import importlib
import logging
import sys

import pytest
from fastapi.testclient import TestClient

DEFAULT = "frame-ancestors 'self' http://localhost:3001 http://127.0.0.1:3001"
ONLY_SELF = "frame-ancestors 'self'"


@pytest.fixture
def load_app(tmp_path, monkeypatch):
    """Import a fresh companion.app under a given COMPANION_FRAME_ANCESTORS.

    The module builds its Poller and Trader when it is imported, so the poller gets a store in tmp_path
    (never the folder's own data/companion.db). companion.schwab is imported first so that it reads .env
    once, before the environment of the test is set."""
    from companion import poller, schwab, store      # noqa: F401
    monkeypatch.setattr(poller, "Store", lambda *a, **k: store.Store(tmp_path / "t.db"))
    for var in ("COMPANION_PORT", "EDGE_TRADER_DEMO", "EDGE_TRADER_PRIVATE"):
        monkeypatch.delenv(var, raising=False)

    def load(frame_ancestors=None):
        if frame_ancestors is None:
            monkeypatch.delenv("COMPANION_FRAME_ANCESTORS", raising=False)
        else:
            monkeypatch.setenv("COMPANION_FRAME_ANCESTORS", frame_ancestors)
        sys.modules.pop("companion.app", None)
        return importlib.import_module("companion.app")

    yield load
    sys.modules.pop("companion.app", None)      # the next test that imports the app builds its own


def _client(app, host="127.0.0.1"):
    return TestClient(app.app, base_url=f"http://{host}:{app.PORT}")


def test_dashboard_page_carries_the_default_frame_ancestors(load_app):
    app = load_app()
    for host in ("127.0.0.1", "localhost"):
        for url in ("/", "/?view=entry", "/?view=manage"):
            r = _client(app, host).get(url)
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
            assert r.headers.get_list("content-security-policy") == [DEFAULT]      # exactly one header
            assert r.headers["cache-control"] == "no-store"                        # the old header is kept


def test_only_the_html_page_carries_the_policy(load_app):
    """The header belongs to the one HTML response: JSON, images and the Host refusal carry none."""
    app = load_app()
    c = _client(app)
    for url in ("/api/ui/prefs", "/favicon.ico", "/icon.png"):
        r = c.get(url)
        assert r.status_code == 200, url
        assert "content-security-policy" not in r.headers, url
    refused = TestClient(app.app, base_url="http://evil.example:8770").get("/")
    assert refused.status_code == 403 and "content-security-policy" not in refused.headers


def test_env_replaces_the_origin_list(load_app):
    app = load_app("http://localhost:3002, https://ocv.example:8443  http://[::1]:3002")
    expected = "frame-ancestors 'self' http://localhost:3002 https://ocv.example:8443 http://[::1]:3002"
    for url in ("/", "/?view=entry"):
        assert _client(app).get(url).headers["content-security-policy"] == expected


@pytest.mark.parametrize("raw", [None, "", "   ", ",", " , \t"])
def test_unset_or_blank_means_the_ocv_origins(load_app, raw):
    assert load_app(raw).FRAME_POLICY == DEFAULT      # a blank line copied from .env.example is "unset"


@pytest.mark.parametrize("raw", ["none", "NONE", "'none'"])
def test_none_means_only_the_page_itself(load_app, raw, caplog):
    with caplog.at_level(logging.WARNING, logger="companion"):
        app = load_app(raw)
    assert _client(app).get("/").headers["content-security-policy"] == ONLY_SELF
    assert [r for r in caplog.records if r.name == "companion"] == []      # said on purpose, not a typo


def test_case_slashes_and_duplicates_are_tidied(load_app, caplog):
    with caplog.at_level(logging.WARNING, logger="companion"):
        app = load_app("HTTP://LocalHost:3001/ http://localhost:3001 'self' http://127.0.0.1:3001//")
    assert app.FRAME_POLICY == DEFAULT
    assert [r for r in caplog.records if r.name == "companion"] == []      # nothing here is a typo


@pytest.mark.parametrize("bad", [
    "*", "https:", "http:", "http://*.example.com", "http://example.com:*", "http://x.test/path",
    "http://x.test?q=1", "http://x.test#frag", "http://user@x.test", "http://x.test:123456",
    "ws://x.test:3001", "file:///tmp", "data:", "localhost:3001", "x.test", "'unsafe-inline'",
    "'unsafe-eval'", "none", "http://x.test:3001;script-src", "\"http://x.test:3001\"", "http://",
])
def test_anything_that_is_not_a_plain_origin_is_dropped(load_app, bad):
    app = load_app(f"http://ok.test:3001 {bad}")
    assert app.FRAME_POLICY == "frame-ancestors 'self' http://ok.test:3001"
    assert _client(app).get("/").headers["content-security-policy"] == app.FRAME_POLICY


def test_a_value_with_line_breaks_cannot_add_headers(load_app):
    app = load_app("http://ok.test:3001\r\nSet-Cookie: a=b\nX-Evil: 1")
    assert app.FRAME_POLICY == "frame-ancestors 'self' http://ok.test:3001"
    r = _client(app).get("/")
    assert "set-cookie" not in r.headers and "x-evil" not in r.headers


def test_a_value_with_no_valid_origin_narrows_and_never_falls_back_to_the_default(load_app, caplog):
    with caplog.at_level(logging.WARNING, logger="companion"):
        app = load_app("localhost:3001 *")
    assert app.FRAME_POLICY == ONLY_SELF
    assert "'localhost:3001'" in caplog.text and "'*'" in caplog.text      # each dropped value is named


def test_framing_origins_are_not_added_to_the_request_allowlists(load_app):
    app = load_app("http://localhost:3002")
    assert app.ORIGINS == {f"http://127.0.0.1:{app.PORT}", f"http://localhost:{app.PORT}"}
    assert app.HOSTS == {f"127.0.0.1:{app.PORT}", f"localhost:{app.PORT}"}


def test_a_page_that_frames_edge_trader_still_cannot_call_it(load_app):
    app = load_app()
    own = f"http://127.0.0.1:{app.PORT}"
    c = _client(app)
    body = {"symbol": "SPY"}
    # OCV's own origin, even with the header a script could add: refused, as before the patch
    r = c.post("/api/ui/select", json=body, headers={"X-Companion": "1", "Origin": "http://localhost:3001"})
    assert r.status_code == 403 and r.json()["detail"] == "cross-origin request refused"
    # no X-Companion header at all
    r = c.post("/api/ui/select", json=body, headers={"Origin": own})
    assert r.status_code == 403 and r.json()["detail"] == "missing X-Companion header"
    # the page's own origin with the header: accepted
    assert c.post("/api/ui/select", json=body, headers={"X-Companion": "1", "Origin": own}).status_code == 200


def test_the_host_check_still_refuses_a_proxied_or_foreign_host(load_app):
    app = load_app()
    for base in ("http://localhost:3001", "http://127.0.0.1:3001", "http://evil.example:8770"):
        r = TestClient(app.app, base_url=base).get("/")
        assert r.status_code == 403 and r.json() == {"error": "unexpected host"}
