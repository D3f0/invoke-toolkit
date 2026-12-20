"""Shared reading of release tags and the changelog for the docs refresh workflow.

The workflow runs the two helper scripts that import this module, so it stays a
standard-library module with no side effects on import and no dependency of its
own. Sections it cannot read without guessing raise ::class:`RefreshError`; the
helpers turn that into a failure a person resolves, never into a partial write.
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import release_version

CHANGELOG = "CHANGELOG.md"
IMPROVEMENTS_INDEX = "docs/reference/improvements.md"
RELEASE_HEADING = re.compile(r"^##\s+(.+?)\s*$")
GROUP_HEADING = re.compile(r"^###\s+(.+?)\s*$")


class RefreshError(Exception):
    """A condition a person must resolve before the workflow writes anything."""


@dataclass(frozen=True)
class ReleaseTag:
    """A calendar release tag, normalized to the version PyPI publishes."""

    name: str
    version: str
    beta: bool

    @property
    def sort_key(self) -> tuple[tuple[int, ...], int]:
        """Order by calendar date, with a prerelease before its stable release."""
        return tuple(int(part) for part in self.version.split(".")), int(self.beta)


def parse_tag(name: str) -> ReleaseTag | None:
    """Return the calendar tag ``name`` describes, or None for any other tag.

    The name is kept exactly as the repository spells it: the helpers read that
    ref, so a normalised spelling would name a tag that does not exist.
    """
    version = release_version.canonical_version(name)
    if version is None:
        return None
    release, _, beta = version.partition("b")
    return ReleaseTag(name=name, version=release, beta=bool(beta))


def version_key(version: str) -> tuple[int, ...] | None:
    """A comparable numeric key for a dotted version, or None when it is not one."""
    parts = version.split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def git(root: Path, *arguments: str) -> str:
    """Run one git command in ``root`` and return its standard output."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), *arguments],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as error:  # pragma: no cover - git is a CI given
        raise RefreshError("git is required to compare the changelog") from error
    if completed.returncode != 0:
        message = completed.stderr.strip() or f"git {' '.join(arguments)} failed"
        raise RefreshError(message)
    return completed.stdout


def release_tags(root: Path) -> list[ReleaseTag]:
    """Every calendar tag in ``root``, newest first; other version styles skipped."""
    tags = (parse_tag(line.strip()) for line in git(root, "tag", "--list").splitlines())
    return sorted(
        (tag for tag in tags if tag), key=lambda tag: tag.sort_key, reverse=True
    )


def newest_stable(tags: list[ReleaseTag]) -> ReleaseTag | None:
    """The newest tag that is not a prerelease."""
    return next((tag for tag in tags if not tag.beta), None)


def tag_changelog(root: Path, tag: ReleaseTag) -> str:
    """The changelog as it was published in ``tag``."""
    return git(root, "show", f"{tag.name}:{CHANGELOG}")


@dataclass
class Entry:
    """One changelog bullet, kept as the lines it was written in."""

    lines: list[str] = field(default_factory=list)

    @property
    def identity(self) -> str:
        """The entry's text with wrapping removed, so a rewrap still matches."""
        return " ".join(line.strip() for line in self.lines).strip()

    def render(self) -> str:
        """The entry as the lines it was written in, without trailing blanks."""
        return "\n".join(self.lines).rstrip()


@dataclass
class Group:
    """A ``###`` heading inside a release section and the bullets under it."""

    name: str
    entries: list[Entry] = field(default_factory=list)


@dataclass
class Section:
    """A ``##`` section, or the preamble when ``heading`` is None."""

    heading: str | None
    lines: list[str] = field(default_factory=list)


def split_sections(text: str) -> list[Section]:
    """Split a changelog into its preamble and every ``##`` section."""
    sections = [Section(None, [])]
    for line in text.splitlines():
        match = RELEASE_HEADING.fullmatch(line)
        if match:
            sections.append(Section(match.group(1), []))
            continue
        sections[-1].lines.append(line)
    return sections


def unreleased_section(sections: list[Section]) -> Section:
    """The Unreleased section, which every changelog here starts with."""
    for section in sections:
        if section.heading is not None and section.heading.casefold() == "unreleased":
            return section
    raise RefreshError(f"{CHANGELOG} has no '## Unreleased' section")


