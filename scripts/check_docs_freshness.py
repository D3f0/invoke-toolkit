"""Report documentation drift and gate the one write the docs refresh may make.

The docs refresh workflow runs this module twice. Its read-only ``check`` job
calls ``report`` (drift never fails a run: the findings belong in the run summary
and the proposed pull request), composes the proposed pull request text with
``pr-text``, and refuses an unwanted write with ``gate-paths`` and ``gate-text``.
Its ``propose`` job repeats both gates on the patch it is about to push.

Standard library only, so the check job needs nothing beyond the locked
documentation group it already installs for the strict build.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import docs_refresh_common as common

PULL_REQUEST_TITLE = "docs: refresh indexes and metadata"
ALLOWED_WRITE_PATH = re.compile(r"(?:docs/.+|README\.md|CHANGELOG\.md)")
RELEASE_KEYWORD = re.compile(
    r"\[(?:release|bump)\s+(?:major|minor|patch)\]", re.IGNORECASE
)
PULL_REQUEST_LINK = re.compile(r"/pull/(\d+)")
COVERAGE_CLAIM = re.compile(r"covers \*\*(\d+) merged pull requests through #(\d+)\*\*")
PYTHON_FLOOR_CLAIM = re.compile(r'requires-python\s*=\s*"([^"]+)"')
EXTRA_CLAIM = re.compile(r"invoke-toolkit\[([^\]\n]+)\]")
PACKAGE_FLOOR_CLAIM = re.compile(r"invoke-toolkit>=([0-9][0-9A-Za-z.-]*)")
FLOOR = re.compile(r">=\s*([0-9]+(?:\.[0-9]+)*)")


@dataclass(frozen=True)
class MergedPull:
    number: int
    title: str


@dataclass
class Findings:
    """What the checks saw, kept apart so the report and the pull request share it."""

    facts: dict[str, str] = field(default_factory=dict)
    finding: list[str] = field(default_factory=list)


def read_text(path: Path) -> str:
    """Read one UTF-8 file, the encoding every page and snapshot uses."""
    return path.read_text(encoding="utf-8")


def load_merged_pulls(path: Path) -> list[MergedPull]:
    """Read a merged pull-request snapshot from ``gh api`` or a plain number list.

    Accepts the slurped array of API pages, one flat array of pull requests, or a
    plain list of numbers, so a saved snapshot can be replayed without the API.
    """
    loaded = json.loads(read_text(path))
    while isinstance(loaded, list) and loaded and isinstance(loaded[0], list):
        loaded = [item for page in loaded for item in page]
    pulls: list[MergedPull] = []
    for item in loaded:
        if isinstance(item, int):
            pulls.append(MergedPull(item, ""))
            continue
        if not isinstance(item, dict) or "number" not in item:
            raise common.RefreshError(f"{path} is not a pull-request snapshot")
        merged_at = item.get("merged_at")
        if "merged_at" in item and not merged_at:
            continue
        pulls.append(MergedPull(int(item["number"]), str(item.get("title", ""))))
    return pulls


def index_rows(text: str) -> list[int]:
    """The pull requests the improvements table links, in table order."""
    numbers: list[int] = []
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        match = PULL_REQUEST_LINK.search(line)
        if match:
            numbers.append(int(match.group(1)))
    return numbers


def line_of(text: str, position: int) -> int:
    """The 1-based line a match starts on, so a finding points at the page."""
    return text.count("\n", 0, position) + 1


def version_key(version: str) -> tuple[int, ...] | None:
    """A comparable numeric key for a dotted version, or None when it is not one."""
    parts = version.split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def check_improvement_index(
    root: Path, merged: list[MergedPull], findings: Findings
) -> None:
    """Compare the improvements table with the merged pull-request snapshot."""
    path = root / common.IMPROVEMENTS_INDEX
    if not path.is_file():
        findings.finding.append(
            f"Improvement index: {common.IMPROVEMENTS_INDEX} is missing."
        )
        return
    text = read_text(path)
    rows = index_rows(text)
    numbers = {pull.number for pull in merged}
    findings.facts["merged pull requests"] = str(len(numbers))
    findings.facts["improvement-index rows"] = str(len(rows))

    missing = sorted(numbers - set(rows), reverse=True)
    if missing:
        listed = ", ".join(f"#{number}" for number in missing)
        findings.finding.append(
            f"Improvement index: {len(missing)} merged pull request(s) have no row: {listed}."
        )
    extra = sorted(set(rows) - numbers, reverse=True)
    if extra:
        listed = ", ".join(f"#{number}" for number in extra)
        findings.finding.append(
            f"Improvement index: {len(extra)} row(s) name a pull request the snapshot "
            f"does not list as merged: {listed}."
        )
    repeated = sorted(
        (number for number, count in Counter(rows).items() if count > 1), reverse=True
    )
    if repeated:
        listed = ", ".join(f"#{number}" for number in repeated)
        findings.finding.append(
            f"Improvement index: {len(repeated)} pull request(s) have more than one row: {listed}."
        )
    claim = COVERAGE_CLAIM.search(text)
    newest = max(numbers, default=0)
    if claim and (int(claim.group(1)), int(claim.group(2))) != (len(numbers), newest):
        findings.finding.append(
            f"Improvement index: the page claims {claim.group(1)} merged pull requests "
            f"through #{claim.group(2)}, but the snapshot holds {len(numbers)} through "
            f"#{newest}."
        )


def check_changelog(root: Path, findings: Findings) -> None:
    """Compare the changelog with the changelog the latest stable tag published."""
    try:
        tags = common.release_tags(root)
    except common.RefreshError as error:
        findings.finding.append(f"Changelog: release tags could not be read: {error}")
        return
    stable = common.newest_stable(tags)
    if stable is None:
        findings.facts["latest stable release"] = "none yet"
        return
    findings.facts["latest stable release"] = stable.name

    changelog = root / common.CHANGELOG
    if not changelog.is_file():
        findings.finding.append(f"Changelog: {common.CHANGELOG} is missing.")
        return
    sections = common.split_sections(read_text(changelog))
    try:
        released_sections = common.split_sections(common.tag_changelog(root, stable))
    except common.RefreshError as error:
        findings.finding.append(
            f"Changelog: the changelog published in {stable.name} could not be read: {error}"
        )
        return

    if not (
        common.find_section(sections, stable.version)
        or common.find_section(sections, stable.name)
    ):
        findings.finding.append(
            f"Changelog: there is no '## {stable.version}' section for the latest "
            f"stable release {stable.name}."
        )
    try:
        released = common.parse_groups(common.unreleased_section(released_sections))[1]
        working = common.parse_groups(common.unreleased_section(sections))[1]
    except common.RefreshError as error:
        findings.finding.append(
            f"Changelog: the release sections could not be read: {error}"
        )
        return
    shipped = {entry.identity for group in released for entry in group.entries}
    stale = [
        entry.identity
        for group in working
        for entry in group.entries
        if entry.identity in shipped
    ]
    if stale:
        findings.finding.append(
            f"Changelog: {len(stale)} entr{'y' if len(stale) == 1 else 'ies'} released in "
            f"{stable.name} still sit under 'Unreleased'."
        )


def documentation_pages(root: Path) -> list[Path]:
    """Every Markdown page the checks read, in a stable order."""
    pages = sorted((root / "docs").rglob("*.md")) if (root / "docs").is_dir() else []
    readme = root / "README.md"
    return [*pages, readme] if readme.is_file() else pages


def check_extras_and_floors(root: Path, findings: Findings) -> None:
    """Compare documented extras and version floors with the project metadata."""
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return
    project = tomllib.loads(read_text(pyproject)).get("project", {})
    extras = set(project.get("optional-dependencies", {}))
    floor_match = FLOOR.search(str(project.get("requires-python", "")))
    project_floor = version_key(floor_match.group(1)) if floor_match else None
    try:
        stable = common.newest_stable(common.release_tags(root))
    except common.RefreshError:
        stable = None
    release_floor = version_key(stable.version) if stable else None

    for page in documentation_pages(root):
        text = read_text(page)
        relative = page.relative_to(root).as_posix()
        for match in PYTHON_FLOOR_CLAIM.finditer(text):
            claimed = FLOOR.search(match.group(1))
            if not claimed or project_floor is None:
                continue
            if version_key(claimed.group(1)) < project_floor:
                findings.finding.append(
                    f"Version floors: {relative}:{line_of(text, match.start())} requires "
                    f"Python {claimed.group(1)}, below the project's "
                    f"requires-python ({project.get('requires-python')})."
                )
        for match in EXTRA_CLAIM.finditer(text):
            unknown = sorted(
                name.strip()
                for name in match.group(1).split(",")
                if name.strip() and name.strip() not in extras
            )
            if unknown:
                findings.finding.append(
                    f"Extras: {relative}:{line_of(text, match.start())} names "
                    f"{', '.join(repr(name) for name in unknown)}, which pyproject.toml "
                    f"does not define."
                )
        for match in PACKAGE_FLOOR_CLAIM.finditer(text):
            claimed = version_key(match.group(1))
            if claimed and release_floor and claimed > release_floor:
                findings.finding.append(
                    f"Version floors: {relative}:{line_of(text, match.start())} asks for "
                    f"invoke-toolkit>={match.group(1)}, newer than the latest release "
                    f"{stable.name}."
                )


def build_report(root: Path, merged: list[MergedPull] | None) -> Findings:
    """Run every check and collect its facts and findings."""
    findings = Findings()
    findings.facts["checked revision"] = common.git(
        root, "rev-parse", "--short", "HEAD"
    ).strip()
    findings.facts["documentation pages"] = str(len(documentation_pages(root)))
    if merged is None:
        findings.facts["merged pull requests"] = "not read"
    else:
        check_improvement_index(root, merged, findings)
    check_changelog(root, findings)
    check_extras_and_floors(root, findings)
    return findings


def render_report(findings: Findings) -> str:
    """Render the Markdown report the run summary and the pull request carry."""
    lines = ["## Documentation freshness", ""]
    lines.extend(f"- {name}: {value}" for name, value in findings.facts.items())
    lines.extend(["", "### Findings", ""])
    if findings.finding:
        lines.extend(f"- {item}" for item in findings.finding)
    else:
        lines.append("- Nothing stale found by these checks.")
    return "\n".join(lines) + "\n"


def proposed_body(changed: list[str], findings: Findings) -> str:
    """The pull request text, built from paths and numbers only."""
    changed_block = "\n".join(f"- `{path}`" for path in changed) or "- (none)"
    report = render_report(findings).rstrip("\n")
    return (
        "This pull request was opened by the scheduled documentation refresh "
        "workflow from the repository's default branch. It rewrites the changelog "
        "to move entries already shipped in the latest stable release under their "
        "version heading.\n"
        "\n"
        "## Files this run changed\n"
        f"\n{changed_block}\n"
        "\n"
        "## Review\n"
        "\n"
        "A person decides whether to merge it; the workflow never merges, never "
        "pushes to the default branch and holds no site or package credential.\n"
        "\n"
        "<details><summary>Freshness report from this run</summary>\n"
        f"\n{report}\n"
        "\n"
        "</details>\n"
    )


def write_proposed_text(
    root: Path,
    merged: list[MergedPull] | None,
    changed: list[str],
    output: Path,
) -> None:
    """Write the title and body the write job will use for its pull request."""
    findings = build_report(root, merged)
    output.mkdir(parents=True, exist_ok=True)
    (output / "pr-title.txt").write_text(PULL_REQUEST_TITLE + "\n", encoding="utf-8")
    (output / "pr-body.md").write_text(
        proposed_body(changed, findings), encoding="utf-8"
    )


def offending_paths(paths: list[str]) -> list[str]:
    """Paths outside the three places the bot may write, relative ones only."""
    return [
        path
        for path in paths
        if not ALLOWED_WRITE_PATH.fullmatch(path)
        or path.startswith("/")
        or ".." in Path(path).parts
    ]


def release_keywords(title: str, body: str) -> list[str]:
    """Every release-on-merge keyword in the text, with where it sits."""
    found: list[str] = []
    for name, text in (("title", title), ("body", body)):
        for match in RELEASE_KEYWORD.finditer(text):
            found.append(
                f"{name} line {line_of(text, match.start())}: {match.group(0)}"
            )
    return found


def read_paths(source: list[str]) -> list[str]:
    """Read path lists from files, or from standard input for ``-``."""
    paths: list[str] = []
    for name in source:
        if name == "-":
            paths.extend(line.strip() for line in sys.stdin if line.strip())
            continue
        paths.extend(
            line.strip() for line in read_text(Path(name)).splitlines() if line.strip()
        )
    return paths


def command_report(arguments: argparse.Namespace) -> int:
    """Run the report subcommand; drift is printed and never fails the run."""
    root = Path(arguments.root)
    merged = (
        load_merged_pulls(Path(arguments.merged_prs)) if arguments.merged_prs else None
    )
    report = render_report(build_report(root, merged))
    sys.stdout.write(report)
    if arguments.summary:
        with Path(arguments.summary).open("a", encoding="utf-8") as summary:
            summary.write(report)
    return 0


def command_propose_text(arguments: argparse.Namespace) -> int:
    """Run the pr-text subcommand; write the title and body for the write job."""
    root = Path(arguments.root)
    merged = (
        load_merged_pulls(Path(arguments.merged_prs)) if arguments.merged_prs else None
    )
    changed = read_paths(arguments.changed_paths)
    write_proposed_text(root, merged, changed, Path(arguments.output_dir))
    return 0


def command_gate_paths(arguments: argparse.Namespace) -> int:
    """Run the gate-paths subcommand; exit 1 on any path outside the allowlist."""
    paths = read_paths(arguments.paths_from or [])
    refused = offending_paths(paths)
    if refused:
        print(
            "Refusing to write these paths; the docs refresh may change only "
            "docs/, README.md and CHANGELOG.md:",
            file=sys.stderr,
        )
        for path in refused:
            print(f"  {path}", file=sys.stderr)
        return 1
    print(
        f"The write stays inside docs/, README.md and CHANGELOG.md ({len(paths)} path(s))."
    )
    return 0


def command_gate_text(arguments: argparse.Namespace) -> int:
    """Run the gate-text subcommand; exit 1 on any release-on-merge keyword."""
    title = read_text(Path(arguments.title_file))
    body = read_text(Path(arguments.body_file))
    found = release_keywords(title, body)
    if found:
        print(
            "Refusing pull request text that would request a release on merge:",
            file=sys.stderr,
        )
        for item in found:
            print(f"  {item}", file=sys.stderr)
        return 1
    print("The pull request text carries no release keyword.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the command line the workflow and a person both use."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--root", default=".", help="repository root to inspect")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    report = commands.add_parser(
        "report", parents=[shared], help="write the freshness report"
    )
    report.add_argument("--merged-prs", help="merged pull-request snapshot as JSON")
    report.add_argument("--summary", help="append the report to this file")
    report.set_defaults(run=command_report)

    text = commands.add_parser(
        "pr-text", parents=[shared], help="compose the proposed pull request text"
    )
    text.add_argument("--merged-prs", help="merged pull-request snapshot as JSON")
    text.add_argument("--changed-paths", action="append", default=[])
    text.add_argument("--output-dir", required=True)
    text.set_defaults(run=command_propose_text)

    paths = commands.add_parser(
        "gate-paths", parents=[shared], help="refuse a non-documentation path"
    )
    paths.add_argument("--paths-from", action="append", default=[])
    paths.set_defaults(run=command_gate_paths)

    gate = commands.add_parser(
        "gate-text", parents=[shared], help="refuse a release keyword in the text"
    )
    gate.add_argument("--title-file", required=True)
    gate.add_argument("--body-file", required=True)
    gate.set_defaults(run=command_gate_text)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Dispatch one subcommand and turn a reading error into exit status 2."""
    arguments = build_parser().parse_args(argv)
    try:
        return arguments.run(arguments)
    except common.RefreshError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
