#!/usr/bin/env bash
set -euo pipefail

: "${TAG_NAME:?TAG_NAME must be set}"

# PRERELEASE carries GitHub's release.prerelease flag. Beta tags
# (vMAJOR.MINOR.PATCHbN) are valid only for prerelease releases; stable
# tags keep their existing behavior on every release.
beta_tag='^v[0-9]+\.[0-9]+\.[0-9]+b[0-9]+$'
stable_tag='^v[0-9]+\.[0-9]+\.[0-9]+$'

if [[ "$TAG_NAME" =~ $beta_tag && "${PRERELEASE:-}" != "true" ]]; then
  printf 'Release tag %q is a beta tag, but the release is not marked as a prerelease.\n' "$TAG_NAME" >&2
  exit 1
fi

if [[ ! "$TAG_NAME" =~ $stable_tag && ! "$TAG_NAME" =~ $beta_tag ]]; then
  printf 'Release tag %q is not a canonical lowercase tag in vMAJOR.MINOR.PATCH or vMAJOR.MINOR.PATCHbN form.\n' "$TAG_NAME" >&2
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
