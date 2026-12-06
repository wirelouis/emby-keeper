"""Exercise the real adapter import in a clean subprocess, without Telegram login."""
import json
import subprocess
import sys


def selection(names, site, enabled):
    result = subprocess.run(
        [sys.executable, "-m", "embykeeper.telegram.checkin_selection"],
        input=json.dumps({"names": names, "site": site, "enabled": enabled}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_real_adapter_add_and_remove():
    assert selection([], "bibi", True) == {"selected": ["bibi"]}
    assert selection(["bibi"], "cc", True) == {"selected": ["bibi", "cc"]}
    assert selection(["bibi", "cc"], "cc", False) == {"selected": ["bibi"]}


def test_invalid_adapter_does_not_resolve():
    assert "error" in selection(["bibi"], "no_such_site_123456", True)


def test_bulk_selection_is_atomic():
    result = subprocess.run(
        [sys.executable, "-m", "embykeeper.telegram.checkin_selection"],
        input=json.dumps({"names": ["bibi"], "changes": [
            {"site": "bibi", "enabled": False},
            {"site": "cc", "enabled": True},
        ]}),
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"selected": ["cc"]}
