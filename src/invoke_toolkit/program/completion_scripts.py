"""Generate the installed CLI's shell completion entry points."""

import re
import shlex
from importlib.resources import files

from invoke.completion.complete import print_completion_script as print_invoke_script


def print_cached_script(shell: str, names: list[str]) -> None:
    """Keep Invoke's generator for shells or command names we cannot wrap."""
    if shell not in {"bash", "zsh", "fish"} or not all(
        re.fullmatch(r"[a-zA-Z0-9_-]+", name) for name in names
    ):
        print_invoke_script(shell, names)
        return
    resources = files("invoke_toolkit.program").joinpath("completions")
    cache = resources.joinpath("cache.sh").read_text(encoding="utf-8")
    if shell == "fish":
        cache = "'" + cache.replace("\\", "\\\\").replace("'", "\\'") + "'"
    else:
        cache = shlex.quote(cache)
    template = resources.joinpath(f"{shell}.completion").read_text(encoding="utf-8")
    print(
        template.replace("@binary@", names[0])
        .replace("@names@", " ".join(names))
        .replace("@cache@", cache),
        end="",
    )
