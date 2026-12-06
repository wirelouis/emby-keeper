"""Exercise the release gate without Docker, a registry, or GitHub credentials."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


pytestmark = pytest.mark.skipif(
    not shutil.which("bash") or not shutil.which("jq"),
    reason="Bash and jq required for the Docker release script",
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "publish-docker-manifest.sh"
IMAGE = "ghcr.io/example/test"
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64
AMD = "sha256:" + "c" * 64
ARM = "sha256:" + "d" * 64
ATTEST = "sha256:" + "e" * 64


def descriptor(os_name, arch, digest):
    return {"platform": {"os": os_name, "architecture": arch}, "digest": digest}


@pytest.mark.parametrize("case", ["index", "bare", "wrong-platform", "extra-platform", "missing-digest", "wrong-digest"])
def test_promote_only_verified_amd64(tmp_path, case):
    tools = tmp_path / "bin"
    tools.mkdir()

    def executable(name, content):
        path = tools / name
        path.write_text(content)
        path.chmod(0o755)

    executable("gh", "#!/usr/bin/env bash\nprintf '%s\\n' \"$MOCK_SHA\"\n")
    executable("docker", "#!" + sys.executable + "\n" + """
import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["MOCK_CALLS"], "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] != ["buildx", "imagetools"]:
    sys.exit(1)
if args[2:4] == ["inspect", "--raw"]:
    if args[4] == os.environ["MOCK_IMAGE"] + "@" + os.environ["MOCK_DIGEST"]:
        print(os.environ["MOCK_CANDIDATE"])
    else:
        print(os.environ["MOCK_PROMOTED"])
elif args[2] not in ("create", "inspect"):
    sys.exit(1)
""")
    candidate = {"manifests": [descriptor("linux", "amd64", AMD),
                               descriptor("unknown", "unknown", ATTEST)]}
    promoted = candidate
    if case == "bare":
        candidate = {"schemaVersion": 2, "config": {"digest": AMD}}
        promoted = {"manifests": [descriptor("linux", "amd64", DIGEST)]}
    elif case == "wrong-platform":
        candidate = promoted = {"manifests": [descriptor("linux", "arm64", ARM)]}
    elif case == "extra-platform":
        promoted = {"manifests": [*candidate["manifests"], descriptor("linux", "arm64", ARM)]}
    elif case == "wrong-digest":
        promoted = {"manifests": [descriptor("linux", "amd64", ARM)]}
    digests = tmp_path / "digests"
    digests.mkdir()
    if case != "missing-digest":
        (digests / "amd64").write_text(DIGEST + "\n")
    summary = tmp_path / "summary"
    calls = tmp_path / "calls"
    env = {
        **os.environ,
        "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        "GITHUB_REPOSITORY": "example/test",
        "GITHUB_STEP_SUMMARY": str(summary),
        "MOCK_SHA": SHA,
        "MOCK_IMAGE": IMAGE,
        "MOCK_DIGEST": DIGEST,
        "MOCK_CANDIDATE": json.dumps(candidate),
        "MOCK_PROMOTED": json.dumps(promoted),
        "MOCK_CALLS": str(calls),
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), IMAGE, SHA, str(digests)],
        env=env, text=True, capture_output=True,
    )
    operations = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    latest = [op for op in operations if op[2] == "create" and IMAGE + ":latest" in op]
    if case in ("index", "bare"):
        assert result.returncode == 0, result.stderr
        assert len(latest) == 1
        assert latest[0][-1] == IMAGE + ":sha-" + SHA
        assert "AMD64 verified by digest" in summary.read_text()
        assert any(op[2] == "create" and op[-1] == IMAGE + "@" + DIGEST for op in operations)
    else:
        assert result.returncode != 0
        assert not latest
