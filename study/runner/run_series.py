"""Run the frozen schedule sequentially and resume from completed evidence."""

import argparse
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from run_pair import BASELINE, ROOT
from update_progress import main as refresh_progress


RUNNER = ROOT / "study" / "runner"
SERIES = ROOT / "study" / "runs" / "main"
PYTHON = Path(sys._base_executable)
EVALUATOR = RUNNER / ".venv" / "bin" / "python"
LIMIT = 900
TRANSIENT = re.compile(
    r"rate.limit|usage.limit|quota|authorization failed|authentication (?:failed|required)|"
    r"unexpected status (?:401|403|429|5\d\d)|failed to connect|connection refused|connection reset|"
    r"stream disconnected|stream error|service unavailable|too many requests|usage_limit_reached", re.I,
)


def ordered_pairs():
    for repeat in range(1, 4):
        task_numbers = range(6, 0, -1) if repeat == 2 else range(1, 7)
        for task in task_numbers:
            yield f"T{task:02}", f"R{repeat:02}", "A" if (task + repeat) % 2 == 0 else "B"


def read(path):
    return json.loads(path.read_text())


def verify_inputs():
    study = ROOT / "study"
    protocol = (study / "Протокол основной серии.md").read_text()
    for target, suffix in (("specs", {".md"}), ("acceptance-private", {".py", ".md", ".txt"})):
        files = sorted(path for path in (study / target).iterdir() if path.is_file() and path.suffix in suffix)
        manifest = "".join(f"{path.relative_to(study).as_posix()}\t{sha256(path.read_bytes()).hexdigest()}\n" for path in files)
        if sha256(manifest.encode()).hexdigest() not in protocol:
            raise RuntimeError(f"Манифест {target} отличается от протокола")
    if subprocess.check_output(["git", "rev-parse", "baseline-v1"], cwd=ROOT, text=True).strip() != BASELINE:
        raise RuntimeError("Исходный коммит отличается от протокола")


def watch(command):
    with subprocess.Popen(command, cwd=ROOT) as process:
        while True:
            refresh_progress()
            try:
                code = process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                continue
            refresh_progress()
            if code:
                raise RuntimeError(f"{Path(command[2]).name} завершился с кодом {code}")
            return


def runner_command(task, first, path):
    return [PYTHON, "-B", RUNNER / "run_pair.py", "--spec", ROOT / "study" / "specs" / f"{task}.md",
            "--settings", ROOT / "study" / "specs" / "README.md", "--output", path,
            "--first-mode", first, "--limit-seconds", str(LIMIT)]


def is_infrastructure_failure(evidence, run):
    stages = run["stages"]
    if run["status"] == "completed" or not stages:
        return False
    last = stages[-1]
    if last["status"] == "infrastructure":
        return True
    if last["status"] == "ok":
        return False
    events = (evidence / (last["stage"] + ".jsonl")).read_text()
    failures = []
    for line in events.splitlines():
        if line.startswith('{'):
            event = json.loads(line)
            if event.get("type") == "turn.failed":
                failures.append(line)
    stderr = (evidence / (last["stage"] + ".stderr.txt")).read_text()
    terminal_errors = [line for line in stderr.splitlines() if line.startswith("Error:")]
    return bool(TRANSIENT.search("\n".join([*failures, *terminal_errors])))


def retry_infrastructure(path, mode, command):
    candidate = path / mode
    record = read(candidate / "run.json")
    if not is_infrastructure_failure(candidate, record):
        return
    archived = path / "infrastructure" / f"{mode}-01"
    if not archived.exists():
        print(f"{path.parent.name}-{path.name}-{mode}: повтор из-за инфраструктурного сбоя", flush=True)
        archived.parent.mkdir(exist_ok=True)
        candidate.rename(archived)
        watch([*command, "--retry-mode", mode])
        record = read(candidate / "run.json")
    if is_infrastructure_failure(candidate, record):
        result = {"task": path.parent.name, "mode": mode, "accepted": None,
                  "workflow_status": record["status"], "acceptance_status": "blocked",
                  "resolution": "infrastructure_unresolved"}
        (candidate / "evaluation.json").write_text(json.dumps(result, indent=2) + "\n")
        raise RuntimeError(f"Повторный инфраструктурный сбой {path.parent.name}-{path.name}-{mode}")


def run_series():
    verify_inputs()
    for task, repeat, first in ordered_pairs():
        path = SERIES / task / repeat
        command = runner_command(task, first, path)
        if not path.exists():
            print(f"{task}-{repeat} started, {first} first", flush=True)
            watch(command)
        metadata = read(path / "pair.json")
        expected = {"task": task, "baseline": BASELINE, "limit_seconds": LIMIT,
                    "order": [first, "B" if first == "A" else "A"]}
        if any(metadata.get(key) != value for key, value in expected.items()):
            raise RuntimeError(f"Записанные параметры {task}-{repeat} не совпадают с протоколом")
        for mode in expected["order"]:
            evidence = path / mode
            archived = path / "infrastructure" / f"{mode}-01"
            if not evidence.exists() and archived.exists():
                watch([*command, "--retry-mode", mode])
            if not (evidence / "run.json").is_file():
                raise RuntimeError(f"Пара {task}-{repeat} ещё выполняется или прервана до сохранения кода")
            retry_infrastructure(path, mode, command)
        if not all((path / mode / "evaluation.json").is_file() for mode in "AB"):
            watch([EVALUATOR, "-B", RUNNER / "evaluate_pair.py", path, "--task", task])
            print(f"{task}-{repeat} evaluated", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="list the remaining pairs without starting them")
    parser.add_argument("--await-running", metavar="TASK/REPEAT", help="wait for a pair already started outside the batch")
    args = parser.parse_args()
    if args.dry_run:
        verify_inputs()
        for task, repeat, first in ordered_pairs():
            if not all((SERIES / task / repeat / mode / "evaluation.json").is_file() for mode in "AB"):
                print(task, repeat, first)
        return
    SERIES.mkdir(parents=True, exist_ok=True)
    with (SERIES / ".series.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.await_running:
            allowed = {f"{task}/{repeat}" for task, repeat, _ in ordered_pairs()}
            if args.await_running not in allowed:
                parser.error("The active pair must belong to the frozen schedule")
            active = SERIES / args.await_running
            if not (active / "pair.json").is_file():
                parser.error("The active pair has no recorded start")
            deadline = time.monotonic() + 2 * LIMIT + 300
            while not all((active / mode / "evaluation.json").is_file() for mode in "AB"):
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Истекло ожидание результатов {args.await_running}")
                refresh_progress()
                time.sleep(10)
        run_series()


if __name__ == "__main__":
    main()
