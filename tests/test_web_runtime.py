import pytest

from embykeeper.schema import Config
from embykeeper.web_runtime import module_summary, validate_hot_change, validate_interval, validate_time_range, RESTART_REQUIRED


def config(site_names=None, monitor=False):
    account = {"phone": "+10000000000", "monitor": monitor, "api_hash": "SECRET_TOKEN"}
    if site_names is not None:
        account["site"] = {"checkiner": site_names}
    return Config.model_validate({"telegram": {"account": [account]},
        "emby": {"account": [{"url": "https://example.org", "username": "secret-user",
                              "password": "secret-password", "name": "test"}]}})


def test_checkin_only_change_is_hot_reloadable():
    validate_hot_change(config(), config(["bibi"]))
    validate_hot_change(config(["bibi"]), config([]))


def test_non_checkin_change_requires_restart():
    with pytest.raises(ValueError, match=RESTART_REQUIRED):
        validate_hot_change(config(["bibi"]), config(["bibi"], monitor=True))


def test_summary_does_not_return_credentials():
    import json
    summary = module_summary(config())
    raw = json.dumps(summary)
    assert "SECRET_TOKEN" not in raw
    assert "secret-user" not in raw
    assert "secret-password" not in raw
    assert "+10000000000" not in raw
    assert summary["emby"][0]["host"] == "example.org"
    assert summary["telegram"][0]["features"]["checkiner"]["enabled"]


def test_schedule_validation():
    for value in ["", "1", "<7,12>"]:
        validate_interval(value)
    for value in ["0", "<9,2>", "bad"]:
        with pytest.raises(ValueError):
            validate_interval(value)
    for value in ["", "12:00", "<11:00AM,11:00PM>"]:
        validate_time_range(value)
    with pytest.raises(ValueError):
        validate_time_range("not-a-time")


def test_emby_and_notifier_changes_are_hot_reloadable():
    old, new = config(), config()
    new.emby.account[0].name = "changed"
    new.notifier.enabled = True
    validate_hot_change(old, new)
    new.subsonic.concurrency = 3
    with pytest.raises(ValueError, match=RESTART_REQUIRED):
        validate_hot_change(old, new)
