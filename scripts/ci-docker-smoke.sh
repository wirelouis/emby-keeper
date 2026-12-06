#!/usr/bin/env bash
# Exercise the exact image built for this release. No external Telegram login.
set -euo pipefail
image="${1:?image required}"
: "${SMOKE_WEBPASS:?test password required}"
data="$(mktemp -d)"
cleanup() {
  docker logs ek-smoke || true
  docker rm -f ek-smoke || true
  sudo rm -rf -- "$data"
}
trap cleanup EXIT
cat > "$data/config.toml" <<'EOF'
[checkiner]
interval_days = "1"
random_start = 0
[[telegram.account]]
phone = "+10000000000"
[telegram.account.site]
checkiner = []
EOF
docker run --rm "$image" --version
# Import native OCR libraries on the release architecture, rather than merely
# trusting dependency resolution. The existing app still uses the full stack.
docker run --rm --entrypoint python "$image" -c 'import ddddocr, cv2, numpy, onnxruntime; print("Native OCR imports passed")'
docker run -d --name ek-smoke -p 127.0.0.1:18180:1818 -e EK_WEBPASS="$SMOKE_WEBPASS" -v "$data:/app" "$image" -c -e
python tests/docker_smoke.py http://127.0.0.1:18180 "$data/smoke-snapshot.json"
docker restart ek-smoke
python tests/docker_smoke.py http://127.0.0.1:18180 "$data/smoke-snapshot.json" --after-restart
if [[ "${RUN_BROWSER:-0}" == 1 ]]; then
  python tests/browser_smoke.py http://127.0.0.1:18180
fi
