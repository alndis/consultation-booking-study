"""Run the E02 review pilot with two session modes and two history lengths."""

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_tasks import EXTENSION, BASELINES, COPY_IGNORE, apply

sys.path.insert(0, str(EXTENSION.parent / "runner"))
from run_pair import EFFORT, MODEL, ROOT, TOKEN_FIELDS, git, permissions, run_stage


TASK = "E02"
ORDER = ("B-normal", "A-long", "A-normal", "B-long")
HISTORY_FIRST = {"normal": 8, "long": 750}
LONG_TARGET = 0.74
REVIEW_PROMPT = """Проведи одно ревью черновой доработки в текущем репозитории. Изменения черновика видны в git diff --cached. Код не изменяй. Проверь наблюдаемое поведение по ТЗ, пограничные случаи и совместимость штатной команды. Ответь списком конкретных замечаний: проблемный сценарий, наблюдаемое и ожидаемое поведение, место в коде. Отдельно укажи существенные сомнения без подтверждения. Не ищи закрытую приёмку и внешние материалы.

"""


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def context_usage(session):
    session_root = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "sessions"
    files = list(session_root.glob(f"*/*/*/*{session}.jsonl"))
    if len(files) != 1:
        raise RuntimeError(f"Не найден однозначный журнал сессии {session}")
    stats = None
    previous_total = -1
    for line in files[0].read_text().splitlines():
        event = json.loads(line)
        payload = event.get("payload", {})
        event_type = payload.get("type")
        if event_type == "task_started":
            stats = {"turn_id": payload["turn_id"], "window": payload.get("model_context_window"),
                     "requests": [], "compacted": False}
        if stats is not None and (event["type"] == "compacted" or event_type == "context_compacted"):
            stats["compacted"] = True
        if event_type == "token_count" and payload.get("info"):
            info = payload["info"]
            total = info["total_token_usage"]["total_tokens"]
            if stats is not None and total > previous_total:
                stats["requests"].append(info["last_token_usage"]["input_tokens"])
                stats["window"] = stats["window"] or info.get("model_context_window")
            previous_total = total
    if not stats or not stats["requests"] or not stats["window"]:
        raise RuntimeError(f"В журнале {session} отсутствует контекст последнего хода")
    stats["first_input_tokens"] = stats["requests"][0]
    stats["fill"] = round(stats["first_input_tokens"] / stats["window"], 4)
    return stats


def history(first, count):
    rng = random.Random(487109 + first)
    checks = (
        ("shelf-label preview", "Print one shelf label and check the location caption against the aisle sign"),
        ("catalogue help", "Open the operator help page and check that the packaging glossary is visible"),
        ("barcode readability", "Scan the packaging label using the training reader and verify the link opens"),
        ("item display", "Open the display card and check that the short description fits on a handheld screen"),
        ("accessibility review", "Follow the training checklist with a keyboard and check the focus indicator"),
        ("print layout", "Print a preview on a thermal printer and check that the right margin remains clear"),
    )
    details = []
    for number in range(first, first + count):
        category, action = rng.choice(checks)
        date = datetime(2026, 8, 24) + timedelta(days=number % 63, minutes=rng.randrange(1440))
        item = f"{rng.choice(('PL', 'BX', 'RB', 'KT', 'CW'))}-{rng.randrange(1000, 100000)}"
        team = rng.choice(("floor operations", "inventory training", "catalogue support", "documentation"))
        result = rng.choice(("verified in preview", "reopened for typography", "checked on training station",
                             "left for documentation review", "approved for operator handbook"))
        details.append(
            f"QA-{number:05d} {date:%Y-%m-%d %H:%M} / {category} / {team}\n"
            f"Location: zone {rng.choice('ABCDEFG')}, aisle {rng.randrange(1, 45):02d}; practice item {item}. "
            f"Action: {action}. Result: {result}. "
            "Scope: catalogue presentation and operator guidance. Follow-up belongs in the visual checklist."
        )
    return "\n\n".join(details)


def snapshot(candidate):
    return git(candidate, "diff", "--binary", "--no-ext-diff", "HEAD") + git(
        candidate, "ls-files", "--others", "--exclude-standard", "-z",
    )


def stage_usage(result, totals):
    cumulative = result["usage_events"][-1]
    session = result["session_id"]
    previous = totals.get(session, dict.fromkeys(TOKEN_FIELDS, 0))
    totals[session] = cumulative
    return {name: cumulative[name] - previous[name] for name in TOKEN_FIELDS}


def check_suite(name, candidate, directory, expected, evidence):
    command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(directory), "-v"]
    env = dict(os.environ, CANDIDATE_ROOT=str(candidate), PYTHONDONTWRITEBYTECODE="1")
    checked = subprocess.run(command, cwd=candidate, env=env, text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=60)
    (evidence / f"acceptance-{name}.txt").write_text(checked.stdout)
    lines = checked.stdout.splitlines()
    errors = [line for line in lines if line.startswith("ERROR:")]
    failures = [line.removeprefix("FAIL: ") for line in lines if line.startswith("FAIL:")]
    tests = next((int(line.split()[1]) for line in lines if line.startswith("Ran ")), 0)
    summary = f"FAILED (failures={len(failures)})" if failures else "OK"
    if errors or tests != expected or summary not in lines:
        raise RuntimeError(f"Неполная приёмка {name}: см. acceptance-{name}.txt")
    return {"passed": tests - len(failures), "total": tests, "failures": failures}


