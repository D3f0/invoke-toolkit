# Changelog

All notable changes to this project will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
Since `v2026.12.20`, releases use calendar versioning (`YYYY.M.D`, with no
leading zeros in the month or day). Older releases retain their original versions.

---

## Unreleased

### Added

- A scheduled documentation refresh workflow that reports stale guide text every
  Monday, rolls shipped changelog entries under their release heading in its own
  runner, and proves the rolled tree builds and spells. It writes nothing to the
  repository and opens no pull request.

### Changed

- Cache plain task-name completion in newly generated Bash, Zsh and Fish
  scripts. Flags and values continue to use the live completer.
- `Context.run`, `Context.run_async` and the module-level `run()` type their
  keyword arguments as `Unpack[RunKwargs]`, so editors complete the runner
  options and type checkers validate their values. `RunKwargs` is importable
  from `invoke_toolkit`; `ContextRunProtocol` remains the documented list, now
  describing `asynchronous`, `disown` and `dry` and typing `hide` with the
  stream selectors it always accepted.
- Guides, the `--skill` card and the task-authoring skill route shell calls
  through `ctx.run` rather than `subprocess`, and document how to read its
  keyword arguments offline with `python -m pydoc invoke_toolkit.context.types`
  or `typing.get_type_hints(..., include_extras=True)`.

### Fixed

- Show task and flag descriptions in newly generated Fish completions. Fish
  uses live completion for descriptions; Bash and Zsh still cache plain names.
- Show each plugin's bracketed collection entry point names in
  `intk -x plugin.list`; the Rich console read `[name]` as style markup and
  silently dropped them from the listing line.

## 2026.12.20

### Added

- `--skill` prints a compact agent guide for tool installs and PEP 723 scripts
  without loading task collections.
- Typed task `Field(default=...)` and `Field(default_factory=...)` values,
  including context-aware defaults and batched URI scheme resolution through
  the `invoke_toolkit.field_resolver` entry-point group.
- Resolver-only package scaffolding via
  `intk -x create.package --provider <scheme>`.
- `completion.disable_plugins: true` and `INVOKE_COMPLETION_DISABLE_PLUGINS=1`
  to omit installed entry-point plugins from shell completion without changing
  normal task discovery or execution.
- `--list-changed` to list new or updated task definitions compared with Git
  `HEAD`, including PEP 723 scripts; Rich highlights changes in normal flat and
  nested listings while keeping JSON output machine-readable.
- A Zensical documentation site for humans and AI agents, with a central PEP 723
  workflow, source-aligned library guides, CLI/API reference, and a complete
  merged-PR improvement index. GitHub Actions validates pull requests and
  deploys successful main builds to GitHub Pages after repository enablement.
- A prominent human autocompletion workflow and terminal-demo recording guide,
  recommending asciinema/browser playback with agg and VHS alternatives.


### Changed

- Require Python 3.11 or newer; Python 3.10 is no longer supported.
- Replace the obsolete documentation generator and watcher tasks with
  `docs-build` and `docs-preview`; refresh README highlights and contributor
  instructions.
- Separate CI runner and test dependencies from developer and documentation
  tooling; GitHub Actions installs only Nox, and each Python session installs
  the dedicated test group using the committed lockfile.

### Fixed

- Warn from `intk -x plugin.list` when an installed collection plugin has no
  matching requirement in the uv tool receipt, and report unknown source state
  when the receipt cannot be read. `uv tool upgrade invoke-toolkit` reinstalls
  only receipt requirements, so plugins installed outside
  `plugin.add`/`plugin.link` can be removed unless their trusted sources are
  redeclared before the upgrade.
