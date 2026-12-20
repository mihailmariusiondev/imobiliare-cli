#!/usr/bin/env python3
"""Compare a CLI capture with an independent public-page capture.

Both JSON files belong outside the checkout. Each has captured_at (ISO 8601
with time zone) and url (the compared public URL). The CLI capture has an
envelope from --json. The independently extracted page capture has items
with the same listing IDs and canonical units, e.g. price as a number and
currency as its code. Scope the page capture to the same rows as the CLI.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path


def read_capture(path, *, cli):
    capture = json.loads(path.read_text())
    captured = datetime.fromisoformat(capture["captured_at"])
    if captured.utcoffset() is None:
        raise ValueError("captured_at must specify a time zone")
    if cli and not capture["envelope"]["ok"]:
        raise ValueError("the CLI capture must be a successful read")
    items = capture["envelope"]["data"]["items"] if cli else capture["items"]
    rows = {str(row["id"]): row for row in items}
    if not rows or len(rows) != len(items):
        raise ValueError("each capture must have nonempty rows with unique listing IDs")
    return captured, capture["url"], rows


def compare(cli_capture, page_capture, fields):
    cli_time, cli_url, cli_rows = cli_capture
    page_time, page_url, page_rows = page_capture
    elapsed = abs((cli_time - page_time).total_seconds())
    if cli_url != page_url or elapsed >= 60:
        raise ValueError("captures must read the same URL less than 60 seconds apart")
    mismatches = []
    matches = 0
    for listing_id in sorted(cli_rows.keys() | page_rows.keys()):
        if listing_id not in cli_rows or listing_id not in page_rows:
            mismatches.extend({"id": listing_id, "field": field, "reason": "listing absent from one capture"}
                              for field in fields)
            continue
        cli_row, page_row = cli_rows[listing_id], page_rows[listing_id]
        for field in fields:
            left, right = cli_row.get(field), page_row.get(field)
            same = left is not None and right is not None and (
                str(left) == str(right) if field == "id" else left == right
            )
            if same:
                matches += 1
            else:
                mismatches.append({"id": listing_id, "field": field, "cli": left, "page": right})
    return {"fields": fields, "elapsed_seconds": elapsed, "items": len(cli_rows.keys() | page_rows.keys()),
            "matches": matches, "mismatches": mismatches,
            "match_percent": round(100 * matches / (matches + len(mismatches)), 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cli", type=Path)
    parser.add_argument("page", type=Path)
    parser.add_argument("--fields", nargs="+", default=["id", "title", "price", "currency"])
    args = parser.parse_args()
    if len(set(args.fields)) < 3 or len(set(args.fields)) != len(args.fields) or "id" not in args.fields:
        parser.error("provide at least three distinct fields including id")
    try:
        report = compare(read_capture(args.cli, cli=True), read_capture(args.page, cli=False), args.fields)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["mismatches"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
