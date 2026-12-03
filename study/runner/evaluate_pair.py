"""Evaluate frozen A/B patches and capture the documented browser scenarios."""

import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import sync_playwright

from quality import scan, write_comparison
from run_pair import BASELINE, ROOT, git


PYTHON = ROOT / "service" / ".venv" / "bin" / "python"
PRIVATE = ROOT / "study" / "acceptance-private"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
SCENES = {
    "T01": ("/student/", "anna", "T01-AC01", "Анна открыла свою запись на 10:30."),
    "T02": ("/student/", "anna", "T02-AC02", "Анна открыла запись на 10:30 перед переносом."),
    "T03": ("/slots/", "anna", "T03-AC02", "Анна открыла расписание на несколько дней."),
    "T04": ("/slots/", "anna", "T04-AC02", "Анна открыла свободный слот на 14:00."),
    "T05": ("/student/", "anna", "T05-AC01", "Анна открыла свой список записей перед выгрузкой."),
    "T06": ("/teacher/", "maria", "T06-AC03", "Мария открыла первую страницу кабинета."),
}


def wait_for_http(address, process):
    client = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with client.open(address + "/login/", timeout=0.5) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Локальная форма входа не открылась")


def times(page):
    return [value.strip() for value in page.locator("time").all_text_contents()]


def submit(form):
    form.locator('button[type="submit"], button:not([type]), input[type="submit"]').first.click()


def perform_scene(page, address, task, day, evidence):
    if task == "T01":
        submit(page.locator('form[action$="/cancel/"]'))
        if "10:30" in times(page):
            raise RuntimeError("Запись на 10:30 осталась в личном списке после отправки формы")
        page.goto(address + "/slots/")
        if "10:30" not in times(page):
            raise RuntimeError("В расписании не отображается освобождённый слот на 10:30")
        return "Анна освободила слот на 10:30."

    if task == "T02":
        form = page.locator('form[action$="/move/"]')
        selection = form.locator('select[name="slot"]')
        option = selection.locator("option").filter(has_text="14:00")
        selection.select_option(value=option.get_attribute("value"))
        submit(form)
        if times(page) != ["14:00"]:
            raise RuntimeError("После переноса в кабинете ожидается одна встреча на 14:00")
        return "Анна перенесла встречу с 10:30 на 14:00."

    if task == "T03":
        bound = (day + timedelta(days=1)).isoformat()
        start_field = 'input[name="from"]:not([type="hidden"])'
        end_field = 'input[name="to"]:not([type="hidden"])'
        form = page.locator("form").filter(has=page.locator(start_field))
        form.locator(start_field).fill(bound)
        form.locator(end_field).fill(bound)
        submit(form)
        if times(page) != ["10:30", "14:00"]:
            raise RuntimeError("За выбранный день ожидаются только слоты на 10:30 и 14:00")
        return "Анна отфильтровала слоты по одной московской дате."

    if task == "T04":
        with page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/book/")) as response:
            submit(page.locator('form[action$="/book/"]'))
        notice = page.locator('[role="alert"], [role="status"]').filter(
            has_text=re.compile(r"\b(?:3|три|тр[её]х|тр[её]м|тремя)\b", re.I))
        if response.value.status != 409 or not notice.first.is_visible():
            raise RuntimeError("Ожидался отказ 409 с видимым сообщением о лимите в три записи")
        return "Четвёртая попытка Анны отклонена по лимиту."

    if task == "T05":
        with page.expect_download() as downloaded:
            page.locator('a[href$="bookings.csv"]').click()
        download = downloaded.value
        download.save_as(evidence / "export.csv")
        return f"Анна скачала файл {download.suggested_filename}. Копия файла сохранена как export.csv."

    page.locator('a[href*="page=2"]').first.click()
    if times(page) != ["14:00", "15:00"] or not page.locator('a[href*="page=1"]').first.is_visible():
        raise RuntimeError("На второй странице ожидаются две последние записи и ссылка назад")
    return "Мария видит две последние записи на второй странице."


