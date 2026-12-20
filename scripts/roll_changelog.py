"""Move the entries a stable release shipped under that release's heading.

The docs refresh workflow may make exactly one documentation edit by itself: when
the latest stable tag shipped entries that still sit under ``Unreleased``, this
moves those entries under ``## YYYY.M.D`` and leaves every later entry alone. It
writes nothing when the section already exists, defers to a person when a beta
release is the newest tag or when an entry was renamed after the tag, and never
guesses. Standard library only.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

import docs_refresh_common as common


class NothingToRoll(Exception):
    """The changelog is already correct for the latest stable release."""


class Deferred(Exception):
    """The rollover cannot decide safely and a person must roll by hand."""


@dataclass
class Plan:
    """What one rollover would change, once the changelog has been read."""

    changelog: Path
    sections: list[common.Section]
    unreleased: common.Section
    stable: common.ReleaseTag
    moved: list[common.Group]
    remaining: list[common.Group]


def defers_to_a_person(newest: common.ReleaseTag, stable: common.ReleaseTag) -> bool:
    """True when a prerelease newer than the latest stable release is unresolved."""
    return newest.beta and newest.sort_key[0] > stable.sort_key[0]


def refuse_renames(
    shipped: set[str], working: list[common.Group], stable: common.ReleaseTag
) -> None:
    """Raise Deferred unless every entry the tag shipped still matches word for word."""
    written = {entry.identity for group in working for entry in group.entries}
    unmatched = sorted(shipped - written)
    if unmatched:
        listed = "\n".join(f"  {identity[:120]}" for identity in unmatched)
        raise Deferred(
            f"The changelog no longer matches every entry shipped in {stable.name} "
            f"under 'Unreleased' word for word. Treat the rest as renamed and roll "
            f"the changelog by hand:\n{listed}"
        )


def split_group(
    group: common.Group, shipped: set[str]
) -> tuple[list[common.Entry], list[common.Entry]]:
    """Split one group's entries into the ones the tag shipped and the rest."""
    taken = [entry for entry in group.entries if entry.identity in shipped]
    kept = [entry for entry in group.entries if entry.identity not in shipped]
    return taken, kept


def partition(
    root: Path, stable: common.ReleaseTag, unreleased: common.Section
) -> tuple[list[common.Group], list[common.Group]]:
    """Split Unreleased into the entries the tag shipped and the entries after it."""
    released_sections = common.split_sections(common.tag_changelog(root, stable))
    released_intro, released = common.parse_groups(
        common.unreleased_section(released_sections)
    )
    intro, working = common.parse_groups(unreleased)
    if any(line.strip() for line in (*released_intro, *intro)):
        raise Deferred(
            "a release section holds prose outside its group headings; roll the "
            "changelog by hand."
        )

    shipped = {entry.identity for group in released for entry in group.entries}
    refuse_renames(shipped, working, stable)
    moved: list[common.Group] = []
    remaining: list[common.Group] = []
    for group in working:
        taken, kept = split_group(group, shipped)
        if taken:
            moved.append(common.Group(group.name, taken))
        if kept:
            remaining.append(common.Group(group.name, kept))
    return moved, remaining


def plan(root: Path) -> Plan:
    """Read the repository and say what the rollover would change.

    Raises ::class:`NothingToRoll` when the changelog is already correct and
    ::class:`Deferred` when a person must decide; both leave the file untouched.
    """
    tags = common.release_tags(root)
    stable = common.newest_stable(tags)
    if stable is None:
        raise NothingToRoll(
            "No stable calendar release tag exists yet; nothing to roll."
        )
    if defers_to_a_person(tags[0], stable):
        raise NothingToRoll(
            f"The newest tag {tags[0].name} is a prerelease, newer than the latest "
            f"stable release {stable.name}. Entries are left for a person until a "
            f"stable release ships."
        )

    changelog = root / common.CHANGELOG
    if not changelog.is_file():
        raise Deferred(f"{common.CHANGELOG} is missing")
    sections = common.split_sections(changelog.read_text(encoding="utf-8"))
    unreleased = common.unreleased_section(sections)
    if common.find_section(sections, stable.version) or common.find_section(
        sections, stable.name
    ):
        raise NothingToRoll(
            f"{common.CHANGELOG} already has a '## {stable.version}' section; "
            f"nothing to roll."
        )

    moved, remaining = partition(root, stable, unreleased)
    if not moved:
        raise NothingToRoll(
            f"No entries shipped in {stable.name} remain under 'Unreleased'; "
            f"nothing to roll."
        )
    return Plan(changelog, sections, unreleased, stable, moved, remaining)


def rewrite(changes: Plan) -> int:
    """Write the release section and the shortened Unreleased section."""
    position = changes.sections.index(changes.unreleased)
    updated = [
        *changes.sections[:position],
        common.Section("Unreleased", common.render_section_body(changes.remaining)),
        common.Section(
            changes.stable.version, common.render_section_body(changes.moved)
        ),
        *changes.sections[position + 1 :],
    ]
    changes.changelog.write_text(common.section_text(updated), encoding="utf-8")
    return sum(len(group.entries) for group in changes.moved)


def roll(root: Path) -> int:
    """Roll the changelog in ``root``, printing why it stopped; return an exit status."""
    try:
        changes = plan(root)
    except NothingToRoll as reason:
        print(reason)
        return 0
    except (common.RefreshError, Deferred) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    entries = rewrite(changes)
    print(
        f"Moved {entries} entr{'y' if entries == 1 else 'ies'} shipped in "
        f"{changes.stable.name} under '## {changes.stable.version}'."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the rollover for the repository at ``--root``."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", help="repository root to rewrite")
    arguments = parser.parse_args(argv)
    try:
        return roll(Path(arguments.root))
    except common.RefreshError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
