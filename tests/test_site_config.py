"""Scoped edits must preserve configuration semantics and unrelated data."""
import json
import subprocess
import sys
import tomllib

import pytest

from embykeeper.runtime import account_id
from embykeeper.schema import Config
from embykeeper.site_config import apply_editor, editor_view, catalog_context, apply_media_account_edit
from embykeeper.web_runtime import validate_hot_change, RESTART_REQUIRED

ACCOUNT = account_id("+10000000000")
SECOND = account_id("+10000000001")
BASE = """
# Keep this comment
[checkiner]
interval_days = 1
random_start = 0
[checkiner.bibi]
time_range = "12:00" # keep site comment
extra_key = "old"
[checkiner.bibi.nested]
keep = "value" # keep nested comment
[checkiner.cc]
time_range = "23:00"

[monitor.pornfans_answer]
only_history = true
possibility = 0.7

[messager.pornfans]
interval = 1800

[registrar."templ_a<TestBot>"]
times = ["09:00"]

[[telegram.account]]
phone = "+10000000000"
api_hash = "never-return-this"
[telegram.account.site]
checkiner = ["bibi", "cc"]
monitor = ["pornfans_answer"]
messager = ["pornfans"]
registrar = ["templ_a<TestBot>"]

[[telegram.account]]
phone = "+10000000001"
[telegram.account.site]
checkiner = ["bibi"]
[telegram.account.checkiner_config]
interval_days = 3
[telegram.account.checkiner_config.bibi]
time_range = "14:00"

[[emby.account]]
url = "https://example.org"
username = "old"
password = "secret-media"
time = [300, 600] # keep media
use_proxy = true
[[emby.account]]
url = "https://example.net"
username = "other"
password = "other-secret"
[[subsonic.account]]
url = "https://example.com"
username = "audio"
password = "secret-audio"
[notifier]
enabled = false
method = "telegram"
apprise_uri = "json://secret-endpoint"
"""

def target(module, site=None, account=ACCOUNT, index=None, **kw):
    return {"module": module, "site": site, "account": account, "index": index, **kw}

def parse(text):
    return tomllib.loads(text)

def field(view, name):
    return next(f for f in view["fields"] if f["key"] == name)

def test_shared_checkin_edit_preserves_comments_and_other_sites():
    request = target("checkiner", "bibi")
    view = editor_view(BASE, request)
    assert view["scope"] == "shared" and field(view, "time_range")["value"] == "12:00"
    assert "never-return-this" not in json.dumps(view)
    new = apply_editor(BASE, {**request, "updates": {"time_range": "13:00", "interval_days": "2"}})
    before, after = parse(BASE), parse(new)
    assert after["checkiner"]["bibi"]["time_range"] == "13:00"
    assert after["checkiner"]["bibi"]["interval_days"] == 2
    assert after["checkiner"]["cc"] == before["checkiner"]["cc"]
    assert after["telegram"] == before["telegram"]
    assert "# Keep this comment" in new and "# keep site comment" in new and "# keep nested comment" in new
    validate_hot_change(Config.model_validate(before), Config.model_validate(after))

def test_existing_account_scope_and_removing_override():
    request = target("checkiner", "bibi", account=SECOND)
    assert editor_view(BASE, request)["scope"] == "account"
    new = apply_editor(BASE, {**request, "updates": {"time_range": ""}})
    values = parse(new)
    assert "time_range" not in values["telegram"]["account"][1]["checkiner_config"]["bibi"]
    assert values["checkiner"] == parse(BASE)["checkiner"]
    assert values["telegram"]["account"][1]["checkiner_config"]["interval_days"] == 3

def test_create_site_and_edit_nested_custom_parameters():
    request = target("checkiner", "bibi")
    new = apply_editor(BASE, {**request, "extra": 'extra_key = "new"\n[nested]\nkeep = "value"\nadd = 3\n'})
    assert parse(new)["checkiner"]["bibi"]["nested"] == {"keep": "value", "add": 3}
    assert "# keep nested comment" in new
    created = apply_editor(new, target("checkiner", "templ_a<NewBot>", updates={"interval_days": "<2,3>"}))
    assert parse(created)["checkiner"]["templ_a<NewBot>"]["interval_days"] == "<2,3>"
    assert parse(created)["telegram"] == parse(BASE)["telegram"]
    assert apply_editor(BASE, request) == BASE

@pytest.mark.parametrize("module,site,updates,expected", [
    ("monitor", "pornfans_answer", {"only_history": "false", "possibility": "0.5"}, {"only_history": False, "possibility": 0.5}),
    ("messager", "pornfans", {}, {"interval": 2400}),
    ("registrar", "templ_a<TestBot>", {"times": "", "interval_minutes": "5"}, {"interval_minutes": 5}),
])
def test_non_checkin_site_edit_is_staged(module, site, updates, expected):
    request = target(module, site, updates=updates)
    if module == "messager":
        request["extra"] = "interval = 2400"
    new = apply_editor(BASE, request)
    after = parse(new)
    assert after[module][site] == expected
    assert after["telegram"] == parse(BASE)["telegram"]
    assert after["checkiner"] == parse(BASE)["checkiner"]
    with pytest.raises(ValueError, match=RESTART_REQUIRED):
        validate_hot_change(Config.model_validate(parse(BASE)), Config.model_validate(after))