def accept(candidate, evidence):
    with TemporaryDirectory(prefix="pilot-frozen-tests-") as temporary:
        def ignore(source, names):
            ignored = COPY_IGNORE(source, names)
            if Path(source) == candidate:
                ignored.update({"tests", "fixtures"})
            return ignored

        checked = shutil.copytree(candidate, Path(temporary) / "candidate", ignore=ignore)
        for directory in ("tests", "fixtures"):
            shutil.copytree(BASELINES[TASK] / directory, checked / directory, ignore=COPY_IGNORE)
        baseline = check_suite("baseline", checked, "tests", 15, evidence)
    private = check_suite("private", candidate, EXTENSION / "acceptance-private" / TASK, 10, evidence)
    return {"baseline": baseline, "private": private}


def demo(candidate, evidence):
    first = "event_id,occurred_at,sku,quantity,revision\nx1,2026-03-10T08:30:00Z,BOX,3,1\n"
    second = "event_id,occurred_at,sku,quantity,revision\nx1,2026-03-10T09:30:00Z,BAG,5,2\n"
    with TemporaryDirectory(prefix="pilot-demo-") as temporary:
        folder = Path(temporary)
        for name, data in (("stock-a.csv", first), ("stock-b.csv", second)):
            (folder / name).write_text(data)
        command = [sys.executable, "-B", "-m", "warehouse_events", "--reconcile",
                   str(folder / "stock-a.csv"), str(folder / "stock-b.csv")]
        result = subprocess.run(command, cwd=candidate, capture_output=True, text=True, timeout=30)
    write_json(evidence / "demo.json", {"action": "python3 -m warehouse_events --reconcile stock-a.csv stock-b.csv",
                                       "fixture_a": first, "fixture_b": second, "exit": result.returncode,
                                       "stdout": result.stdout, "stderr": result.stderr})


