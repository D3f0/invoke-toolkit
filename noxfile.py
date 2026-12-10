from typing import TYPE_CHECKING, cast

import nox  # pylint: disable=import-error

if TYPE_CHECKING:
    from nox.sessions import Session

python_versions = ["3.11", "3.12", "3.13", "3.14", "3.15"]


@nox.session(python=python_versions, venv_backend="uv")
def tests(session: "Session"):
    """Run the full suite in an isolated uv environment."""
    session.run_install(
        "uv",
        "sync",
        "--locked",
        "--active",
        "--python",
        cast(str, session.python),
        "--no-default-groups",
        "--group",
        "test",
        external=True,
    )
    session.run(
        "pytest",
        "tests/",
        "-v",
        "--tb=short",
        "--strict-markers",
        "-n",
        "auto",
        f"--html=.nox/python-{session.python}-report.html",
        "--self-contained-html",
        *session.posargs,
    )
