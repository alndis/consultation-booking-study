"""Build the self-contained result report and a machine-readable run table."""

import base64
import csv
from decimal import Decimal
from html import escape
from pathlib import Path
from statistics import mean, median

from run_pair import BASELINE, ROOT
from run_series import SERIES, ordered_pairs, read
from update_progress import TASKS


REPORT = ROOT / "study" / "Результаты основной серии.html"
CSV = ROOT / "study" / "Замеры основной серии.csv"
RATES = tuple(Decimal(value) for value in ("8", "0.40", "10", "40"))
TOKENS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens")
MODE = {"A": "А", "B": "Б"}
STAGE = {"01": "План", "02": "Реализация", "03": "Ревью", "04": "Правки"}
MISSING = "—"


def fmt(value, decimals=0):
    if value is None:
        return MISSING
    return f"{value:,.{decimals}f}".replace(",", "\u202f").replace(".", ",")


def estimated_cost(tokens):
    values = [tokens.get(field) for field in TOKENS[:4]]
    if any(value is None for value in values):
        return None
    inbound, cached, writes, outbound = values
    uncached = inbound - cached - writes
    if uncached < 0:
        return None
    return sum(rate * count for rate, count in zip(RATES, (uncached, cached, writes, outbound))) / 1_000_000


def collect():
    records = []
    sessions = set()
    for task, repeat, first in ordered_pairs():
        folder = SERIES / task / repeat
        pair = read(folder / "pair.json")
        assert pair["task"] == task and pair["baseline"] == BASELINE and pair["limit_seconds"] == 900
        assert pair["order"][0] == first
        for mode in pair["order"]:
            path = folder / mode
            run = read(path / "run.json")
            verdict = read(path / "evaluation.json")
            accept = read(path / "acceptance.json") if (path / "acceptance.json").is_file() else {}
            browser = read(path / "browser.json") if (path / "browser.json").is_file() else {}
            quality = read(path / "quality.json") if (path / "quality.json").is_file() else {}
            ids = {stage["session_id"] for stage in run["stages"] if stage["session_id"]}
            assert not ids & sessions
            sessions.update(ids)
            assert run["model"] == "gpt-6.2-astra" and run["effort"] == "high" and run["baseline"] == BASELINE
            if run["status"] == "completed":
                assert len(run["stages"]) == 4 and len(ids) == (1 if mode == "A" else 2)
                for field, total in run["token_totals"].items():
                    if total is not None:
                        assert total == sum(stage["usage_delta"][field] for stage in run["stages"])
            records.append({"task": task, "repeat": repeat, "mode": mode, "path": path, "run": run,
                            "accepted": verdict["accepted"], "acceptance": accept, "browser": browser,
                            "quality": quality, "cost": estimated_cost(run["token_totals"]),
                            "screenshots": browser.get("screenshots", []),
                            "started_at_utc": pair["started_at_utc"], "first_mode": first})
    assert len(records) == 36
    return records


def token_sum(record):
    fields = record["run"]["token_totals"]
    if fields["input_tokens"] is not None and fields["output_tokens"] is not None:
        return fields["input_tokens"] + fields["output_tokens"]
    return None


def describe(records):
    counted = [r for r in records if r["accepted"] is not None]
    success = sum(r["accepted"] is True for r in counted)
    durations = [r["run"]["elapsed_seconds"] for r in counted]
    tokens = [token_sum(r) for r in counted]
    costs = [r["cost"] for r in counted]
    complete_cost = sum(costs) if costs and None not in costs else None
    all_tokens = tokens and None not in tokens
    all_quality = counted and all(r["quality"].get("status") == "ok" for r in counted)
    return {"success": success, "n": len(counted), "duration": median(durations) if durations else None,
            "duration_mean": mean(durations) if durations else None,
            "duration_range": (min(durations), max(durations)) if durations else None,
            "tokens": median(tokens) if all_tokens else None,
            "tokens_mean": mean(tokens) if all_tokens else None,
            "tokens_range": (min(tokens), max(tokens)) if all_tokens else None,
            "total_tokens": sum(tokens) if all_tokens else None,
            "cost": complete_cost, "cost_per_accepted": complete_cost / success if complete_cost is not None and success else None,
            "general": sum(r["quality"]["added_general"] for r in counted) if all_quality else None,
            "security": sum(r["quality"]["added_security"] for r in counted) if all_quality else None}