def find_section(sections: list[Section], heading: str) -> Section | None:
    """The section whose heading is exactly ``heading``, if there is one."""
    for section in sections:
        if section.heading is not None and section.heading == heading:
            return section
    return None


def section_for(sections: list[Section], tag: ReleaseTag) -> Section | None:
    """The section a changelog writes for ``tag``, under either spelling.

    Both the report and the rollover ask this one question, so a heading either
    counts as that release or it does not, and no unrelated numeric heading can
    stand in for a release that was never rolled.
    """
    return find_section(sections, tag.version) or find_section(sections, tag.name)


def parse_groups(section: Section) -> tuple[list[str], list[Group]]:
    """Read a section's ``###`` groups and bullets.

    Returns the lines before the first group and the groups themselves. A
    non-blank line under a group heading but before its first bullet would be
    dropped when the section is rewritten, so it raises instead: the rollover
    must never quietly discard prose.
    """
    intro: list[str] = []
    groups: list[Group] = []
    entry: Entry | None = None
    for line in section.lines:
        group_match = GROUP_HEADING.fullmatch(line)
        if group_match:
            groups.append(Group(group_match.group(1)))
            entry = None
            continue
        if not groups:
            intro.append(line)
            continue
        if line.startswith(("- ", "* ")):
            entry = Entry([line])
            groups[-1].entries.append(entry)
            continue
        if entry is not None:
            entry.lines.append(line)
            continue
        if line.strip():
            raise RefreshError(
                f"the '{section.heading}' section holds text the rollover cannot "
                f"move safely: {line.strip()[:80]}"
            )
    return intro, groups


@dataclass(frozen=True)
class Match:
    """Which Unreleased entries one release shipped, paired entry by entry."""

    moved: list[Group]
    remaining: list[Group]
    repeated: list[str]
    missing: list[str]

    @property
    def shipped_count(self) -> int:
        """How many Unreleased entries the release is still owed a heading for."""
        return sum(len(group.entries) for group in self.moved)


def match_shipped(released: list[Group], working: list[Group]) -> Match:
    """Pair Unreleased entries with the entries a release published there.

    A bullet matches only inside its own ``###`` group, and only as many times as
    the release shipped it. A duplicate, or a bullet moved to another group, is
    therefore never credited to the release; it is reported in ``repeated`` (or
    left unmatched in the working copy) so a person decides.
    """
    def label(group_name: str, entry: Entry) -> str:
        """The bullet without its marker, for a message a person reads."""
        text = entry.identity
        marker = text[:2] if text.startswith(("- ", "* ")) else ""
        return f"{group_name}: {text[len(marker) :][:120]}"

    budget = Counter(
        (group.name, entry.identity) for group in released for entry in group.entries
    )
    shipped = set(budget)
    moved: list[Group] = []
    remaining: list[Group] = []
    repeated: list[str] = []
    for group in working:
        taken: list[Entry] = []
        kept: list[Entry] = []
        for entry in group.entries:
            key = (group.name, entry.identity)
            if budget[key] > 0:
                budget[key] -= 1
                taken.append(entry)
                continue
            if key in shipped:
                repeated.append(label(group.name, entry))
            kept.append(entry)
        if taken:
            moved.append(Group(group.name, taken))
        if kept:
            remaining.append(Group(group.name, kept))
    missing = sorted(
        f"{name}: {identity[:120]}"
        for (name, identity), count in budget.items()
        if count > 0
    )
    return Match(moved, remaining, repeated, missing)


def render_section_body(groups: list[Group]) -> list[str]:
    """Write groups back in one stable shape, dropping groups left empty."""
    lines: list[str] = []
    for group in groups:
        if not group.entries:
            continue
        lines.extend(["", f"### {group.name}", ""])
        for position, entry in enumerate(group.entries):
            if position:
                lines.append("")
            lines.extend(entry.render().splitlines())
    return lines


def section_text(sections: list[Section]) -> str:
    """Join sections back into a changelog, one blank line between sections."""
    blocks: list[str] = []
    for section in sections:
        lines = list(section.lines)
        while lines and not lines[-1].strip():
            lines.pop()
        if section.heading is not None:
            lines = [f"## {section.heading}", *lines]
        blocks.append("\n".join(lines))
    return "\n\n".join(block for block in blocks if block).rstrip("\n") + "\n"
