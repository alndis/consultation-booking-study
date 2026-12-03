"""Compare diagnostics on the baseline and the frozen candidate."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import time


RUFF = Path(sys.executable).with_name("ruff")
RULES = "E9,F,S"
EXCLUDE = "migrations,tests.py,test_*.py,*_test.py"


def signature(item):
    return tuple(item[key] for key in ("path", "rule", "message", "source_line"))


def scan(service):
    started = time.monotonic()
    try:
        version = subprocess.check_output([RUFF, "--version"], text=True, timeout=10).strip()
        run = subprocess.run([RUFF, "check", "--isolated", "--no-cache", "--output-format", "json",
                              "--select", RULES, "--extend-exclude", EXCLUDE, "."],
                             cwd=service, capture_output=True, text=True, timeout=30)
        if run.returncode not in (0, 1):
            raise RuntimeError(run.stderr.strip() or f"Ruff exited with {run.returncode}")
        diagnostics = []
        for item in json.loads(run.stdout):
            file = Path(item["filename"])
            location = item["location"]["row"]
            source = file.read_text().splitlines()
            line = source[location - 1].strip() if location <= len(source) else ""
            diagnostics.append({"path": file.relative_to(service).as_posix(), "line": location,
                                "rule": item.get("code") or "parse-error", "message": item["message"],
                                "source_line": line})
        return {"status": "ok", "version": version, "diagnostics": diagnostics,
                "seconds": round(time.monotonic() - started, 3)}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        return {"status": "incomplete", "issue": str(error), "seconds": round(time.monotonic() - started, 3)}


def write_comparison(baseline, candidate, output):
    comparison = {"rules": RULES, "exclude": EXCLUDE, "baseline": baseline, "candidate": candidate}
    if baseline["status"] == "ok" and candidate["status"] == "ok":
        previous = Counter(map(signature, baseline["diagnostics"]))
        added = []
        for item in candidate["diagnostics"]:
            key = signature(item)
            if previous[key]:
                previous[key] -= 1
            else:
                added.append(item)
        comparison.update(status="ok", added=added,
                          added_general=sum(not item["rule"].startswith("S") for item in added),
                          added_security=sum(item["rule"].startswith("S") for item in added))
    else:
        comparison["status"] = "incomplete"
    output.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n")
