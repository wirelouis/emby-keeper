"""Offline release-contract checks: syntax, stage isolation and safe promotion."""
from pathlib import Path
import subprocess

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
