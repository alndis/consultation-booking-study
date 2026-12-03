"""Refresh the shared project plan from the main-series evidence on disk."""

from html import escape
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from run_pair import ROOT


PAGE = ROOT / "План исследования.html"
TASKS = ("Отмена записи", "Перенос записи", "Фильтр по датам", "Лимит записей", "Экспорт CSV", "Пагинация")
PHASES = {"01": "планирование", "02": "реализация", "03": "ревью", "04": "правки"}
OPEN = "<!-- main-progress-start -->"
CLOSE = "<!-- main-progress-end -->"


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def task_status(task):
    attempts = sorted((ROOT / "study" / "runs" / "main" / task).glob("R??/[AB]"))
    done = accepted = 0
    pending = []
    for path in attempts:
        verdict = read_json(path / "evaluation.json").get("accepted")
        if isinstance(verdict, bool):
            done += 1
            accepted += verdict
            continue
        mode = "А" if path.name == "A" else "Б"
        finished_work = read_json(path / "run.json").get("status")
        prompts = sorted(path.glob("*.prompt.md"))
        stage = PHASES.get(prompts[-1].name[:2], "подготовка") if prompts else "подготовка"
        if finished_work:
            stage = "ожидает приёмки"
        pending.append(f"{path.parent.name}, {mode} — {stage}")
    status = " · ".join(pending) if pending else "Завершено" if done == 6 else "Частично завершено" if done else "В очереди"
    return done, accepted, status


def main():
    rows = []
    total = passed = 0
    for number, name in enumerate(TASKS, 1):
        task = f"T{number:02}"
        done, accepted, status = task_status(task)
        total += done
        passed += accepted
        rows.append(f'<tr><th scope="row">{task} {escape(name)}</th><td>{done} из 6</td>'
                    f'<td>{accepted}</td><td>{escape(status)}</td></tr>')
    overview = f'Пилот завершён, 2 из 2. Проверено {total} из 36 основных прогонов, принято {passed}.'
    heading = "Основная серия завершена." if total == 36 else "Основная серия."
    body = "\n".join([
        OPEN, f'<p><strong>{heading}</strong> {overview}</p>',
        '<table class="progress-table" aria-label="Прогресс основной серии">',
        '<thead><tr><th scope="col">Задача</th><th scope="col">Проверено</th>'
        '<th scope="col">Принято</th><th scope="col">Статус</th></tr></thead>',
        '<tbody>', *rows, '</tbody>', '</table>', CLOSE,
    ])
    original = PAGE.read_text()
    if original.count(OPEN) != 1 or original.count(CLOSE) != 1:
        raise RuntimeError("В плане должен быть один раздел прогресса")
    updated = re.sub(re.escape(OPEN) + r'.*?' + re.escape(CLOSE), lambda match: body, original, flags=re.DOTALL)
    updated, count = re.subn(r'(?<=id="main-progress-count">)\d+ из 36', f'{total} из 36', updated)
    if count != 1:
        raise RuntimeError("В плане должен быть один счётчик основной серии")
    if updated != original:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=PAGE.parent, delete=False) as handle:
            handle.write(updated)
            temp = Path(handle.name)
        temp.chmod(PAGE.stat().st_mode & 0o777)
        os.replace(temp, PAGE)
        print(overview)


if __name__ == "__main__":
    main()