- Correct the four `pydoc` commands in the task-authoring skill.
- Make `intk -x config.show --configs` accept dot-notated paths such as
  `run.echo` in addition to whole sections; each selected path keys its own
  value in the output, and unknown selections are still skipped silently
  ([#86](https://github.com/D3f0/invoke-toolkit/issues/86)).
- Declare the complete package-root public API in `__all__`, so Pyright and
  basedpyright accept documented imports such as `task`, `Context` and
  `Collection`. Preserve intentional Invoke re-exports and exclude incidental
  dependencies from wildcard imports; check consumer typing in CI
  ([#157](https://github.com/D3f0/invoke-toolkit/issues/157)).
- Make `intk -x plugin.link PATH` replace an existing static or editable
  requirement for the same local checkout instead of appending a second one;
  previously `plugin.add PATH` followed by `plugin.link PATH` left both in the
  uv receipt and broke `uv tool upgrade invoke-toolkit` with "conflicting
  URLs". Re-linking also repairs receipts already in that state
  ([#159](https://github.com/D3f0/invoke-toolkit/issues/159)).
- Preserve carriage-return bytes when forwarding terminal input to interactive
  subprocesses launched with `pty=True`, so Enter behaves like direct execution.
- Avoid importing Copier and its dependency tree while completing built-in
  `-x` tasks; Copier now loads only when `create.package` executes.

### Security

- Redact environment secrets across subprocess output chunk boundaries and
  flushes, including verbose status capture and Invoke background runs. Drain
  pending nonsecret output after all writers stop, serialize shared stdin-echo
  output, and remove plaintext secret-map debug logging
  ([#154](https://github.com/D3f0/invoke-toolkit/issues/154)).
- Authenticate task and completion cache values with a private, machine-local
  HMAC-SHA256 key before unpickling. Reject unsigned legacy values, serialized
  keys, file-backed entries and tampered payloads; preserve Python-object
  results and recompute cache misses. Disable caching if key storage is unsafe.
  This mitigates DiskCache's unpatched GHSA-w8v5-vhqr-4h9v in toolkit cache readers.
- Include the cache authentication backend in source control and built packages;
  prevent the scratch-file ignore rule from omitting it in fresh checkouts.
- Require AnyIO >=4.14.2 for runtime TLS fixes. Update locked Black, FileLock,
  urllib3, uv and virtualenv to patched releases, with security version floors.
  The library, development and CI environments require Python 3.11 or newer.

### Breaking Changes

- **invoke 3.0.x compatibility** — minimum required invoke version bumped from
  `>=2.2.1` to `>=3.0.3`. invoke 3.0 introduced a backwards-incompatible
  change to `Call.make_context` (new required `core_parse_result` argument) and
  a new `Context.remainder` attribute. The following internal components were
  updated to match:

  - `ToolkitCall.make_context` now accepts `core_parse_result: ParseResult`
    and forwards `core_parse_result.remainder` into `ToolkitContext`.
  - `ToolkitContext.__init__` now accepts `remainder: str = ""` and passes it
    to `invoke.context.Context.__init__`, making `ctx.remainder` available
    inside tasks for wrapper-task patterns (e.g. `c.run(f"docker … {c.remainder}")`).
  - `ToolkitExecutor.__init__` now defaults `self.core` to `ParseResult()`
    instead of `None`, matching upstream `Executor` behaviour and ensuring
    `core_parse_result.remainder` is always safe to access.

### What invoke 3.0 brings

- `Context.remainder` — exposes the CLI parser's remainder string (text after
  a standalone `--`) directly on the context object, enabling elegant
  [wrapper tasks](https://docs.pyinvoke.org/en/latest/concepts/invoking-tasks.html#wrapper-tasks).
- `run()` return type — `Result` instead of `Optional[Result]`; `disown=True`
  now returns `Result(disowned=True)` instead of `None`.
- `Promise` is now a subclass of `Result` and gains a `__repr__`.

### References

- invoke 3.0.0 changelog: <https://www.pyinvoke.org/changelog.html#3-0-0-2026-04-05>
- Fabric reference fix: <https://github.com/fabric/fabric/commit/7fa309db9dd5dac69079c1fb83b6f579555f7d53>
