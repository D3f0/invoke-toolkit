"""Shared reading of release tags and the changelog for the docs refresh workflow.

The workflow runs the two helper scripts that import this module, so it stays a
standard-library module with no side effects on import and no dependency of its
own. Sections it cannot read without guessing raise ::class:`RefreshError`; the
helpers turn that into a failure a person resolves, never into a partial write.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

CHANGELOG = "CHANGELOG.md"
IMPROVEMENTS_INDEX = "docs/reference/improvements.md"
TAG_PATTERN = re.compile(r"^v(\d{4})\.(\d{1,2})\.(\d{1,2})(?:b([1-9][0-9]*))?$")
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
    """Return the calendar tag ``name`` describes, or None for any other tag."""
    match = TAG_PATTERN.fullmatch(name)
    if not match:
        return None
    year, month, day, beta = match.groups()
    version = f"{int(year)}.{int(month)}.{int(day)}"
    return ReleaseTag(
        name=f"v{version}{'b' + beta if beta else ''}",
        version=version,
        beta=beta is not None,
    )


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
