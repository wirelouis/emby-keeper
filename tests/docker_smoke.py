"""Smoke-test an actual local Docker Web worker without Telegram network use."""
import json
import os
import sys
import time
from pathlib import Path
from http.cookiejar import CookieJar
from urllib.request import build_opener, HTTPCookieProcessor, Request
from urllib.parse import urlencode
from urllib.error import HTTPError

base = sys.argv[1].rstrip("/")
password = os.environ["SMOKE_WEBPASS"]
client = build_opener(HTTPCookieProcessor(CookieJar()))

def req(path, data=None, form=False):
    payload = None if data is None else (urlencode(data).encode() if form else json.dumps(data).encode())
    headers = {} if data is None else {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
    try:
        with client.open(Request(base + path, data=payload, headers=headers), timeout=30) as response:
            body = response.read()
            return json.loads(body) if "application/json" in response.headers.get("Content-Type", "") else body
    except HTTPError as exc:
        print(f"{path}: HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        raise

def until(predicate, timeout=60):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            last = predicate()
            if last:
                return last
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise AssertionError("Timed out waiting for worker state")

until(lambda: req("/healthz"))
# Protected routes must not disclose the configuration to a new session.
try:
    req("/config/current")
    raise AssertionError("Unauthenticated config read succeeded")
except HTTPError as exc:
    assert exc.code == 401
try:
    req("/sites/editor", {"module": "notifier", "revision": "fake"})
    raise AssertionError("Unauthenticated site editor succeeded")
except HTTPError as exc:
    assert exc.code == 401
req("/login", {"password": password}, form=True)
def ready(expected=None, count=None):
    s = req("/checkins/status")
    return s if s.get("applied") and (expected is None or s.get("revision") == expected) and (count is None or len(s["sites"]) == count) else None

def change(site, enabled, state):
    return req("/checkins/change", {"account": state["accounts"][0]["id"], "site": site,
                                   "enabled": enabled, "revision": state["desired"]})

snapshot = Path(sys.argv[2])
if len(sys.argv) > 3 and sys.argv[3] == "--after-restart":
    before = json.loads(snapshot.read_text())
    state = until(lambda: ready(before["revision"], 1))
    assert state["instance"] != before["instance"], "Stale worker status after restart"
    assert state["sites"][0]["site"] == "bibi"
    assert state["sites"][0]["next"] == before["next"], "Cached plan was lost"
    new = change("bibi", False, state)
    until(lambda: ready(new["revision"], 0))
    print("Docker restart persistence passed")
    sys.exit(0)

state = until(lambda: ready(count=0))
assert len(state["accounts"]) == 1
assert "bibi" in state["catalog"] and "cc" in state["catalog"]
assert until(lambda: req("/modules/status").get("applied"))
pid = state["pid"]
account = state["accounts"][0]["id"]
new = change("bibi", True, state)
state = until(lambda: ready(new["revision"], 1))
assert state["pid"] == pid and state["sites"][0]["site"] == "bibi"
assert state["sites"][0]["next"]
old = state["sites"][0]["next"]
new = change("cc", True, state)
state = until(lambda: ready(new["revision"], 2))
assert state["pid"] == pid
assert next(s["next"] for s in state["sites"] if s["site"] == "bibi") == old
try:
    change("no_such_site_123456", True, state)
    raise AssertionError("Invalid site accepted")
except HTTPError as exc:
    assert exc.code == 400
assert req("/checkins/status")["desired"] == state["desired"], "Invalid site changed configuration"
new = change("cc", False, state)
state = until(lambda: ready(new["revision"], 1))
assert state["pid"] == pid and state["sites"][0]["next"] == old
# Both architectures verify the real site API, persisted TOML and conflict protection.
import tomllib
site_request = {"module": "checkiner", "account": account, "site": "bibi", "revision": state["desired"]}
view = req("/sites/editor", site_request)
assert view["scope"] == "shared"
assert "bibi" in view["path"]
saved = req("/sites/save", {**site_request, "updates": {"interval_days": "2"}})
assert saved["changed"]
state = until(lambda: ready(saved["revision"], 1))
assert state["pid"] == pid
assert tomllib.loads(req("/config/current"))["checkiner"]["bibi"]["interval_days"] == 2
try:
    req("/sites/save", {**site_request, "updates": {"interval_days": "3"}})
    raise AssertionError("Stale site revision accepted")
except HTTPError as exc:
    assert exc.code == 409
try:
    req("/sites/save", {**site_request, "revision": state["desired"], "updates": {"interval_days": "0"}})
    raise AssertionError("Invalid site schedule accepted")
except HTTPError as exc:
    assert exc.code == 400
assert req("/checkins/status")["desired"] == state["desired"]
saved = req("/sites/save", {**site_request, "revision": state["desired"], "updates": {"interval_days": ""}})
state = until(lambda: ready(saved["revision"], 1))
valid = req("/config/current")
bad = valid.replace('"bibi"', '"no_such_site_123456"')
assert bad != valid
new = req("/config/save", {"config": bad, "revision": state["desired"]})
def rejected():
    s = req("/checkins/status")
    return s if s.get("requested") == new["revision"] and s.get("error") and not s.get("applied") else None
error = until(rejected)
assert error["pid"] == pid and error["sites"][0]["site"] == "bibi"
new = req("/config/save", {"config": valid, "revision": error["desired"]})
state = until(lambda: ready(new["revision"], 1))
assert state["pid"] == pid
# Confirm real media/notification managers acknowledge changes with the same PID.
def module_ready(expected, module, status):
    result = req("/modules/status")
    return result if (result.get("applied") and result.get("revision") == expected
                      and result["modules"].get(module) == status
                      and result.get("module_revisions", {}).get(module) == expected) else None

media = req("/modules/media", {"module": "emby", "operation": "add",
    "name": "CI offline", "url": "https://example.org", "username": "ci-only",
    "password": "ci-only", "interval_days": "10", "time_range": "23:59",
    "revision": state["desired"]})
worker = until(lambda: module_ready(media["revision"], "emby", "active"))
assert worker["pid"] == pid
removed = req("/modules/media", {"module": "emby", "operation": "remove",
    "index": 0, "revision": worker["desired"]})
worker = until(lambda: module_ready(removed["revision"], "emby", "idle"))
assert worker["pid"] == pid
# Adding a second time after removing the last account exercises account=[].
media = req("/modules/media", {"module": "emby", "operation": "add",
    "name": "CI re-added", "url": "https://example.net", "username": "ci-only",
    "password": "ci-only", "interval_days": "10", "time_range": "23:59",
    "revision": worker["desired"]})
worker = until(lambda: module_ready(media["revision"], "emby", "active"))
assert worker["pid"] == pid
assert tomllib.loads(req("/config/current"))["emby"]["account"][0]["name"] == "CI re-added"
removed = req("/modules/media", {"module": "emby", "operation": "remove",
    "index": 0, "revision": worker["desired"]})
worker = until(lambda: module_ready(removed["revision"], "emby", "idle"))
assert worker["pid"] == pid
# A loopback-only target is never a real external notification destination.
notice = req("/modules/change", {"module": "notifier", "enabled": True,
    "method": "apprise", "apprise_uri": "json://127.0.0.1:9", "revision": worker["desired"]})
worker = until(lambda: module_ready(notice["revision"], "notifier", "active"))
assert worker["pid"] == pid
notice = req("/modules/change", {"module": "notifier", "enabled": False,
    "revision": worker["desired"]})
worker = until(lambda: module_ready(notice["revision"], "notifier", "disabled"))
assert worker["pid"] == pid
# Global configuration and bot override apply without replacing the worker.
global_settings = req("/sites/save", {"module": "checkiner_global",
    "revision": worker["desired"], "updates": {"retries": "2", "timeout": "150"}})
state = until(lambda: ready(global_settings["revision"], 1))
assert state["pid"] == pid
assert tomllib.loads(req("/config/current"))["checkiner"]["retries"] == 2
new = req("/sites/save", {**site_request, "revision": state["desired"],
    "updates": {"bot_username": "@NewCheckinBot"}})
state = until(lambda: ready(new["revision"], 1))
assert state["pid"] == pid
assert tomllib.loads(req("/config/current"))["checkiner"]["bibi"]["bot_username"] == "NewCheckinBot"
new = req("/sites/save", {**site_request, "revision": state["desired"],
    "updates": {"bot_username": ""}})
state = until(lambda: ready(new["revision"], 1))
assert state["pid"] == pid
assert until(lambda: req("/modules/status").get("applied"))
snapshot.write_text(json.dumps({"revision": state["revision"], "instance": state["instance"],
                                "next": state["sites"][0]["next"]}))
print("Docker Web smoke test passed: same PID, add/remove, unchanged schedule, invalid config, recovery")
