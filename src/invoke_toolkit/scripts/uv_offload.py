"""Validate and delegate an explicitly selected standalone task script."""

import ast
import io
import os
import re
import tokenize
from pathlib import Path
from typing import NoReturn

import tomlkit
from invoke.exceptions import Exit
from rich.markup import escape
from tomlkit.exceptions import ParseError

_ACTIVE = "INVOKE_TOOLKIT_UV_SCRIPT_ACTIVE"
_BLOCK = re.compile(r"(?m)^# /// ([a-zA-Z0-9-]+)\n((?:#(?: .*)?\n)*)^# ///$")


def _script_metadata(comments: str) -> None:
    """Validate the block and its field types; uv checks requirement syntax."""
    blocks = [body for kind, body in _BLOCK.findall(comments) if kind == "script"]
    if not blocks:
        raise ValueError("no PEP 723 '# /// script' block; add inline script metadata")
    if len(blocks) > 1 or any(
        line.startswith("# /// ") for line in blocks[0].splitlines()
    ):
        raise ValueError("invalid PEP 723 metadata: duplicate or nested script block")
    content = "\n".join(line[2:] for line in blocks[0].splitlines())
    try:
        metadata = tomlkit.parse(content).unwrap()
    except ParseError as error:
        raise ValueError(f"invalid PEP 723 metadata: {error}") from error
    dependencies = metadata.get("dependencies", [])
    if not isinstance(dependencies, list) or not all(
        isinstance(dep, str) for dep in dependencies
    ):
        raise ValueError(
            "invalid PEP 723 metadata: 'dependencies' must be an array of strings"
        )
    if "requires-python" in metadata and not isinstance(
        metadata["requires-python"], str
    ):
        raise ValueError("invalid PEP 723 metadata: 'requires-python' must be a string")
    if "tool" in metadata and not isinstance(metadata["tool"], dict):
        raise ValueError("invalid PEP 723 metadata: 'tool' must be a table")


def _scan_source(source: str) -> tuple[str, list[tuple[int, str]]]:
    """Extract real column-zero comments and possible entry-point statements."""
    comments = []
    statements = []
    tokens: list[tuple[int, str]] = []
    last_comment = 0
    depth = 0
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        row, column = token.start
        if token.type == tokenize.COMMENT:
            if column == 0:
                if row != last_comment + 1:
                    comments.append("\n")
                comments.append(token.string + "\n")
                last_comment = row
        elif token.type == tokenize.INDENT:
            depth += 1
        elif token.type == tokenize.DEDENT:
            depth -= 1
        elif token.type == tokenize.NEWLINE:
            if tokens:
                statements.append((depth, tokenize.untokenize(tokens)))
                tokens.clear()
        elif depth <= 1 and token.type not in (tokenize.NL, tokenize.ENDMARKER):
            if tokens or token.type == tokenize.NAME:
                tokens.append((token.type, token.string))
    return "".join(comments), statements


def _entry_point(statements: list[tuple[int, str]]) -> bool:
    """Recognize direct Toolkit script() calls at module scope or in a main guard.

    Parse just the relevant statements, not the entire script: the child may
    require a newer Python than the one running intk.
    """
    functions: set[str] = set()
    modules: set[str] = set()
    main_guard = False

    def calls_script(body: list[ast.stmt]) -> bool:
        for node in body:
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                match node.value.func:
                    case ast.Name(id=name) if name in functions:
                        return True
                    case ast.Attribute(value=ast.Name(id=name), attr="script") if (
                        name in modules
                    ):
                        return True
        return False

    for depth, source in statements:
        if depth == 0:
            main_guard = False
        elif not main_guard:
            continue
        header = (
            depth == 0 and source.startswith("if ") and source.rstrip().endswith(":")
        )
        try:
            body = ast.parse(source + " pass" if header else source).body
        except SyntaxError:
            continue
        for node in body:
            if (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module == "invoke_toolkit"
            ):
                functions.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "script"
                )
            elif isinstance(node, ast.Import):
                modules.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "invoke_toolkit"
                )
            elif depth == 0 and isinstance(node, ast.If) and _is_main_guard(node.test):
                if calls_script(node.body):
                    return True
                main_guard = header
            elif calls_script([node]):
                return True
    return False


def _is_main_guard(test: ast.expr) -> bool:
    match test:
        case ast.Compare(left=left, ops=[ast.Eq()], comparators=[right]):
            return _is_main_comparison(left=left, right=right) or _is_main_comparison(
                left=right, right=left
            )
        case _:
            return False


def _is_main_comparison(left: ast.expr, right: ast.expr) -> bool:
    return (
        isinstance(left, ast.Name)
        and left.id == "__name__"
        and isinstance(right, ast.Constant)
        and right.value == "__main__"
    )


def delegate(path: Path, args: list[str]) -> NoReturn:
    """Replace the CLI with uv, preserving its cwd, stdio, and process group."""
    if _ACTIVE in os.environ:
        raise Exit("--uv-script refused recursive uv delegation.", code=1)
    try:
        path = path.absolute()
        with tokenize.open(path) as script:
            comments, statements = _scan_source(script.read())
        _script_metadata(comments)
    except (OSError, SyntaxError, tokenize.TokenError, ValueError) as error:
        raise Exit(
            f"--uv-script: {escape(str(path))}: {escape(str(error))}", code=1
        ) from error
    if not _entry_point(statements):
        raise Exit(
            f"--uv-script: {escape(str(path))} needs a standalone entry point. "
            "Import script from invoke_toolkit and call script() under a __main__ guard.",
            code=1,
        )
    try:
        # uv is the foreground process so it owns signal forwarding and the
        # exit status. No shell, host import, or fallback after this point.
        os.execvpe(
            "uv",
            ["uv", "run", "--script", str(path), *args],
            {**os.environ, _ACTIVE: "1"},
        )
    except FileNotFoundError as error:
        raise Exit(
            "--uv-script: uv was not found. Install uv and add it to PATH.", code=1
        ) from error
    except OSError as error:
        raise Exit(
            f"--uv-script: could not launch uv: {escape(str(error))}", code=1
        ) from error
