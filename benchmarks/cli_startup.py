"""Compare fresh intk processes on one Python and one set of dependencies.

Run using the branch's installed environment, without optional extras/plugins.
Extract the base revision's source with `git archive BASE src | tar -x -C BASE_DIR`,
then pass `--baseline-src BASE_DIR/src` from that environment's Python.
"""

import argparse
import os
import platform
import subprocess
import sys
import sysconfig
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

TASKS = """\
from typing import Literal
from invoke_toolkit import task

@task
def deploy(ctx, target: Literal["staging", "production"] = "staging"):
    pass

@task
def describe(ctx):
    pass

@task
def status(ctx):
    pass
"""

CASES = (
    ("startup", ("--version",), ()),
    # The shell filters the raw task candidates by the typed prefix.
    (
        "task names",
        ("--complete", "--", "intk", "de"),
        ("deploy", "describe", "status"),
    ),
    (
        "option values",
        ("--complete", "--", "intk", "deploy", "--target"),
        ("production", "staging"),
    ),
)

# Every variant imports this hook; only the control installs a filter.
SITECUSTOMIZE = """\
import os
import sys

if os.environ["INTK_BENCH_EAGER"] == "1":
    sys.set_lazy_imports_filter(lambda *_: False)
"""


def run(command: list[str], cwd: Path, env: dict[str, str]) -> str:
    """Capture output consistently, aborting on failed subprocesses."""
    result = subprocess.run(
        command, cwd=cwd, env=env, capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise SystemExit(f"{command} failed ({result.returncode}): {result.stderr}")
    return result.stdout


def verify_import(root: Path, env: dict[str, str], source: Path) -> None:
    """Reject a run that imports the wrong source or ignores the eager control."""
    probe = (
        "import sys\n"
        "__lazy_modules__ = {'decimal'}\n"
        "import decimal\n"
        "print('decimal' in sys.modules)\n"
        "import invoke_toolkit\n"
        "print(invoke_toolkit.__file__)\n"
    )
    actual = run([sys.executable, "-c", probe], root, env).splitlines()
    eager = env["INTK_BENCH_EAGER"] == "1" or not hasattr(
        sys, "set_lazy_imports_filter"
    )
    expected = [str(eager), str(source / "invoke_toolkit/__init__.py")]
    if actual != expected:
        raise SystemExit(
            f"Wrong import mode or source: expected {expected!r}, got {actual!r}"
        )


def measure(
    command: list[str],
    root: Path,
    envs: dict[str, dict[str, str]],
    repetitions: int,
) -> dict[str, float]:
    """Return median process wall time in milliseconds, rotating run order."""
    names = tuple(envs)
    samples: dict[str, list[float]] = {name: [] for name in names}
    for index in range(repetitions):
        for offset in range(len(names)):
            name = names[(index + offset) % len(names)]
            start = perf_counter_ns()
            run(command, root, envs[name])
            samples[name].append((perf_counter_ns() - start) / 1_000_000)
    return {name: median(times) for name, times in samples.items()}


def verify_output(
    command: list[str],
    root: Path,
    envs: dict[str, dict[str, str]],
    candidates: tuple[str, ...],
) -> None:
    """Check each variant's CLI output outside timed samples."""
    for name, env in envs.items():
        output = run(command, root, env).splitlines()
        if candidates:
            valid = tuple(sorted(output)) == candidates
        else:
            valid = len(output) == 1 and output[0].startswith("invoke-toolkit ")
        if not valid:
            raise SystemExit(f"{command}, {name}: unexpected output {output!r}")


def compare_cases(
    intk: Path, root: Path, envs: dict[str, dict[str, str]], repetitions: int
) -> None:
    """Check candidates and warm bytecode before measuring each case."""
    print(f"{platform.python_implementation()} {sys.version} on {platform.platform()}")
    print(f"{repetitions} fresh processes per case and variant; median wall time (ms)")
    headings = ["Case", "Baseline", "Branch", "Branch Δ"]
    if "branch eager" in envs:
        headings += ["Branch eager", "Branch vs eager Δ"]
    print("| " + " | ".join(headings) + " |")
    print("| " + " | ".join(["---", *["---:"] * (len(headings) - 1)]) + " |")

    for case, args, candidates in CASES:
        command = [str(intk), *args]
        verify_output(command, root, envs, candidates)

        timings = measure(command, root, envs, repetitions)
        before, after = timings["baseline"], timings["branch"]
        row = [case, f"{before:.2f}", f"{after:.2f}", f"{(after / before - 1):+.1%}"]
        if "branch eager" in timings:
            control = timings["branch eager"]
            row += [f"{control:.2f}", f"{(after / control - 1):+.1%}"]
        print("| " + " | ".join(row) + " |")


def benchmark(intk: Path, baseline: Path, branch: Path, repetitions: int) -> None:
    """Run all variants with one CLI entry point and isolated local tasks."""
    variants = [("baseline", baseline), ("branch", branch)]
    if hasattr(sys, "set_lazy_imports_filter"):
        variants.append(("branch eager", branch))

    with TemporaryDirectory(prefix="intk-bench-") as tmp:
        root = Path(tmp)
        (root / "tasks.py").write_text(TASKS, encoding="utf-8")
        (root / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
        envs = {
            name: {
                "PATH": os.defpath,
                "HOME": tmp,
                "XDG_CONFIG_HOME": tmp,
                "NO_COLOR": "1",
                "PYTHONHASHSEED": "0",
                "PYTHONNOUSERSITE": "1",
                "PYTHONPATH": os.pathsep.join((tmp, str(source))),
                "PYTHONPYCACHEPREFIX": str(root / "pycache"),
                "INTK_BENCH_EAGER": str(int(name == "branch eager")),
            }
            for name, source in variants
        }
        for name, source in variants:
            verify_import(root, envs[name], source)
        compare_cases(intk, root, envs, repetitions)


def main() -> None:
    """Run against baseline source and this checkout's source in the same venv."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-src", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=30)
    args = parser.parse_args()
    baseline = args.baseline_src.resolve()
    branch = Path(__file__).resolve().parents[1] / "src"
    intk = Path(sysconfig.get_path("scripts")) / "intk"
    if args.repetitions < 1:
        parser.error("--repetitions must be positive")
    if baseline == branch or not (baseline / "invoke_toolkit/__init__.py").is_file():
        parser.error(
            "--baseline-src must point to the baseline checkout's src directory"
        )
    if not intk.is_file():
        parser.error("run with a Python environment that has intk installed")
    benchmark(intk, baseline, branch, args.repetitions)


if __name__ == "__main__":
    main()
