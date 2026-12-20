#!/usr/bin/env bash
set -euo pipefail

: "${TAG_NAME:?TAG_NAME must be set}"

python3 "$(dirname "$0")/release_version.py" -- "$TAG_NAME"

if [[ "$TAG_NAME" == *b* && "${PRERELEASE:-}" != "true" ]]; then
  printf 'Release tag %q is a beta tag, but the release is not marked as a prerelease.\n' "$TAG_NAME" >&2
  exit 1
fi

git fetch --no-tags origin main

tag_commit=$(git rev-parse "refs/tags/$TAG_NAME^{}")
main_commit=$(git rev-parse FETCH_HEAD)

if [[ "$tag_commit" != "$main_commit" ]]; then
  printf 'Release tag %s (%s) does not point to origin/main (%s).\n' "$TAG_NAME" "$tag_commit" "$main_commit" >&2
  exit 1
fi

{
  printf 'tag=%s\n' "$TAG_NAME"
  printf 'version=%s\n' "${TAG_NAME#v}"
} >> "$GITHUB_OUTPUT"
