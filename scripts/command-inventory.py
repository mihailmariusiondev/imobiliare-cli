#!/usr/bin/env python3
"""Regenerate the command table in README.md from the installed CLI."""
import argparse
import os
from pathlib import Path
import re
import subprocess

START = "<!-- command-inventory:start -->"
END = "<!-- command-inventory:end -->"
README = Path(__file__).resolve().parents[1] / "README.md"


def commands(path=()):
    help_text = subprocess.check_output(
        ["imobiliare", *path, "--help"],
        env={**os.environ, "COLUMNS": "88", "LC_ALL": "C", "PYTHON_COLORS": "0"},
        text=True,
    )
    usage, summary, *_ = help_text.split("\n\n")
    flags = re.findall(r"^  (?:-h, )?(--[\w-]+)(?=[ ,\n]|$)", help_text, re.M)
    name = " ".join(("imobiliare", *path))
    yield f"| `{name}` | {summary} | {', '.join(f'`{flag}`' for flag in flags)} |"
    for group in re.findall(r"\{([a-z0-9_,-]+)\}\s+\.\.\.", usage):
        for command in group.split(","):
            yield from commands((*path, command))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if README.md is out of sync")
    args = parser.parse_args()
    current = README.read_text()
    before, tail = current.split(START)
    _, after = tail.split(END)
    updated = "\n".join((before + START, "| Command | Purpose | Flags |",
                         "| --- | --- | --- |", *commands(), END + after))
    if args.check:
        if current != updated:
            parser.exit(1, "README command inventory is stale. Run scripts/command-inventory.py.\n")
    elif current != updated:
        README.write_text(updated)


if __name__ == "__main__":
    main()
