"""Offline release-contract checks: syntax, stage isolation and safe promotion."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_native_build_and_publish_contract():
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    assert workflow["on"]["push"]["branches"] == ["main"]
    assert "pull_request" in workflow["on"]
    jobs = workflow["jobs"]
    build = jobs["build-and-test"]
    assert "refs/heads/main" in build["if"] and "pull_request" in build["if"]
    assert build["needs"] == "test"
    assert build["strategy"]["matrix"]["include"] == [
        {"arch": "amd64", "runner": "ubuntu-24.04"},
        {"arch": "arm64", "runner": "ubuntu-24.04-arm"},
    ]
    steps = build["steps"]
    action = next(s for s in steps if s.get("id") == "build")
    assert "push-by-digest=true" in action["with"]["outputs"]
    assert "buildcache-${{ matrix.arch }}" in action["with"]["cache-from"]
    assert "buildcache-${{ matrix.arch }}" in action["with"]["cache-to"]
    names = [s.get("name") for s in steps]
    assert names.index("Test actual candidate") < names.index("Record tested digest")
    assert jobs["publish"]["needs"] == ["test", "build-and-test"]
    assert all("build-push-action" not in s.get("uses", "") for s in jobs["publish"]["steps"])
    assert not any("setup-qemu" in s.get("uses", "") for s in steps)


def test_dependency_layer_is_independent_of_application():
    dockerfile = (ROOT / "Dockerfile").read_text()
    deps, rest = dockerfile.split("FROM dependencies AS app-wheel", 1)
    assert "COPY requirements.txt ." in deps
    assert "pip install --no-cache-dir -r requirements.txt" in deps
    assert "COPY . ." not in dockerfile
    assert "COPY embykeeper/" not in deps
    assert "COPY --from=dependencies /opt/venv /opt/venv" in rest
    assert "pip install --no-index --no-deps" in rest
    assert "pip check" in rest


def test_release_shell_scripts_are_valid():
    for name in ("ci-docker-smoke.sh", "publish-docker-manifest.sh"):
        subprocess.run(["bash", "-n", str(ROOT / "scripts" / name)], check=True)


@pytest.mark.skipif(os.name != "posix" or not shutil.which("jq") or not shutil.which("bash"), reason="Linux release tools required")
@pytest.mark.parametrize("scenario", ["valid", "wrong-platform", "stale-main", "missing-digest"])
def test_manifest_gate(tmp_path, scenario):
    """Exercise promotion against stubbed Docker and GitHub commands."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    digests = tmp_path / "digests"
    digests.mkdir()
    sha = "a" * 40
    amd = "sha256:" + "1" * 64
    arm = "sha256:" + "2" * 64
    (digests / "amd64").write_text(amd + "\n")
    if scenario != "missing-digest":
        (digests / "arm64").write_text(arm + "\n")
    calls = tmp_path / "calls.jsonl"
    summary = tmp_path / "summary.md"
    env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
           "GITHUB_REPOSITORY": "example/test", "GITHUB_STEP_SUMMARY": str(summary),
           "TEST_SHA": sha, "TEST_AMD": amd, "TEST_ARM": arm,
           "TEST_SCENARIO": scenario, "TEST_CALLS": str(calls)}
    stub = bin_dir / "docker"
    stub.write_text("#!" + sys.executable + "\n" + """
import json
import os
import sys
args = sys.argv[1:]
with open(os.environ["TEST_CALLS"], "a") as f:
    f.write(json.dumps(args) + "\\n")
amd, arm = os.environ["TEST_AMD"], os.environ["TEST_ARM"]
scenario = os.environ["TEST_SCENARIO"]
if "inspect" in args and "--raw" in args:
    ref = args[-1]
    if ref.endswith("@" + amd) or ref.endswith("@" + arm):
        print(json.dumps({"schemaVersion": 2, "config": {}}))
    else:
        print(json.dumps({"manifests": [
            {"platform": {"os": "linux", "architecture": "amd64"}, "digest": amd},
            {"platform": {"os": "linux", "architecture": "arm64"}, "digest": amd if scenario == "wrong-platform" else arm},
        ]}))
""")
    stub.chmod(0o755)
    gh = bin_dir / "gh"
    gh.write_text('#!/bin/sh\nif [ "$TEST_SCENARIO" = stale-main ]; then printf "%040d\\n" 0; else echo "$TEST_SHA"; fi\n')
    gh.chmod(0o755)
    git = bin_dir / "git"
    git.write_text('#!/bin/sh\nif [ "$1" = fetch ]; then exit 0; else exit 1; fi\n')
    git.chmod(0o755)
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/publish-docker-manifest.sh"), "ghcr.io/example/test", sha, str(digests)],
        env=env, capture_output=True, text=True,
    )
    records = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    promotions = [args for args in records if "create" in args and "ghcr.io/example/test:latest" in args]
    if scenario == "valid":
        assert result.returncode == 0, result.stderr
        assert len(promotions) == 1
        assert "verified by digest" in summary.read_text()
    else:
        assert result.returncode != 0
        assert not promotions
