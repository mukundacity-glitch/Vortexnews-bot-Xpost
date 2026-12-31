"""Fail if production sources introduce a second FPL timing authority."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ISO_DATE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
CLOCK = re.compile(r"(?<![\d:])(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s*(?:AM|PM|UTC|ET|EST|EDT|GMT|BST))?\b", re.I)
API = re.compile(r"fantasy\.premierleague\.com/api/(?:bootstrap-static|fixtures)", re.I)
PLANNING = re.compile(r"\b(?:def|function|class)\s+\w*(?:schedul|draft_post|post_plan|plan_post)\w*", re.I)

def audit(root: Path = ROOT) -> list[str]:
    failures = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in {".git", ".venv", "node_modules", "__pycache__", "tests", "data", "out"} for part in rel.parts):
            continue
        if rel.as_posix() in {"fpl_calendar.py", "tools/check_calendar_contract.py"} or path.suffix not in {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".sh"}:
            continue
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if ISO_DATE.search(line) or CLOCK.search(line):
                failures.append(f"{rel}:{number}: hardcoded date/time; use fpl_calendar")
            if API.search(line):
                failures.append(f"{rel}:{number}: direct calendar endpoint; use fpl_calendar")
        if PLANNING.search(text) and "fpl_calendar" not in text:
            failures.append(f"{rel}: post planning code must import fpl_calendar")
    return failures

if __name__ == "__main__":
    errors = audit()
    if errors:
        print("\n".join(errors), file=sys.stderr)
        raise SystemExit(1)
    print("Calendar authority lint passed")
