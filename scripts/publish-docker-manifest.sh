#!/usr/bin/env bash
# Promote the already-tested immutable manifests. No build occurs here.
set -euo pipefail
image="${1:?image required}"
sha="${2:?commit required}"
dir="${3:?tested digest directory required}"
[[ "$sha" =~ ^[a-f0-9]{40}$ ]]
amd64="$(cat "$dir/amd64")"
arm64="$(cat "$dir/arm64")"
[[ "$amd64" =~ ^sha256:[a-f0-9]{64}$ && "$arm64" =~ ^sha256:[a-f0-9]{64}$ ]]
[[ "$amd64" != "$arm64" ]]
ensure_current_main() {
  local current
  current="$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq '.object.sha')"
  if [[ "$current" != "$sha" ]]; then
    # A docs-only commit deliberately does not start an image workflow.
    # Permit it only when all release-relevant tracked files are identical.
    git fetch --no-tags --depth=1 origin "$current"
    if ! git diff --quiet "$sha" "$current" -- . ':(exclude)docs/**' ':(exclude).github/workflows/docs.yml'; then
      echo "Main advanced to $current; refusing to replace latest with superseded commit $sha." >&2
      exit 1
    fi
  fi
}
# A BuildKit candidate may be a manifest or a single-platform OCI index with
# attestations. Extract its real platform manifest digest for verification.
platform_digest() {
  local arch="$1" digest="$2" raw
  raw="$(docker buildx imagetools inspect --raw "$image@$digest")"
  if jq -e '.manifests | type == "array"' <<<"$raw" >/dev/null; then
    jq -er --arg arch "$arch" '
      [.manifests[] | select(.platform.os == "linux" and .platform.architecture == $arch) | .digest]
      | if length == 1 then .[0] else error("unexpected candidate platforms") end
    ' <<<"$raw"
  else
    printf '%s\n' "$digest"
  fi
}
ensure_current_main
amd_manifest="$(platform_digest amd64 "$amd64")"
arm_manifest="$(platform_digest arm64 "$arm64")"
sha_tag="$image:sha-$sha"
docker buildx imagetools create --tag "$sha_tag" "$image@$amd64" "$image@$arm64"
raw="$(docker buildx imagetools inspect --raw "$sha_tag")"
jq -e --arg amd "$amd_manifest" --arg arm "$arm_manifest" '
  [.manifests[] | select(.platform.os == "linux") | {arch: .platform.architecture, digest: .digest}]
  | sort_by(.arch) == [{"arch":"amd64","digest":$amd},{"arch":"arm64","digest":$arm}]
' <<<"$raw"
# The versioned index is valid. Only now update the user-facing latest tag.
ensure_current_main
docker buildx imagetools create --tag "$image:latest" "$sha_tag"
latest="$(docker buildx imagetools inspect --raw "$image:latest")"
[[ "$latest" == "$raw" ]]
docker buildx imagetools inspect "$image:latest"
printf '### Published\n\n- `%s:latest`\n- `%s`\n- AMD64 and ARM64 verified by digest; no rebuild\n' "$image" "$sha_tag" >> "$GITHUB_STEP_SUMMARY"