@pytest.mark.parametrize("module,secret", [("emby", "secret-media"), ("subsonic", "secret-audio")])
def test_media_full_editor_keeps_password_without_echoing_it(module, secret):
    request = target(module, index=0)
    view = editor_view(BASE, request)
    assert field(view, "password")["present"]
    assert field(view, "password")["value"] == ""
    assert secret not in json.dumps(view)
    assert "other-secret" not in json.dumps(view)
    new = apply_editor(BASE, {**request, "updates": {"username": "new", "password": "", "time": "[120, 240]", "enabled": "false"}})
    account = parse(new)[module]["account"][0]
    assert account["username"] == "new" and account["password"] == secret
    assert account["time"] == [120, 240] and account["enabled"] is False
    if module == "emby":
        assert parse(new)["emby"]["account"][1] == parse(BASE)["emby"]["account"][1]
        assert "# keep media" in new

def test_notifier_and_legacy_media_edit():
    request = target("notifier")
    assert "secret-endpoint" not in json.dumps(editor_view(BASE, request))
    new = apply_editor(BASE, {**request, "updates": {"once": "true", "apprise_uri": ""}})
    assert parse(new)["notifier"]["once"] is True
    assert parse(new)["notifier"]["apprise_uri"] == "json://secret-endpoint"
    legacy = '[[subsonic]]\nurl="https://example.com"\nusername="u"\npassword="p"\nversion="1"\nua="old"\n'
    view = editor_view(legacy, target("subsonic", index=0))
    assert field(view, "version")["value"] == "1"
    new = apply_editor(legacy, target("subsonic", index=0, updates={"version": "2", "ua": "new"}))
    assert parse(new)["subsonic"][0]["version"] == "2"
    assert parse(new)["subsonic"][0]["ua"] == "new"

@pytest.mark.parametrize("payload", [
    {"module": "checkiner", "account": ACCOUNT, "site": "timeout", "updates": {"time_range": "12:00"}},
    {"module": "checkiner", "account": ACCOUNT, "site": "missing_site_99999", "updates": {"time_range": "12:00"}},
    target("checkiner", "bibi", account="wrong", updates={"time_range": "12:00"}),
    target("checkiner", "bibi", updates={"interval_days": "0"}),
    target("checkiner", "bibi", updates={"time_range": "not-a-time"}),
    target("checkiner", "bibi", extra="time_range = 8"),
    target("checkiner", "bibi", extra="[[bad"),
    target("monitor", "pornfans_answer", updates={"possibility": "2"}),
    target("registrar", "templ_a<TestBot>", updates={"interval_minutes": "3"}),
    target("registrar", "templ_a<TestBot>", updates={"times": '["invalid"]'}),
    target("emby", index=0, updates={"url": ""}),
    target("emby", index=10, updates={"username": "wrong"}),
    target("emby", index=0, updates={"api_hash": "wrong"}),
    target("emby", index=0, updates={"time": "[2, 1]"}),
])
def test_invalid_scoped_edits_are_rejected(payload):
    with pytest.raises((TypeError, ValueError)):
        apply_editor(BASE, payload)

def test_catalog_context_and_real_resolver():
    context = catalog_context(BASE, target("monitor"))
    assert context["names"] == ["pornfans_answer"]
    assert context["configured"] == ["pornfans_answer"]
    assert "pornfans_answer" in context["catalog"]
    assert "never-return-this" not in json.dumps(context)
    result = subprocess.run([sys.executable, "-m", "embykeeper.telegram.site_catalog"],
                            input=json.dumps({"module": "monitor", "names": ["pornfans_answer"]}),
                            text=True, capture_output=True, timeout=25)
    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert any(s["site"] == "pornfans_answer" and s["selected"] for s in data["sites"])


def test_global_checkin_settings_preserve_sites_and_accounts():
    request = {"module": "checkiner_global"}
    view = editor_view(BASE, request)
    assert view["allow_extra"] is False
    assert len(view["fields"]) == 6 and view["extra"] == ""
    assert field(view, "interval_days")["value"] == "1"
    updated = apply_editor(BASE, {**request, "updates": {
        "time_range": "<12:00,13:00>", "interval_days": "2",
        "retries": "0", "timeout": "180", "concurrency": "2", "random_start": "5",
    }})
    before, after = parse(BASE), parse(updated)
    assert after["checkiner"]["retries"] == 0
    assert after["checkiner"]["time_range"] == "<12:00,13:00>"
    assert after["checkiner"]["interval_days"] == 2
    assert after["checkiner"]["bibi"] == before["checkiner"]["bibi"]
    assert after["checkiner"]["cc"] == before["checkiner"]["cc"]
    assert after["telegram"] == before["telegram"]
    assert "# keep site comment" in updated
    validate_hot_change(Config.model_validate(before), Config.model_validate(after))
    cleared = apply_editor(updated, {**request, "updates": {"retries": "", "time_range": ""}})
    assert Config.model_validate(parse(cleared)).checkiner.retries == 4


