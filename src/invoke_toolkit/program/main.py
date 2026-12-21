"""Entrypoint for project.scripts"""

from pathlib import Path

from invoke.exceptions import Exit, ParseError
from invoke.parser import Parser, ParserContext

from invoke_toolkit.output import get_console
from invoke_toolkit.scripts.uv_offload import delegate

from .completion_scripts import print_cached_script
from .program import ToolkitProgram


class _CLIProgram(ToolkitProgram):
    """Toolkit's installed CLI, including standalone uv script selection."""

    def print_help(self) -> None:
        super().print_help()
        get_console("out").print(
            "\nStandalone scripts: --uv-script FILE (put first to run a PEP 723 task file with uv)."
        )

    def _print_completion_script(self, shell: str) -> None:
        print_cached_script(shell, self.binary_names)

    def parse_core(self, argv: list[str] | None) -> None:
        self.normalize_argv(argv)
        selector = self.argv[1] if len(self.argv) > 1 else ""
        if selector == "--uv-script":
            if len(self.argv) < 3 or self.argv[2].startswith("-"):
                raise Exit("--uv-script requires a file path.", code=1)
            script = self.argv[2]
            args = self.argv[3:]
        elif selector.startswith("--uv-script="):
            script = selector.removeprefix("--uv-script=")
            args = self.argv[2:]
        else:
            super().parse_core(self.argv)
            return

        if not script:
            raise Exit("--uv-script requires a file path.", code=1)
        # Only inspect completion requests in the parent. Otherwise the
        # version of Toolkit selected by the script owns all option parsing.
        if any(
            arg == "--complete" or arg.split("=", 1)[0] == "--print-completion-script"
            for arg in args
        ):
            parser = Parser(
                initial=ParserContext(args=self.core_args()), ignore_unknown=True
            )
            try:
                core = parser.parse_argv(args)[0].args
            except ParseError:
                pass  # Let the script's Toolkit report invalid task arguments.
            else:
                if core["complete"].value:
                    raise Exit
                if core["print-completion-script"].value:
                    super().parse_core([self.argv[0], *args])
        delegate(Path(script), args)


program = _CLIProgram(name="invoke-toolkit")