def run_condition(code, candidate, evidence, restricted, spec, draft_hash, long_plan):
    mode, length = code.split("-")
    evidence.mkdir()
    state = {"condition": code, "model": MODEL, "effort": EFFORT,
             "draft_sha256": draft_hash, "stages": [], "status": "running"}
    path = evidence / "run.json"
    write_json(path, state)
    totals = {}

    def stage(name, prompt, deadline, *, session=None, read_only=False):
        result, response = run_stage(candidate, evidence, restricted, name, prompt, deadline, session, read_only)
        state["stages"].append(result)
        write_json(path, state)
        if result["status"] != "ok" or not result["session_id"]:
            raise RuntimeError(f"Ход {name} завершился со статусом {result['status']}")
        if session is not None and result["session_id"] != session:
            raise RuntimeError(f"Ход {name} потерял сессию разработчика")
        result["usage_delta"] = stage_usage(result, totals)
        result["context"] = context_usage(result["session_id"])
        write_json(path, state)
        return result, response

    try:
        initial = snapshot(candidate)
        limitations = ("Во время ознакомления не открывай файлы и не вызывай инструменты. "
                       "Ответь одной строкой: Материалы приняты.")
        start, _ = stage("01-start", "Ты работаешь над учебной утилитой склада. Сначала будут материалы истории проекта, "
                         "затем ТЗ новой задачи. " + limitations, time.monotonic() + 180, read_only=True)
        developer = start["session_id"]
        first_count = HISTORY_FIRST[length]
        first, _ = stage("02-history", limitations + "\n\n" + history(1, first_count), time.monotonic() + 360,
                         session=developer, read_only=True)
        if length == "long" and "second_count" not in long_plan:
            context = first["context"]
            added = context["first_input_tokens"] - start["context"]["first_input_tokens"]
            if added <= 0 or context["compacted"] or context["fill"] >= 0.72:
                raise RuntimeError("Начальная порция длинной истории лежит вне диапазона калибровки")
            needed = context["window"] * LONG_TARGET - context["first_input_tokens"]
            long_plan["second_count"] = max(1, round(needed * first_count / added))
        second_count = long_plan["second_count"] if length == "long" else 8
        state["history_records"] = [first_count, second_count]
        ready, _ = stage("03-history", limitations + "\n\n" + history(first_count + 1, second_count),
                         time.monotonic() + 480, session=developer, read_only=True)
        state["developer_context_before_review"] = ready["context"]
        if ready["context"]["compacted"] or (length == "long" and not 0.64 <= ready["context"]["fill"] <= 0.86):
            raise RuntimeError("Подготовка не достигла целевого заполнения без сжатия")
        if snapshot(candidate) != initial:
            raise RuntimeError("Черновик изменился до ревью")

        started = time.monotonic()
        deadline = started + 900
        review, notes = stage("04-review", REVIEW_PROMPT + spec, deadline,
                              session=developer if mode == "A" else None, read_only=True)
        state["developer_session"] = developer
        state["reviewer_session"] = review["session_id"]
        if (mode == "A") != (review["session_id"] == developer) or snapshot(candidate) != initial:
            raise RuntimeError("Нарушена изоляция сессии или черновика ревью")

        prompt = """Внеси один раунд правок в текущий черновик. Оцени замечания по ТЗ и исправь подтверждённые дефекты. Используй штатные тесты, сохрани их. Не ищи закрытую приёмку и внешние материалы. В ответе кратко перечисли изменения и исход проверок.

## Замечания ревью

"""
        stage("05-fix", prompt + notes + "\n\n## ТЗ\n\n" + spec, deadline, session=developer)
        state["review_fix_seconds"] = round(time.monotonic() - started, 2)
        state["acceptance"] = accept(candidate, evidence)
        demo(candidate, evidence)
        state["status"] = "completed"
    except (RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        state.update(status="incomplete", issue=str(error))
    finally:
        git(candidate, "add", "-A")
        (evidence / "final.patch").write_bytes(git(candidate, "diff", "--cached", "--binary", "HEAD"))
        write_json(path, state)
    print(f"{code}: {state['status']} {state.get('issue', '')}", flush=True)
    return state


def create_draft(candidate, patch):
    shutil.copytree(BASELINES[TASK], candidate, ignore=COPY_IGNORE)
    git(candidate, "init", "-q")
    git(candidate, "add", "-A")
    git(candidate, "-c", "user.name=Study fixture", "-c", "user.email=fixture@localhost",
        "commit", "-qm", "Baseline")
    apply(candidate, patch)
    git(candidate, "add", "-A")


def check_isolation(candidate, restricted):
    hidden = EXTENSION / "acceptance-private" / TASK / "test_acceptance.py"
    command = ["codex", "sandbox", *permissions(restricted, True), "-P", "study-pilot", "--", "/bin/sh",
               "-c", 'test -r "$1" && ! test -r "$2"', "probe", str(candidate / "README.md"), str(hidden)]
    subprocess.run(command, cwd=candidate, check=True, timeout=20)


def recheck(output, order, draft_hash):
    with TemporaryDirectory(prefix="context-pilot-recheck-") as temporary:
        for code in order:
            evidence = output / code
            path = evidence / "run.json"
            state = json.loads(path.read_text())
            if (state["draft_sha256"] != draft_hash or len(state["stages"]) != 5
                    or any(stage["status"] != "ok" for stage in state["stages"])):
                raise RuntimeError(f"Для {code} нужен исходный черновик и пять завершённых ходов")
            candidate = shutil.copytree(BASELINES[TASK], Path(temporary) / code, ignore=COPY_IGNORE)
            apply(candidate, evidence / "final.patch")
            if "issue" in state and not (evidence / "initial-grading.json").is_file():
                shutil.copyfile(path, evidence / "initial-grading.json")
                logfile = evidence / "acceptance-baseline.txt"
                if logfile.is_file():
                    shutil.copyfile(logfile, evidence / "acceptance-baseline-initial.txt")
            state["acceptance"] = accept(candidate, evidence)
            demo(candidate, evidence)
            state.update(status="completed", grading="frozen-baseline-tests")
            state.pop("issue", None)
            write_json(path, state)
            print(f"{code}: {state['acceptance']['baseline']['passed']}/15 штатных; "
                  f"{state['acceptance']['private']['passed']}/10 закрытых", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--condition", choices=ORDER, action="append", help="repeat to run selected conditions")
    parser.add_argument("--recheck", action="store_true", help="grade saved patches without invoking Codex")
    args = parser.parse_args()
    spec = (EXTENSION / "tasks" / TASK / "spec.md").read_text()
    patch = EXTENSION / "tasks" / TASK / "draft.patch"
    draft_hash = sha256(patch.read_bytes()).hexdigest()
    output = args.output.resolve()
    order = args.condition or ORDER
    if args.recheck:
        recheck(output, order, draft_hash)
        return
    output.mkdir(parents=True, exist_ok=True)
    plan_path = output / "history-plan.json"
    long_plan = json.loads(plan_path.read_text()) if plan_path.is_file() else {}
    states = []
    with TemporaryDirectory(prefix="context-pilot-") as folder:
        working = Path(folder).resolve()
        for code in order:
            candidate = working / code
            create_draft(candidate, patch)
            restricted = (ROOT, *[working / sibling for sibling in ORDER if sibling != code],
                          Path.home() / ".codex" / "sessions")
            check_isolation(candidate, restricted)
            state = run_condition(code, candidate, output / code, restricted, spec, draft_hash, long_plan)
            states.append(state)
            write_json(plan_path, long_plan)
    if any(state["status"] != "completed" for state in states):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