def test_global_settings_legacy_alias_priority():
    raw = 'time = "08:00"\nretries = 2\n' + BASE
    view = editor_view(raw, {"module": "checkiner_global"})
    assert field(view, "time_range")["value"] == "08:00"
    updated = apply_editor(raw, {"module": "checkiner_global",
                                 "updates": {"time_range": "09:00", "retries": "0"}})
    values = parse(updated)
    assert "time" not in values and "retries" not in values
    assert Config.model_validate(values).checkiner.time_range == "09:00"
    assert Config.model_validate(values).checkiner.retries == 0


@pytest.mark.parametrize("updates", [
    {"timeout": "0"}, {"concurrency": "0"}, {"random_start": "-1"},
    {"retries": "-1"}, {"interval_days": "0"}, {"time_range": "bad"},
    {"bibi": "not allowed"},
])
def test_global_checkin_rejects_invalid_values(updates):
    with pytest.raises(ValueError):
        apply_editor(BASE, {"module": "checkiner_global", "updates": updates})


@pytest.mark.parametrize("site", ["bibi", "templ_a<OldBot>"])
def test_bot_username_roundtrip(site):
    request = target("checkiner", site)
    assert field(editor_view(BASE, request), "bot_username")["kind"] == "bot"
    updated = apply_editor(BASE, {**request, "updates": {"bot_username": "@NewCheckinBot"}})
    assert parse(updated)["checkiner"][site]["bot_username"] == "NewCheckinBot"
    assert field(editor_view(updated, request), "bot_username")["value"] == "NewCheckinBot"
    cleared = apply_editor(updated, {**request, "updates": {"bot_username": ""}})
    assert "bot_username" not in parse(cleared)["checkiner"][site]
    with pytest.raises(ValueError):
        apply_editor(BASE, {**request, "updates": {"bot_username": "bad bot name"}})


@pytest.mark.parametrize("module", ["emby", "subsonic"])
@pytest.mark.parametrize("representation", ["missing", "empty", "inline", "aot", "legacy"])
def test_media_add_remove_readd_roundtrip(module, representation):
    # This is the exact sequence which failed after the Docker worker restart.
    account = 'url = "https://example.org", username = "old", password = "old-secret"'
    sections = {
        "missing": "",
        "empty": f"[{module}]\naccount = [] # keep array comment\n",
        "inline": f"[{module}]\naccount = [{{{account}}}] # keep array comment\n",
        "aot": f"[[{module}.account]]\n" + account.replace(", ", "\n") + "\n",
        "legacy": f"[[{module}]]\n" + account.replace(", ", "\n") + "\n",
    }
    raw = "# keep root comment\n[checkiner]\nretries = 2\n\n" + sections[representation]
    existing = 1 if representation in ("inline", "aot", "legacy") else 0
    add = {"module": module, "operation": "add", "name": "new",
           "url": "https://example.net", "username": "new", "password": "secret",
           "interval_days": "10", "time_range": "23:59"}
    def rows(text):
        cfg = Config.model_validate(tomllib.loads(text))
        return getattr(cfg, module).account or []

    added = apply_media_account_edit(raw, add)
    assert len(rows(added)) == existing + 1
    assert rows(added)[-1].username == "new"
    assert "# keep root comment" in added
    if representation in ("empty", "inline"):
        assert "# keep array comment" in added
    if existing:
        assert rows(added)[0].username == "old"
    # The scoped editor also needs to work on an inline-table account.
    edited = apply_editor(added, {"module": module, "index": existing,
                                 "updates": {"username": "updated"}})
    assert rows(edited)[-1].username == "updated"
    assert rows(edited)[-1].password == "secret"
    for _ in range(existing + 1):
        edited = apply_media_account_edit(edited, {"module": module, "operation": "remove", "index": 0})
    assert not rows(edited)
    readded = apply_media_account_edit(edited, add)
    assert len(rows(readded)) == 1
    assert rows(readded)[0].username == "new"
    assert tomllib.loads(readded)["checkiner"] == {"retries": 2}


def test_media_invalid_add_does_not_produce_config():
    with pytest.raises(ValueError):
        apply_media_account_edit("[emby]\naccount=[]\n", {
            "module": "emby", "operation": "add", "url": "https://example.org",
            "username": "test", "password": "test", "interval_days": "0",
        })
