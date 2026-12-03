"""Run one independently initialized A/B pair and preserve the model evidence."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
MODEL = "gpt-6.2-astra"
EFFORT = "high"
BASELINE = "31f9ba40351f866af7c9b8946eb57db716b41ac5"
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                "output_tokens", "reasoning_output_tokens")


def git(directory, *args):
    return subprocess.check_output(["git", "-C", directory, *args])


def snapshot(directory):
    git(directory, "add", "-A", "--", "service", ":!service/.venv")
    return git(directory, "diff", "--no-ext-diff", "--cached", "--binary", "HEAD", "--", "service")


def read_events(path):
    events = []
    with path.open() as stream:
        for line in stream:
            if line.endswith("\n") and line.lstrip().startswith("{"):
                events.append(json.loads(line))
    return events


def permissions(restricted, review):
    base = ":read-only" if review else ":workspace"
    options = ["-c", f'permissions.study-pilot.extends="{base}"']
    for path in restricted:
        options.extend(["-c", f'permissions.study-pilot.filesystem.{path}="deny"'])
    return options


def run_stage(checkout, evidence, restricted, name, prompt, deadline, session=None, review=False):
    (evidence / f"{name}.prompt.md").write_text(prompt)
    options = ["--json", "--ignore-user-config", "--disable", "multi_agent", "--disable", "multi_agent_v2",
               "-m", MODEL, "-c", f'model_reasoning_effort="{EFFORT}"',
               "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
               "-c", 'default_permissions="study-pilot"', *permissions(restricted, review)]
    command = ["codex", "exec", *options, "-"]
    if session:
        command = ["codex", "exec", "resume", *options, session, "-"]
    logs = evidence / f"{name}.jsonl"
    started = time.monotonic()
    timed_out = False
    environment = {**os.environ, "CONSULTATION_DB": str(checkout / "service" / "db.sqlite3"),
                   "TZ": "Europe/Moscow", "PYTHONDONTWRITEBYTECODE": "1"}
    environment.pop("_", None)
    print(f"{evidence.name} {name} started", flush=True)
    stderr_path = evidence / f"{name}.stderr.txt"
    with logs.open("w") as stdout, stderr_path.open("w") as stderr:
        child = subprocess.Popen(command, cwd=checkout, stdin=subprocess.PIPE, stdout=stdout,
                                 stderr=stderr, env=environment, start_new_session=True)
        try:
            child.communicate(prompt.encode(), timeout=max(0.1, deadline - started))
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate()

    events = read_events(logs)
    starts = [event["thread_id"] for event in events if event.get("type") == "thread.started"]
    turns = [event.get("usage", {}) for event in events if event.get("type") == "turn.completed"]
    completed = [event.get("item", {}) for event in events if event.get("type") == "item.completed"]
    messages = [item["text"] for item in completed if item.get("type") == "agent_message" and item.get("text")]
    diagnostics = stderr_path.read_text(errors="replace")
    environment_failed = "panicked at" in diagnostics and "library/std/src/env.rs" in diagnostics
    status = "ok" if child.returncode == 0 and turns and messages else "incomplete"
    if timed_out:
        status = "timeout"
    if environment_failed:
        status = "infrastructure"
    result = {"stage": name, "session_id": starts[-1] if starts else session,
              "elapsed_seconds": round(time.monotonic() - started, 2), "exit_code": child.returncode,
              "status": status,
              "usage_events": turns}
    if messages:
        (evidence / f"{name}.response.md").write_text(messages[-1])
    print(f"{evidence.name} {name}: {result['status']}, {result['elapsed_seconds']} s", flush=True)
    return result, messages[-1] if messages else ""


def run_workflow(mode, checkout, evidence, restricted, spec, rubric, settings, seconds):
    evidence.mkdir()
    started = time.monotonic()
    deadline = started + seconds
    result = {"mode": mode, "baseline": BASELINE, "model": MODEL, "effort": EFFORT, "stages": []}
    last_usage = {}

    def stage(name, prompt, *, session=None, review=False):
        summary, message = run_stage(checkout, evidence, restricted, name, prompt, deadline, session, review)
        result["stages"].append(summary)
        if summary["status"] != "ok" or not summary["session_id"]:
            raise RuntimeError(f"Этап {name} завершился со статусом {summary['status']}")
        session_id = summary["session_id"]
        previous = last_usage.get(session_id, dict.fromkeys(TOKEN_FIELDS, 0))
        current = summary["usage_events"][-1]
        summary["usage_delta"] = {
            field: current[field] - previous[field]
            if isinstance(current.get(field), int) and isinstance(previous.get(field), int)
            and current[field] >= previous[field] else None for field in TOKEN_FIELDS
        }
        last_usage[session_id] = current
        return session_id, message

    try:
        plan = f"""Работай самостоятельно с локальной копией сервиса в service/. Изучи исходный проект,
        затем составь короткий план реализации задания. На этом этапе подготовь только план в ответе.
        Окружение Python находится в service/.venv. Общие условия приведены ниже.\n\n{settings}\n\n{spec}"""
        developer, _ = stage("01-plan", plan, review=True)
        implementation = f"""Реализуй доработку по ТЗ. Используй имеющиеся базовые проверки и синтетические данные.
        Сохрани исходные тесты и их ожидаемые результаты.
        Напиши, какие пункты реализовал и как проверил. Ревью будет следующим этапом.\n\n{spec}"""
        implementing, _ = stage("02-implementation", implementation, session=developer)
        if implementing != developer:
            raise RuntimeError("Реализация выполнена в другой сессии разработчика")
        draft = snapshot(checkout)
        (evidence / "draft.patch").write_bytes(draft)
        review_prompt = f"""Проведи ревью текущей доработки в service/ по git diff --cached и ТЗ ниже.
        Используй общую рубрику. Проверь публичное поведение, регрессии, права и целостность данных.
        Верни конкретные замечания и укажи, какие из них обязательны. Действия этого этапа ограничены чтением и проверкой.\n\n{settings}\n\n{rubric}\n\n{spec}"""
        reviewer, notes = stage("03-review", review_prompt, session=developer if mode == "A" else None, review=True)
        if (mode == "A") != (reviewer == developer):
            raise RuntimeError("Сессия рецензента расходится с назначенным режимом")
        if snapshot(checkout) != draft:
            raise RuntimeError("Во время ревью изменился снимок сервиса")
        revision = f"""Внеси один раунд правок для выполнения ТЗ на основе замечаний ниже.
        Проверь результат штатными проверками. В конце кратко перечисли изменения и исход проверок.\n\n{notes}\n\n{spec}"""
        corrected, _ = stage("04-revision", revision, session=developer)
        if corrected != developer:
            raise RuntimeError("Правки выполнены в другой сессии разработчика")
        result["status"] = "completed"
    except RuntimeError as error:
        result.update(status="incomplete", issue=str(error))
    finally:
        (evidence / "final.patch").write_bytes(snapshot(checkout))
        result["elapsed_seconds"] = round(time.monotonic() - started, 2)
        deltas = [stage_result.get("usage_delta", {}) for stage_result in result["stages"]]
        result["token_totals"] = {
            field: sum(delta[field] for delta in deltas)
            if deltas and all(isinstance(delta.get(field), int) for delta in deltas) else None
            for field in TOKEN_FIELDS
        }
        (evidence / "run.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--rubric", type=Path, help="optional separate review rubric")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--first-mode", choices=("A", "B"), default="A")
    parser.add_argument("--retry-mode", choices=("A", "B"), help="replace one archived infrastructure attempt")
    parser.add_argument("--limit-seconds", type=int, default=600)
    args = parser.parse_args()
    spec, settings = (path.read_text() for path in (args.spec, args.settings))
    if args.rubric:
        rubric = args.rubric.read_text()
    else:
        settings, section, rubric = settings.partition("\n## Общая рубрика ревью")
        if not section:
            parser.error("The common brief must include the review rubric or accept --rubric")
    order = (args.first_mode, "B" if args.first_mode == "A" else "A")
    expected = {"task": args.spec.stem, "order": list(order), "limit_seconds": args.limit_seconds, "baseline": BASELINE}
    if args.retry_mode:
        metadata = json.loads((args.output / "pair.json").read_text())
        archived = args.output / "infrastructure" / (args.retry_mode + "-01")
        if any(metadata.get(key) != value for key, value in expected.items()) or not archived.is_dir():
            parser.error("The retry must match the existing pair and an archived infrastructure attempt")
        order = (args.retry_mode,)
    else:
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "client-version.txt").write_bytes(subprocess.check_output(["codex", "--version"]))
        metadata = {**expected, "started_at_utc": datetime.now(timezone.utc).isoformat(), "platform": platform.platform()}
        (args.output / "pair.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    with tempfile.TemporaryDirectory(prefix="consultation-pair-") as name:
        temporary = Path(name).resolve()
        workspaces = {mode: temporary / mode for mode in ("A", "B")}
        for checkout in workspaces.values():
            subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout", ROOT, checkout], check=True)
            git(checkout, "checkout", "--quiet", "--detach", BASELINE)
            git(checkout, "remote", "remove", "origin")
            (checkout / "service" / ".venv").symlink_to(ROOT / "service" / ".venv", target_is_directory=True)

        for mode in order:
            checkout = workspaces[mode]
            sibling = workspaces["B" if mode == "A" else "A"]
            restricted = (ROOT / "study", sibling)
            run_workflow(mode, checkout, args.output / mode, restricted, spec, rubric, settings, args.limit_seconds)


if __name__ == "__main__":
    main()
