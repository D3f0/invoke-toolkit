---
name: release-invoke-toolkit
description: >
  Create a new release for invoke-toolkit by comparing the latest PyPI version against
  main, proposing a calendar version, and creating a GitHub Release (CI handles the wheel
  build and PyPI publish automatically). Use when the user says "cut a release",
  "ship a new version", "create release", "bump and release", "what's unreleased",
  "release patch/minor/major", or anything that implies tagging + publishing the package.
allowed-tools: Bash(git *) Bash(gh *) Bash(curl *) Bash(python *)
---

# invoke-toolkit Release Workflow

## When to use

- User asks to "cut a release", "ship a new version", "create a release", "bump the version"
- User asks "what's unreleased?" or "what's changed since last release?"
- User wants to tag + publish a new version of `invoke-toolkit` to PyPI and GitHub

## When NOT to use

- The user only wants to build the package locally (use `inv build` instead)
- The user wants to publish to PyPI directly without creating a GitHub Release
- The repository is not `D3f0/invoke-toolkit` / `work.github.com:D3f0/invoke-toolkit`

---

## How releases work

For a manual release, publish a GitHub Release at the tip of `main`. The package checks, build and upload are automated:

```
gh release create v<next>        ← you do this
        │
        └─► publish-releases.yaml fires (on: release published)
                ├─ Runs the nox test suite (the publish job waits for it)
                └─ Builds wheel (hatchling + uv-dynamic-versioning)
                        └─► Publishes to PyPI via OIDC trusted publishing
```

The test suite builds the tagged checkout's own wheel and runs the generated-script
checks against it, so releasing does not require the new version to exist on PyPI
first.

For automatic releases, see the [contributor guide](../../../CONTRIBUTING.md).
A release keyword requests a calendar release; it does not select a version bump.

**No wheel upload is needed** — CI builds and publishes the wheel after the release is
created. Do not pass local `.whl` files to `gh release create`.

---

## Workflow

### 1. Check the current published version (PyPI)

Fetch the latest version published to PyPI:

```bash
curl -s https://pypi.org/pypi/invoke-toolkit/json | python -c \
  "import sys, json; d=json.load(sys.stdin); print(d['info']['version'])"
```

Save this as `PYPI_VERSION` (e.g. `2026.12.20`).

### 2. Find the matching git tag

```bash
git fetch --tags
git tag --sort=-version:refname | head -5
```

Use the tag for the latest published stable version as `CURRENT_TAG`, and
compare it with the latest stable GitHub Release. If they diverge, investigate
before proposing another release. A beta tag is not a stable release.

### 3. Compare tag..HEAD (unreleased commits)

```bash
git log <CURRENT_TAG>..HEAD --oneline
```

Display this list to the user. If there are **no commits**, tell the user there is
nothing to release and stop.

### 4. Propose the next version

Since `v2026.12.20`, use the release date in `vYYYY.M.D` form, with no
leading zeros in the month or day. Run `python3 scripts/release_version.py`
to print today's package version in UTC, matching the automatic workflow.
Conventional commit prefixes describe changes; they do not determine the tag.

Present the proposed tag and unreleased commit list to the user. **Wait for
explicit user confirmation before proceeding.** If the date's tag already
exists, stop without creating a release or choosing another version.

### 5. Pre-flight safety checks

Before tagging, verify:

```bash
# Must be on the current tip of origin/main
git fetch --no-tags origin main
git rev-parse HEAD FETCH_HEAD

# Working tree must be clean
git status --porcelain

# Tag must be a canonical date and must not already exist
python3 scripts/release_version.py "v<NEXT>"
git tag -l "v<NEXT>"
git ls-remote --tags origin "refs/tags/v<NEXT>"
```

- If `HEAD` and the fetched `main` differ, stop; the publish workflow requires the tag at the tip of `main`.
- If the working tree is dirty, stop and tell the user to commit or stash changes first.
- If the tag or a GitHub Release (including a draft) already exists, stop without overwriting it.

### 6. Create the GitHub Release (with --generate-notes)

```bash
gh release create v<NEXT> \
  --target main \
  --title "v<NEXT>" \
  --generate-notes \
  --draft
```

Use `--draft` first so the release body can be reviewed and enhanced before
it goes live (which would immediately trigger the publish CI).

Capture the auto-generated notes body:

```bash
gh release view v<NEXT> --json body --jq '.body'
```

### 7. Enhance the release notes with an AI summary

Read the auto-generated "What's Changed" notes, then prepend an AI-written
introduction paragraph that covers:

- The **overall intent** of this release (what problem it solves or what area it improves)
- Any **new user-facing functionality** (new tasks, new APIs, new CLI flags)
- Any **notable fixes** that users should be aware of

Format for the enhanced body:
```markdown
<AI-written intro paragraph here>

## What's Changed
<auto-generated PR list from --generate-notes>

**Full Changelog**: <auto-generated link>
```

Apply the enhanced notes:

```bash
gh release edit v<NEXT> --notes "<enhanced body>"
```

### 8. Publish the release (triggers CI)

Once the notes look good, publish the draft release:

```bash
gh release edit v<NEXT> --draft=false
```

This immediately triggers `publish-releases.yaml`.

### 9. Monitor CI and announce

```bash
# Watch for the publish workflow run
gh run list --workflow publish-releases.yaml --limit 3

# Wait for it to complete (optional; will stream output)
gh run watch
```

Once the workflow succeeds, confirm publication:

```bash
curl -s https://pypi.org/pypi/invoke-toolkit/json | python -c \
  "import sys, json; d=json.load(sys.stdin); print(d['info']['version'])"
```

Report back to the user:
- ✅ GitHub Release URL: `https://github.com/D3f0/invoke-toolkit/releases/tag/v<NEXT>`
- ✅ PyPI URL: `https://pypi.org/project/invoke-toolkit/<NEXT>/`

---

## Beta releases

For an explicitly requested beta, append a lowercase `bN` to the calendar tag
(for example, `v2027.1.5b1`) at the current tip of `main`. In step 6, create
the draft with `--prerelease` so the publish workflow accepts the beta tag:

```bash
gh release create v2027.1.5b1 --target main --prerelease --generate-notes --draft
```

Follow the same notes review and publish steps. Verify the beta on its
version-specific PyPI page; the default install still selects a stable release.
To opt in to prereleases, run `pip install --pre invoke-toolkit`.

---

## Safeguards

| Situation | Action |
|-----------|--------|
| No commits since last tag | Stop. Tell user there is nothing to release. |
| Dirty working tree | Stop. Ask user to commit or stash first. |
| Tag already exists locally or remotely | Stop. Do not proceed — never force-push or delete a release tag. |
| Not at the tip of `main` | Stop; the publish workflow rejects this tag. |
| PyPI version > latest git tag | Investigate — this should not happen. Report to user. |
| CI publish run fails | Do NOT retry manually. Check the run logs via `gh run view <run-id>`. |

---

## Rollback / Undo

If the release was created by mistake **before** the CI publish run completes:

```bash
# Delete the GitHub Release (this does NOT push to PyPI yet if CI hasn't finished)
gh release delete v<NEXT> --yes

# Delete the git tag locally and remotely
git tag -d v<NEXT>
git push origin --delete v<NEXT>
```

**Once a version has been published to PyPI it cannot be fully undone.** PyPI allows
yanking a release (`pip install` will skip it by default) but the files remain:

```bash
# Yank from PyPI (requires PyPI API token / trusted publishing environment)
# This is a last resort — contact the maintainer to yank via the PyPI UI.
```

If only the release notes need fixing after publish:

```bash
gh release edit v<NEXT> --notes "<corrected body>"
```