def capture(service, evidence, work, task):
    database = work / "scene.sqlite3"
    path, username, criterion, before = SCENES[task]
    role = "teacher" if username == "maria" else "student"
    result = {"task": task, "viewport": {"width": 1280, "height": 900}, "screenshots": [],
              "role": role, "criterion": criterion}
    started = time.monotonic()
    try:
        scene = subprocess.run([PYTHON, PRIVATE / "scene.py", "--service", service, "--task", task, "--db", database],
                               capture_output=True, text=True, timeout=30)
        (evidence / "scene.log").write_text(scene.stdout + scene.stderr)
        if scene.returncode:
            raise RuntimeError("Не удалось подготовить базу для скриншота")
        password = re.search(r"Пароль:\s*(\S+)", scene.stdout)
        fixture_day = re.search(r"\bD=(\d{4}-\d{2}-\d{2})\b", scene.stdout)
        if password is None or fixture_day is None:
            raise RuntimeError("В выводе сценария требуется дата фикстуры и пароль синтетического аккаунта")
        result["fixture_date_moscow"] = fixture_day.group(1)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        address = f"http://127.0.0.1:{port}"
        env = {**os.environ, "CONSULTATION_DB": str(database), "TZ": "Europe/Moscow"}
        with (evidence / "browser-server.log").open("w") as log:
            server = subprocess.Popen([PYTHON, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
                                      cwd=service, env=env, stdout=log, stderr=log)
            try:
                wait_for_http(address, server)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=CHROME)
                    result["browser"] = browser.version
                    page = browser.new_page(viewport=result["viewport"])
                    page.set_default_timeout(5000)
                    page.on("dialog", lambda dialog: dialog.accept())
                    try:
                        page.goto(address + "/login/")
                        page.locator('input[name="username"]').fill(username)
                        page.locator('input[name="password"]').fill(password.group(1))
                        page.locator('button[type="submit"]').click()
                        page.goto(address + path)
                        screenshot(page, evidence, result, "01-before.png", before)
                        after = perform_scene(page, address, task, date.fromisoformat(fixture_day.group(1)), evidence)
                        screenshot(page, evidence, result, "02-after.png", after + f" Критерий {criterion}.")
                        result["status"] = "passed"
                    except Exception:
                        screenshot(page, evidence, result, "02-observed.png", f"Фактический экран при остановке сценария {criterion}.")
                        raise
                    finally:
                        browser.close()
            finally:
                server.terminate()
                server.wait(timeout=10)
    except Exception as error:
        result.update(status="incomplete", issue=str(error))
    result["seconds"] = round(time.monotonic() - started, 3)
    (evidence / "browser.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return result


def screenshot(page, evidence, result, name, caption):
    page.screenshot(path=evidence / name, animations="disabled")
    result["screenshots"].append({"file": name, "caption": caption, "url": page.url})


def archive_capture(evidence):
    browser = json.loads((evidence / "browser.json").read_text())
    archive = evidence / "capture-attempts"
    number = 1 + len(list(archive.glob("capture-*")))
    destination = archive / f"capture-{number:02}"
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("browser.json", "browser-server.log", "scene.log", "export.csv", *(item["file"] for item in browser["screenshots"])):
        path = evidence / name
        if path.is_file():
            path.rename(destination / name)


def evaluate(evidence, task, recapture=False):
    checks = ("acceptance.json", "browser.json", "quality.json", "evaluation.json")
    if not recapture and all((evidence / name).is_file() for name in checks):
        print(f"{evidence.name}: ранее сохранённая приёмка и доказательства", flush=True)
        return
    with tempfile.TemporaryDirectory(prefix="consultation-eval-") as name:
        work = Path(name).resolve()
        checkout = work / "candidate"
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout", ROOT, checkout], check=True)
        git(checkout, "checkout", "--quiet", "--detach", BASELINE)
        service = checkout / "service"
        baseline_scan = None if recapture else scan(service)
        patch = evidence / "final.patch"
        if patch.stat().st_size:
            git(checkout, "apply", "--index", patch)
        if recapture:
            archive_capture(evidence)
            browser = capture(service, evidence, work, task)
            summary_path = evidence / "evaluation.json"
            summary = json.loads(summary_path.read_text())
            summary["browser_status"] = browser["status"]
            summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
            print(f"{evidence.name}: повторная браузерная проверка {browser['status']}", flush=True)
            return
        write_comparison(baseline_scan, scan(service), evidence / "quality.json")
        with (evidence / "acceptance.stdout.json").open("w") as stdout, (evidence / "acceptance.stderr.txt").open("w") as stderr:
            subprocess.run([PYTHON, PRIVATE / "run.py", "--service", service, "--task", task,
                            "--output", evidence / "acceptance.json"], stdout=stdout, stderr=stderr, timeout=120)
        acceptance = json.loads((evidence / "acceptance.json").read_text())
        browser = capture(service, evidence, work, task)
        run_path = evidence / "run.json"
        workflow = json.loads(run_path.read_text())["status"] if run_path.is_file() else None
        accepted = None if workflow is None else workflow == "completed" and acceptance["status"] == "passed"
        summary = {"task": task, "mode": evidence.name, "workflow_status": workflow,
                   "acceptance_status": acceptance["status"], "browser_status": browser["status"],
                   "accepted": accepted}
        (evidence / "evaluation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        print(f"{evidence.name}: приёмка {acceptance['status']}, браузер {browser['status']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair", type=Path)
    parser.add_argument("--task", choices=SCENES, default="T01")
    parser.add_argument("--mode", choices=("A", "B"))
    parser.add_argument("--recapture", action="store_true", help="repeat only the screenshots on an already frozen patch")
    args = parser.parse_args()
    if args.recapture and not args.mode:
        parser.error("Choose the mode to recapture")
    metadata = args.pair / "pair.json"
    if metadata.is_file() and json.loads(metadata.read_text())["task"] != args.task:
        parser.error("The task must match the one saved in pair.json")
    for mode in (args.mode,) if args.mode else ("A", "B"):
        evaluate(args.pair.resolve() / mode, args.task, args.recapture)


if __name__ == "__main__":
    main()
