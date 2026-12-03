"""Verify repair tasks from pristine local baselines without running models."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


EXTENSION = Path(__file__).resolve().parent
SERVICE = EXTENSION.parents[1] / "service"
BASELINES = {
    "E01": SERVICE,
    "E02": EXTENSION / "baselines" / "data",
    "E03": EXTENSION / "baselines" / "jobs",
    "E04": EXTENSION / "baselines" / "maintenance",
}
COPY_IGNORE = shutil.ignore_patterns(
    ".git", ".venv", "__pycache__", "*.pyc", "*.sqlite3", "*.sqlite3-*",
)


def run(command, cwd, env=None):
    return subprocess.run(
        [str(argument) for argument in command], cwd=cwd, env=env,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
    )


def apply(source, patch):
    result = run(["git", "apply", "--no-index", "--whitespace=error", patch], source)
    if result.returncode:
        raise RuntimeError(f"Не удалось применить {patch}:\n{result.stdout}")


def test_suite(task, candidate, private, web_python):
    env = dict(os.environ, CANDIDATE_ROOT=str(candidate), PYTHONDONTWRITEBYTECODE="1")
    if task == "E01":
        env["CONSULTATION_DB"] = str(candidate / "db.sqlite3")
        label = EXTENSION / "acceptance-private" / task if private else "booking"
        command = [web_python, "-B", "manage.py", "test", label, "--noinput", "-v", "2"]
    else:
        directory = EXTENSION / "acceptance-private" / task if private else "tests"
        command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", directory, "-v"]
    result = run(command, candidate, env)
    count = re.search(r"^Ran (\d+) tests? in ", result.stdout, re.MULTILINE)
    failures = re.findall(r"^FAIL: (test_\w+)", result.stdout, re.MULTILINE)
    expected_summary = f"FAILED (failures={len(failures)})" if failures else "OK"
    expected_exit = 1 if failures else 0
    if (
        not count or not int(count[1])
        or expected_summary not in result.stdout.splitlines()
        or result.returncode != expected_exit
        or len(set(failures)) != len(failures)
    ):
        raise RuntimeError(f"{task}, {candidate.name}: ошибка запуска тестов:\n{result.stdout}")
    return int(count[1]), tuple(failures)


def verify(task, web_python):
    public = EXTENSION / "tasks" / task
    private = EXTENSION / "acceptance-private" / task
    if not (public / "spec.md").is_file():
        raise RuntimeError(f"{task}: отсутствует spec.md")

    with TemporaryDirectory(prefix=f"verify-{task}-") as work:
        folder = Path(work)
        baseline = shutil.copytree(BASELINES[task], folder / "baseline", ignore=COPY_IGNORE)
        draft = shutil.copytree(baseline, folder / "draft")
        apply(draft, public / "draft.patch")
        reference = shutil.copytree(draft, folder / "reference")
        apply(reference, private / "reference.patch")

        legacy = [test_suite(task, candidate, False, web_python) for candidate in (baseline, draft, reference)]
        if any(failures for _, failures in legacy) or len({count for count, _ in legacy}) != 1:
            raise RuntimeError(f"{task}: нарушена штатная проверка базы, черновика или эталона: {legacy}")

        draft_count, draft_failures = test_suite(task, draft, True, web_python)
        reference_count, reference_failures = test_suite(task, reference, True, web_python)
        if not 0 < len(draft_failures) < draft_count or reference_failures or draft_count != reference_count:
            raise RuntimeError(
                f"{task}: неверный профиль приёмки: черновик {draft_count}, {draft_failures}; "
                f"эталон {reference_count}, {reference_failures}"
            )

    print(f"{task}: штатные {legacy[0][0]}/{legacy[0][0]} на каждой версии; "
          f"закрытые {draft_count - len(draft_failures)}/{draft_count} → {reference_count}/{reference_count}")
    for failure in draft_failures:
        print(f"  Черновик: {failure}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", nargs="*", metavar="TASK", help="E01, E02, E03, E04; все по умолчанию")
    parser.add_argument("--web-python", metavar="PATH", type=Path, help="Python с Django для E01")
    args = parser.parse_args()
    tasks = args.task or list(BASELINES)
    unknown = set(tasks) - BASELINES.keys()
    if unknown:
        parser.error(f"неизвестные задачи: {', '.join(sorted(unknown))}")

    default_web_python = SERVICE / ".venv" / "bin" / "python"
    web_python = args.web_python.absolute() if args.web_python else default_web_python
    if not web_python.exists() and args.web_python is None:
        web_python = sys.executable
    try:
        for task in tasks:
            verify(task, web_python)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
