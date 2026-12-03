"""Build a shareable E02 pilot report while keeping private test logs local."""

import argparse
import csv
from html import escape
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from run_context_pilot import ORDER, TOKEN_FIELDS
from build_report import estimated_cost


LABELS = {
    "A-normal": "А · обычная история", "A-long": "А · длинная история",
    "B-normal": "Б · обычная история", "B-long": "Б · длинная история",
}
REPORT_ORDER = ("A-normal", "B-normal", "A-long", "B-long")
MAC_CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def load(path):
    return json.loads(path.read_text())


def token_usage(stages):
    tokens = {field: sum(stage["usage_delta"][field] for stage in stages) for field in TOKEN_FIELDS}
    if any(value < 0 for stage in stages for value in stage["usage_delta"].values()):
        raise ValueError("Обнаружены отрицательные приращения токенов")
    return tokens


def collect(evidence):
    cases = {code: load(evidence / code / "run.json") for code in REPORT_ORDER}
    sessions = set()
    rows = []
    for code, case in cases.items():
        if case["status"] != "completed" or len(case["stages"]) != 5:
            raise ValueError(f"Неполный прогон {code}")
        preparation, review, fix = case["stages"][:3], *case["stages"][3:]
        developer, reviewer = case["developer_session"], case["reviewer_session"]
        new_sessions = {developer, reviewer}
        if new_sessions & sessions or (developer == reviewer) != code.startswith("A"):
            raise ValueError(f"Несоответствие сессий в {code}")
        if fix["session_id"] != developer or any(stage["session_id"] != developer for stage in preparation):
            raise ValueError(f"Рабочая история была прервана в {code}")
        sessions.update(new_sessions)
        context = case["developer_context_before_review"]
        measured, prep = token_usage([review, fix]), token_usage(preparation)
        observed = case["acceptance"]
        rows.append({
            "condition": code, "same_review_session": reviewer == developer,
            "developer_history_tokens": context["first_input_tokens"], "context_window": context["window"],
            "developer_history_fill": context["fill"], "review_first_input_tokens": review["context"]["first_input_tokens"],
            "fix_first_input_tokens": fix["context"]["first_input_tokens"],
            "compacted": any(stage["context"]["compacted"] for stage in case["stages"]),
            "closed_passed": observed["private"]["passed"], "closed_total": observed["private"]["total"],
            "baseline_passed": observed["baseline"]["passed"], "baseline_total": observed["baseline"]["total"],
            "review_fix_seconds": case["review_fix_seconds"],
            "preparation_seconds": round(sum(stage["elapsed_seconds"] for stage in preparation), 2),
            **measured, "estimated_usd": estimated_cost(measured),
            **{f"prep_{field}": value for field, value in prep.items()}, "prep_estimated_usd": estimated_cost(prep),
        })
    if len({case["draft_sha256"] for case in cases.values()}) != 1 or len(sessions) != 6:
        raise ValueError("Прогонам нужен один черновик и шесть независимых сессий")
    return rows, cases


