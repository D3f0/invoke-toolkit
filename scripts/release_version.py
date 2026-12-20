import argparse
import re
from datetime import UTC, date, datetime

CANONICAL_TAG = re.compile(r"v([0-9]{4})\.([0-9]{1,2})\.([0-9]{1,2})(b[1-9][0-9]*)?$")


def release_version(day: date) -> str:
    """Match PyPI's normalized PEP 440 spelling, without zero-padded fields."""
    return f"{day.year}.{day.month}.{day.day}"


def canonical_version(name: str) -> str | None:
    """The version a canonical calendar tag names, or None for anything else.

    Only the exact spelling ``release_version`` produces is accepted, so a
    zero-padded field or an impossible date never turns into a tag name the
    repository does not have.
    """
    match = CANONICAL_TAG.fullmatch(name)
    if not match:
        return None
    year, month, day, beta = match.groups()
    try:
        version = release_version(date(int(year), int(month), int(day))) + (beta or "")
    except ValueError:
        return None
    return version if name == f"v{version}" else None


def main() -> None:
    """Print today's UTC version or validate the canonical spelling of a tag."""
    parser = argparse.ArgumentParser()
    parser.add_argument("tag", nargs="?", help="validate an existing release tag")
    args = parser.parse_args()
    if args.tag is None:
        print(release_version(datetime.now(UTC).date()))
        return
    if canonical_version(args.tag) is not None:
        return
    parser.error(
        f"{args.tag!r} is not a canonical lowercase calendar tag (vYYYY.M.D or vYYYY.M.DbN)"
    )


if __name__ == "__main__":
    main()