def write_csv(records):
    columns = ("task", "repeat", "mode", "first_mode", "started_at_utc", "accepted", "workflow_status", "acceptance_status",
               "base_passed", "criteria_passed", "criteria_total", "elapsed_seconds", *TOKENS, "estimated_usd",
               "ruff_general", "ruff_security", "screenshots", "evidence")
    with CSV.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for record in records:
            run, acceptance, quality = (record[k] for k in ("run", "acceptance", "quality"))
            writer.writerow({**{k: record[k] for k in columns[:6]}, "workflow_status": run["status"],
                             "acceptance_status": acceptance.get("status"), "elapsed_seconds": run["elapsed_seconds"],
                             "base_passed": sum(v["status"] == "passed" for v in acceptance.get("base", {}).values()),
                             "criteria_passed": sum(v["status"] == "passed" for v in acceptance.get("criteria", {}).values()),
                             "criteria_total": len(acceptance.get("criteria", {})), **run["token_totals"],
                             "estimated_usd": record["cost"], "ruff_general": quality.get("added_general"),
                             "ruff_security": quality.get("added_security"), "screenshots": len(record["screenshots"]),
                             "evidence": record["path"].relative_to(REPORT.parent).as_posix()})


def table(headers, rows):
    header = "".join(f'<th scope="col">{escape(x)}</th>' for x in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>'


def details(record):
    task, repeat, mode = (record[k] for k in ("task", "repeat", "mode"))
    identifier = f"{task}-{repeat}-{MODE[mode]}"
    run = record["run"]
    path = record["path"]
    verdict = "принято" if record["accepted"] is True else "отклонено" if record["accepted"] is False else "пропуск"
    rows = [(STAGE[stage["stage"][:2]], fmt(stage["elapsed_seconds"], 2),
             *(fmt(stage.get("usage_delta", {}).get(field)) for field in TOKENS)) for stage in run["stages"]]
    evidence = []
    for shot in record["screenshots"]:
        image = path / shot["file"]
        caption = escape(shot["caption"])
        encoded = base64.b64encode(image.read_bytes()).decode()
        evidence.append(f'<figure><img width="1280" height="900" loading="lazy" src="data:image/png;base64,{encoded}" alt="{caption}"><figcaption>{caption}</figcaption></figure>')
    links = []
    for filename, title in (("acceptance.json", "Приёмка"), ("run.json", "Счётчики и сессии"),
                            ("quality.json", "Анализатор"), ("browser.json", "Браузер"),
                            ("final.patch", "Патч"), ("export.csv", "Файл из сервиса")):
        file = path / filename
        if file.is_file():
            links.append(f'<a href="{escape(file.relative_to(REPORT.parent).as_posix())}">{title}</a>')
    unresolved = [key for key, check in record["acceptance"].get("criteria", {}).items() if check["status"] != "passed"]
    result = f"Критерии с отказом или блокировкой — {escape(', '.join(unresolved))}." if unresolved else ""
    issue = record["browser"].get("issue", "").splitlines()[0] if record["browser"].get("issue") else ""
    hint = f"<p>{escape(issue)}</p>" if issue else ""
    return (f'<details><summary>{identifier} · {verdict} · {fmt(run["elapsed_seconds"], 2)} с · {fmt(token_sum(record))} токенов</summary>'
            f'<p>{result} {" · ".join(links)}</p>'
            f'{table(("Этап", "Секунды", "Вход", "Кэш входа", "Запись в кэш", "Выход", "Рассуждения"), rows)}'
            f'<div class="shots">{"".join(evidence)}</div>{hint}</details>')


def incident_table():
    paths = sorted([*SERIES.glob("T*/R*/infrastructure/*"), *SERIES.glob("T*/interruptions/*")])
    if not paths:
        return ""
    rows = []
    for path in paths:
        attempt = read(path / "run.json") if (path / "run.json").is_file() else {}
        incident = read(path / "incident.json") if (path / "incident.json").is_file() else {}
        label = "Прервана при остановке серии" if path.parent.name == "interruptions" else "Инфраструктурный сбой"
        if incident.get("reason", "").startswith("CLI shell failed"):
            label = "Ошибка исполнителя команд при чтении окружения"
        fields = attempt.get("token_totals", {})
        duration = attempt.get("elapsed_seconds")
        tokens = fields.get("input_tokens"), fields.get("output_tokens")
        rows.append((path.relative_to(SERIES).as_posix(), label, fmt(duration, 2),
                     fmt(sum(tokens) if None not in tokens else None)))
    return ("<h2>Инфраструктурные попытки</h2>"
            "<p>После пилота исполнитель команд начал аварийно завершаться при чтении служебной переменной с путём к Python. "
            "Проблему подтвердили журналы запуска. Исправили окружение и перезапустили затронутые слоты с базового коммита. "
            "Первичные журналы сохранены отдельно. Они исключены из сравнительных замеров. Прочерк означает отсутствие полного замера.</p>"
            + table(("Архив", "Причина", "Секунды", "Измеренные токены"), rows))


def write_html(records):
    modes = {mode: describe([r for r in records if r["mode"] == mode]) for mode in "AB"}
    pairs = [(next(r for r in records if (r["task"], r["repeat"], r["mode"]) == (t, p, "A")),
              next(r for r in records if (r["task"], r["repeat"], r["mode"]) == (t, p, "B"))) for t, p, _ in ordered_pairs()]
    duration_delta = [b["run"]["elapsed_seconds"] - a["run"]["elapsed_seconds"] for a, b in pairs
                      if a["accepted"] is not None and b["accepted"] is not None]
    token_delta = [token_sum(b) - token_sum(a) for a, b in pairs if a["accepted"] is not None and b["accepted"] is not None
                   and token_sum(a) is not None and token_sum(b) is not None]
    totals = [(MODE[mode], f'{data["success"]} из {data["n"]}', fmt(data["duration"], 2), fmt(data["tokens"]),
               fmt(data["total_tokens"]), fmt(data["cost"], 2), fmt(data["cost_per_accepted"], 2),
               f'{fmt(data["general"])} / {fmt(data["security"])}') for mode, data in modes.items()]
    spread = [(MODE[mode], fmt(data["duration_mean"], 2), "–".join(fmt(x, 2) for x in data["duration_range"]) if data["duration_range"] else MISSING,
               fmt(data["tokens_mean"]), "–".join(fmt(x) for x in data["tokens_range"]) if data["tokens_range"] else MISSING)
              for mode, data in modes.items()]
    billing = {}
    for mode in "AB":
        reports = [r["run"]["token_totals"] for r in records if r["mode"] == mode and r["accepted"] is not None]
        fields = {field: sum(report[field] for report in reports)
                  if reports and all(isinstance(report[field], int) for report in reports) else None for field in TOKENS}
        inbound, cached, writes = (fields[field] for field in TOKENS[:3])
        fields["ordinary_input"] = inbound - cached - writes if None not in (inbound, cached, writes) else None
        billing[mode] = fields
    categories = [(MODE[mode], *(fmt(billing[mode][field]) for field in
                                 ("ordinary_input", "cached_input_tokens", "cache_write_input_tokens", "output_tokens"))) for mode in "AB"]
    by_task = []
    for index, name in enumerate(TASKS, 1):
        task = f"T{index:02}"
        a, b = [describe([r for r in records if (r["task"], r["mode"]) == (task, m)]) for m in "AB"]
        by_task.append((f"{task} {name}", f'{a["success"]}/{a["n"]}', f'{b["success"]}/{b["n"]}',
                        fmt(a["duration"], 2), fmt(b["duration"], 2), fmt(a["tokens"]), fmt(b["tokens"])))
    a, b = modes["A"], modes["B"]
    delta_sec = fmt(median(duration_delta), 2) if duration_delta else MISSING
    delta_tokens = fmt(median(token_delta)) if token_delta else MISSING
    capture_count = sum(len(r["screenshots"]) for r in records)
    capture_passed = sum(r["browser"].get("status") == "passed" for r in records)
    total_accepted = a["success"] + b["success"]
    date_range = sorted({r["started_at_utc"][:10] for r in records})
    date_label = date_range[0] if len(date_range) == 1 else f"{date_range[0]} — {date_range[-1]}"
    html = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Результаты основной серии</title><style>
*{{box-sizing:border-box}} body{{margin:0;color:#182a36;background:#edf2f5;font:16px/1.55 system-ui,sans-serif}}main{{max-width:1080px;margin:0 auto;background:white;padding:2rem clamp(1rem,4vw,3rem)}}h1{{line-height:1.12;font-size:clamp(2rem,4vw,3.3rem)}}h2{{margin:2rem 0 .4rem}}p{{max-width:78ch}}a{{color:#174c89}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;margin:.5rem 0 1rem}}th,td{{padding:.5rem .7rem;border-bottom:1px solid #d5e0e8;text-align:left}}th{{background:#edf4f8}}details{{padding:.55rem .8rem;border:1px solid #d5e0e8;border-radius:.45rem;margin:.5rem 0}}summary{{cursor:pointer;font-weight:650}}.shots{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr));gap:1rem}}figure{{margin:0}}img{{display:block;width:100%;height:auto;border:1px solid #d5e0e8;border-radius:.35rem}}figcaption{{font-size:.87rem;color:#374d5a}}
</style></head><body><main>
<h1>Результаты основной серии</h1>
<p>Запись на консультации · GPT‑6.2 Astra, high · {date_label} UTC. Завершена проверка {len(records)} назначенных прогонов, принято {total_accepted}. Сохранено {capture_count} фактических скриншотов. Основной браузерный сценарий подтверждён в {capture_passed} из {len(records)} прогонов.</p>
<h2>Итоги по режимам</h2>
{table(("Режим", "Принято", "Медиана, с", "Медиана токенов", "Всего токенов", "Экв. USD", "USD за принятую", "Новые Ruff E9/F и S"), totals)}
{table(("Режим", "Среднее, с", "Мин–макс, с", "Среднее токенов", "Мин–макс токенов"), spread)}
<p>Парная медиана Б минус А составила {delta_sec} с по {len(duration_delta)} парам и {delta_tokens} токенов по {len(token_delta)} парам. Режим Б занял больше времени в {sum(x > 0 for x in duration_delta)} парах и использовал меньше токенов в {sum(x < 0 for x in token_delta)} парах. Время оценивания и съёмки учтено отдельно.</p>
{table(("Режим", "Обычный вход", "Вход из кэша", "Запись в кэш", "Выход"), categories)}
<p>Тарифный эквивалент использует единый короткоконтекстный сценарий API Standard на 3 декабря 2026 года. За миллион токенов берём $8 за обычный вход, $0,40 за чтение из кэша, $10 за запись в кэш на 30 минут и $40 за выход. Это расчёт по единому тарифу за токены. <a href="https://developers.openai.com/api/docs/models/gpt-6.2-astra">Тарифы OpenAI</a>.</p>
<h2>Итоги по задачам</h2>
{table(("Задача", "Принято А", "Принято Б", "Медиана А, с", "Медиана Б, с", "Токены А", "Токены Б"), by_task)}
{incident_table()}
<h2>Текст для статьи</h2>
<p>Мы сравнили самопроверку в сессии разработчика с ревью в отдельной сессии на шести доработках веб-сервиса записи на консультации. Для каждого задания провели три независимых повтора в каждом режиме. Использовали модель GPT‑6.2 Astra с уровнем рассуждения high. Каждый прогон начинался с одной исходной версии. Оба режима получили одинаковые требования, рубрику ревью и 15 минут на планирование, реализацию, ревью и один раунд правок. Приёмку применяли к зафиксированному коду.</p>
<p>В режиме А приёмку прошли {a['success']} из {a['n']} учтённых прогонов, в режиме Б — {b['success']} из {b['n']}. Медианное время составило {fmt(a['duration'], 2)} и {fmt(b['duration'], 2)} с соответственно. Медианный расход — {fmt(a['tokens'])} и {fmt(b['tokens'])} токенов. Тарифный эквивалент одной принятой доработки составил ${fmt(a['cost_per_accepted'], 2)} и ${fmt(b['cost_per_accepted'], 2)}. Для расчёта учитывали категории токенов отдельно. Некэшированный вход составил {fmt(billing['A']['ordinary_input'])} токенов в режиме А и {fmt(billing['B']['ordinary_input'])} в режиме Б при суммировании по всем учтённым прогонам.</p>
<p>На выбранном наборе задач закрытая приёмка дала одинаковый исход в обоих режимах. Сравнение поэтому опирается на время и ресурсы, а требования безопасности описываются в границах проверенных свойств. Срабатывания Ruff по отдельным правилам учитываются как дополнительная метрика. Выводы относятся к одному сервису, шести заданиям и указанной модели. Единицей сравнения служил прогон, сгруппированный в пару по задаче и повтору.</p>
<h2>Замеры и скриншоты каждого прогона</h2>
<p>Раскройте строку для доступа к замерам по этапам, результатам приёмки, патчу и фактическим кадрам. <a href="{escape(CSV.name)}">Скачать таблицу CSV</a>.</p>
{"".join(details(record) for record in records)}
</main></body></html>'''
    REPORT.write_text(html)


if __name__ == "__main__":
    all_records = collect()
    write_csv(all_records)
    write_html(all_records)
    print(REPORT)
    print(CSV)