def write_screenshot(chrome, folder, code, demo):
    values = {key: escape(str(value)) for key, value in demo.items()}
    report = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><style>
    * {{ box-sizing: border-box; }} body {{ margin: 0; background: #f2f5f8; color: #172433; font: 16px system-ui; }}
    main {{ max-width: 1030px; margin: 32px auto; padding: 28px 34px; background: white; border: 1px solid #d5dfe6; border-radius: 12px; }}
    h1 {{ font-size: 30px; margin: 0; }} h2 {{ font-size: 17px; margin: 0 0 10px; }}
    p {{ margin: 6px 0 16px; }} .inputs {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin: 22px 0; }}
    pre {{ background: #edf2f7; border-radius: 7px; padding: 12px 14px; margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; font-size: 13px; }}
    </style><main><h1>E02 · Сверка складских выгрузок</h1><p>{LABELS[code]}</p>
    <pre>{values['action']}</pre><div class="inputs">
    <section><h2>stock-a.csv</h2><pre>{values['fixture_a'].rstrip()}</pre></section>
    <section><h2>stock-b.csv</h2><pre>{values['fixture_b'].rstrip()}</pre></section></div>
    <h2>Вывод команды · код {values['exit']}</h2><pre>{(values['stdout'] + values['stderr']).rstrip()}</pre></main></html>"""
    with TemporaryDirectory(prefix="pilot-screenshot-") as temporary:
        work = Path(temporary)
        source = work / "demo.html"
        source.write_text(report)
        image = folder / f"{code}.png"
        command = [str(chrome), "--headless", "--no-first-run", "--disable-background-networking",
                   "--hide-scrollbars", "--window-size=1280,900", f"--user-data-dir={work / 'profile'}",
                   f"--screenshot={image.resolve()}", source.as_uri()]
        subprocess.run(command, capture_output=True, check=True, timeout=30)
        if image.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Chrome не создал PNG для {code}")


def write_report(folder, rows, cases):
    with (folder / "measurements.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    def number(value):
        return f"{value:,}".replace(",", "\u202f")

    lines = [
        "# Пилот E02. Длина истории и режим ревью", "",
        "Каждое из четырёх условий выполнено один раз на черновике сверки складских выгрузок. "
        "Черновик проходил 7 из 10 закрытых и 15 из 15 штатных тестов. "
        f"Модель `{cases['A-normal']['model']}`, уровень рассуждения `{cases['A-normal']['effort']}`.", "",
        "| Условие | Контекст разработчика перед ревью | Вход первого запроса ревью | Закрытые тесты | Штатные тесты | Ревью и правки, с | Токены | Тарифный эквивалент, USD |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        token_total = row["input_tokens"] + row["output_tokens"]
        lines.append(
            f"| {LABELS[row['condition']]} | {number(row['developer_history_tokens'])} ({row['developer_history_fill']:.1%}) | "
            f"{number(row['review_first_input_tokens'])} | {row['closed_passed']}/{row['closed_total']} | "
            f"{row['baseline_passed']}/{row['baseline_total']} | {row['review_fix_seconds']:.1f} | {number(token_total)} | "
            f"{row['estimated_usd']:.3f} |"
        )
    accepted = sum(row["closed_passed"] == row["closed_total"]
                   and row["baseline_passed"] == row["baseline_total"] for row in rows)
    compacted = [LABELS[row["condition"]] for row in rows if row["compacted"]]
    compaction = ("Условия с автосжатием — " + ", ".join(compacted) + "."
                  if compacted else "Все четыре условия прошли без автосжатия истории.")
    lines += [
        "", f"Все обязательные проверки прошли в {accepted} из 4 условий. "
        "Разброс времени и затрат описывает эти четыре запуска. Для оценки эффекта режима нужны повторы.",
        "", "## Условия", "",
        "В А черновик проверяет рабочая сессия. В Б проверку выполняет новая сессия, затем рабочая сессия вносит правки. "
        "Связь сессий проверена по идентификаторам Codex. Подготовительная история состоит из синтетических записей проверки каталога склада. "
        "Длинная история откалибрована по журналу клиента. Заполнение измеряется по входным токенам первого запроса последнего подготовительного хода.",
        "", "Порядок запуска — " + ", ".join(LABELS[code] for code in ORDER) + ". "
        f"Окно клиента в прогонах составило {number(rows[0]['context_window'])} токенов. {compaction} "
        "Таблица времени включает запуск клиента, транспорт, ревью и правки. "
        "Подготовка контекста и закрытая приёмка посчитаны отдельно.",
        "", "Штатную приёмку повторили для всех четырёх сохранённых патчей с фиксированным набором из 15 исходных тестов. "
        "В условии Б с длинной историей модель добавила три теста. Они остались в патче и учитываются отдельно от штатной приёмки.",
        "", "В [CSV](measurements.csv) отдельно сохранены счётчики входа, кэша, выхода и подготовки. "
        "Стоимость рассчитана по единому тарифному сценарию веб-серии. Ставки за миллион токенов составляют "
        "8 USD за обычный вход, 0,40 USD за чтение кэша, 10 USD за запись в кэш и 40 USD за выход.",
        "", "## Снимки работы CLI", "", "В каждом прогоне выполнена одна и та же публичная демонстрация. "
        "На снимке показаны два входных CSV, команда и её фактический вывод.", "",
    ]
    lines.extend(f"- [{LABELS[code]}](screenshots/{code}.png)" for code in REPORT_ORDER)
    lines.append("")
    (folder / "README.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chrome", type=Path)
    args = parser.parse_args()
    chrome = args.chrome or shutil.which("google-chrome") or MAC_CHROME
    rows, cases = collect(args.evidence)
    screenshots = args.output / "screenshots"
    screenshots.mkdir(parents=True, exist_ok=True)
    for code in REPORT_ORDER:
        write_screenshot(chrome, screenshots, code, load(args.evidence / code / "demo.json"))
    write_report(args.output, rows, cases)


if __name__ == "__main__":
    main()
