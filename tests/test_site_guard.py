"""Requests from other websites are refused; the app's own, and scripts, are not."""

import re

import pytest
from fastapi.testclient import TestClient

import web_app
from src.site_guard import SiteGuard, allowed_hosts


@pytest.mark.parametrize("host, ok", [
    ("localhost:8080", True), ("127.0.0.1:8080", True), ("[::1]:8080", True), ("LOCALHOST", True),
    ("192.168.1.20:8080", True), ("my-pc:8080", True), ("my-pc.local:8080", True),
    ("music.example:8080", True),                       # in ALLOWED_HOSTS
    ("evil.example:8080", False), ("localhost.evil.example", False), ("127.0.0.1.evil.example", False),
    ("evil.example@localhost", False), ("localhost:port", False), ("", False),
])
def test_only_names_that_can_be_ours_are_answered(host, ok):
    guard = SiteGuard(None, allowed={"music.example"})
    assert (guard.problem("GET", {"host": host}) == "") is ok


@pytest.mark.parametrize("headers, ok", [
    ({}, True),                                                             # curl
    ({"origin": "http://localhost:8080", "sec-fetch-site": "same-origin"}, True),
    ({"origin": "https://music.example"}, True),                            # behind a proxy
    ({"origin": "http://evil.example"}, False),
    ({"origin": "http://localhost:3000"}, False),                           # another program on this PC
    ({"origin": "null"}, False),
    ({"sec-fetch-site": "cross-site"}, False),
])
def test_only_our_own_page_may_change_things(headers, ok):
    guard = SiteGuard(None, allowed={"music.example"})
    for method in ("POST", "PUT", "DELETE"):
        assert (guard.problem(method, {"host": "localhost:8080", **headers}) == "") is ok
    assert guard.problem("GET", {"host": "localhost:8080", **headers}) == ""     # a link from elsewhere works


def test_a_page_on_the_usual_port_leaves_it_out():
    guard = SiteGuard(None, allowed=set())
    assert guard.problem("POST", {"host": "my-pc", "origin": "http://my-pc"}) == ""
    assert guard.problem("POST", {"host": "my-pc:80", "origin": "http://my-pc"}) == ""


def test_allowed_hosts_is_a_comma_list(monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", " Music.Example, pc.tail1234.ts.net ,")
    assert allowed_hosts() == {"music.example", "pc.tail1234.ts.net"}
    monkeypatch.setenv("ALLOWED_HOSTS", "*")
    assert SiteGuard(None).problem("GET", {"host": "anything.example"}) == ""


def test_another_site_cant_reset_the_library(monkeypatch):
    reset = []
    monkeypatch.setattr(web_app.StateStore, "reset", lambda self, *args: reset.append(args))
    client = TestClient(web_app.app, base_url="http://localhost:8080")
    r = client.post("/api/state/reset", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and "another website" in r.text and reset == []
    r = client.get("/api/links", headers={"Host": "evil.example:8080"})
    assert r.status_code == 403 and "ALLOWED_HOSTS=evil.example" in r.text


def test_every_answer_has_the_safe_headers():
    client = TestClient(web_app.app, base_url="http://localhost:8080")
    for path, host in (("/", ""), ("/api/status", ""), ("/static/style.css", ""), ("/docs", ""), ("/nothing", ""),
                       ("/", "evil.example")):
        r = client.get(path, headers={"Host": host} if host else {})
        assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff", path
        assert r.headers["referrer-policy"] == "same-origin"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_only_the_pages_own_script_may_run():
    client = TestClient(web_app.app, base_url="http://localhost:8080")
    used = set()
    for path in ("/", "/", "/playlist/none"):
        r = client.get(path)
        policy = r.headers["content-security-policy"]
        nonce = re.search(r"script-src 'nonce-([\w-]+)'", policy)
        assert nonce and "script-src 'nonce-" in policy and len(r.headers.get_list("content-security-policy")) == 1
        scripts = re.findall(r"<script([^>]*)>", r.text)
        assert scripts and all(s.endswith(f' nonce="{nonce[1]}"') for s in scripts)
        assert all(re.fullmatch(r' src="/static/js/\w+\.js\?v=\w{16}" nonce=.*', s) for s in scripts if "src" in s)
        assert "require-trusted-types-for 'script'; trusted-types 'none'" in policy     # nor made up as it goes
        assert not re.search(r"<[^>]* on[a-z]+=", r.text)       # the policy blocks those, without a word
        used.add(nonce[1])
    assert len(used) == 3
