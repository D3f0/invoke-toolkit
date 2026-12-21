"""Move the entries a stable release shipped under that release's heading.

The docs refresh workflow may make exactly one documentation edit by itself: when
the latest stable tag shipped entries that still sit under ``Unreleased``, this
moves those entries under ``## YYYY.M.D`` and leaves every later entry alone. It
writes nothing when the section already exists, and defers to a person rather
than guessing: a beta newer than the latest stable, an entry renamed after the
tag, an entry repeated more often than the release shipped it, or two stable
releases the changelog has not rolled yet. Standard library only.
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


def refuse_ambiguous_match(
    match: common.Match, stable: common.ReleaseTag
) -> None:
    """Raise Deferred unless the release's entries match the changelog one for one."""
    if match.missing:
        listed = "\n".join(f"  {identity}" for identity in match.missing)
        raise Deferred(
            f"The changelog no longer matches every entry shipped in {stable.name} "
            f"under 'Unreleased', group by group and word for word; roll the "
            f"changelog by hand:\n{listed}"
        )
    if match.repeated:
        listed = "\n".join(f"  {identity}" for identity in match.repeated)
        raise Deferred(
            f"'Unreleased' holds entries more often than {stable.name} shipped "
            f"them, so the rollover cannot tell a copy from a later entry. Roll "
            f"the changelog by hand:\n{listed}"
        )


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

    match = common.match_shipped(released, working)
    refuse_ambiguous_match(match, stable)
    return match.moved, match.remaining


def unrolled_releases(
    sections: list[common.Section], tags: list[common.ReleaseTag]
) -> list[common.ReleaseTag]:
    """Stable releases after the newest one the changelog has a section for.

    Releases older than the newest section are history the changelog has already
    moved past, so a gap there is never backfilled; only releases that shipped
    after the newest section still need their heading.
    """
    rolled = [
        tag.sort_key[0]
        for tag in tags
        if not tag.beta and common.section_for(sections, tag) is not None
    ]
    newest = max(rolled, default=None)
    return [
        tag
        for tag in tags
        if not tag.beta
        and common.section_for(sections, tag) is None
        and (newest is None or tag.sort_key[0] > newest)
    ]


def plan(root: Path) -> Plan:
    """Read the repository and say what the rollover would change.

    Raises ::class:`NothingToRoll` when the changelog is already correct and
    ::class:`Deferred` when a person must decide; both leave the file untouched.
    """
    tags = common.release_tags(root)
    latest = common.newest_stable(tags)
    if latest is None:
        raise NothingToRoll(
            "No stable calendar release tag exists yet; nothing to roll."
        )

    changelog = root / common.CHANGELOG
    if not changelog.is_file():
        raise Deferred(f"{common.CHANGELOG} is missing")
    sections = common.split_sections(changelog.read_text(encoding="utf-8"))
    unreleased = common.unreleased_section(sections)
    if common.section_for(sections, latest) is not None:
        # The latest release is already written down, which the approved workflow
        # treats as no work, whatever older sections the file is missing.
        raise NothingToRoll(
            f"{common.CHANGELOG} already carries a section for {latest.name}, the "
            f"latest stable release; nothing to roll."
        )
    unrolled = unrolled_releases(sections, tags)
    if not unrolled:  # pragma: no cover - the missing latest release is unrolled
        raise NothingToRoll(
            f"{common.CHANGELOG} already carries a section for {latest.name}, the "
            f"latest stable release; nothing to roll."
        )
    if len(unrolled) > 1:
        # Two stable releases can land between two weekly runs, each publishing the
        # entries Unreleased still holds. Choosing one would credit the other's
        # entries to it, so the changelog waits for a person.
        listed = ", ".join(tag.name for tag in reversed(unrolled))
        raise Deferred(
            f"Several stable releases ({listed}) shipped entries that 'Unreleased' "
            f"still holds, so the rollover cannot tell which release an entry "
            f"belongs to. Roll the changelog by hand."
        )
    stable = unrolled[0]
    if defers_to_a_person(tags[0], stable):
        raise NothingToRoll(
            f"The newest tag {tags[0].name} is a prerelease, newer than the latest "
            f"stable release {stable.name}. Entries are left for a person until a "
            f"stable release ships."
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
