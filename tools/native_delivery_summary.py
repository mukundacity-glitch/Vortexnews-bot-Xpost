"""Read-only production receipt summary for the native X publishers.

Take a baseline after the serialized checkout, then compare the durable
ledgers after the publishing steps. A green workflow, Buffer queue ID, or
an awaiting receipt is not a confirmed X post.
"""
import argparse
import json
import os
import re
from pathlib import Path

from src.routine_policy import LEDGERS, read_ledger, stamp

PERMALINK = re.compile(r"https://x\.com/i/web/status/([1-9][0-9]*)")


def snapshot():
    result = {}
    for path in LEDGERS:
        lane = Path(path).stem
        links = set()
        pending = review = invalid = 0
        for row in read_ledger(path).values():
            status = row.get("status")
            if status == "sent":
                url = row.get("x_url")
                try:
                    valid = isinstance(url, str) and PERMALINK.fullmatch(url) and stamp(row["sent_at"])
                except (KeyError, TypeError, ValueError, AttributeError):
                    valid = False
                if valid:
                    links.add(url)
                else:
                    invalid += 1
            elif status in {"reserved", "awaiting", "submitted", "pending"}:
                pending += 1
            elif status == "needs_review":
                review += 1
        result[lane] = {"links": sorted(links), "pending": pending,
                        "needs_review": review, "invalid_sent_receipts": invalid}
    return result


def summarize(before, after):
    previous = {url for row in before.values() for url in row["links"]}
    seen = set(previous)
    rows = []
    lines = ["## Native X delivery receipts", "",
             "| Lane | New confirmed | Pending | Needs review | Invalid sent receipts |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for lane, row in sorted(after.items()):
        new = sorted(set(row["links"]) - seen)
        seen.update(new)
        rows.extend((lane, url) for url in new)
        lines.append(f"| {lane} | {len(new)} | {row['pending']} | {row['needs_review']} | {row['invalid_sent_receipts']} |")
    lines += ["", f"New confirmed native X receipts this run: **{len(rows)}**"]
    lines.extend(f"- {lane}: {url}" for lane, url in rows)
    if not rows:
        lines.append("No new confirmed native X receipt; successful execution alone does not prove delivery.")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("baseline", "summarize"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    current = snapshot()
    if args.mode == "baseline":
        args.path.write_text(json.dumps(current, sort_keys=True), encoding="utf-8")
        return
    before = json.loads(args.path.read_text(encoding="utf-8"))
    report = summarize(before, current)
    print(report)
    if output := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(report)


if __name__ == "__main__":
    main()
