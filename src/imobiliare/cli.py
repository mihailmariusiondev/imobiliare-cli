"""Command-line contract and export formatting."""
import argparse
import csv
import difflib
import json
import math
import re
import sqlite3
import sys
from importlib.metadata import version

from cli_session.cli import hint

from .client import (
    BUDGET,
    BUDGET_ALL,
    ROBOTS,
    Client,
    Failure,
    config_path,
    max_age,
    parse_age,
    public_url,
    read_json,
    stamp,
)
from .drift import drift
from .history import compare, history_path, observations, save_snapshot, scope_key
from .site import (
    ROW_FIELDS,
    Page,
    ResponseDrift,
    detail_page,
    sanitized,
    search,
    search_page,
    search_url,
)

PAGE_SIZE = 30  # listings per search page, as the site's own page sends them
FILTERS = ("min_price", "max_price", "rooms", "min_surface", "max_surface", "floor", "seller", "currency")
NEXT = {
    1: "Check the local paths in imobiliare doctor --json.",
    2: "Run imobiliare --help or the subcommand's --help.",
    3: "Open imobiliare.ro in the Chrome this tool takes its cookies from (IMOBILIARE_CHROME_PROFILE), then run it again.",
    4: "Check the route and imobiliare drift before relying on results.",
    5: "Inspect robots rules and the cooldown in imobiliare doctor --json.",
}
ERROR_NEXT = {
    "blocked": "Wait until the indicated cooldown expires before retrying the read.",
    "cooldown": "Wait until the indicated cooldown expires before retrying the read.",
    "drift": "Report the named field and public route for a parser update.",
    "network": "Check connectivity to Imobiliare.ro and retry the read once when it is available.",
    "robots_disallowed": "Choose a public route allowed by robots.txt.",
    "selftest_failed": "Inspect the failing checks, then rerun selftest after their causes are resolved.",
}


ARGV = []  # the arguments being parsed: a usage error's hint quotes them with the typo fixed


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def parse_args(self, args=None, namespace=None):
        ARGV[:] = sys.argv[1:] if args is None else args
        return super().parse_args(args, namespace)

    def error(self, message):
        failure = Failure(2, "usage", message)
        failure.next_step = hint(make_parser(), ARGV, message)
        raise failure


def category(value):
    return {"apartment": "apartments", "house": "houses", "lands": "land"}.get(value, value)


def fields(value):
    return [f for f in value.split(",") if f]


def project(rows, wanted):
    known = {key for row in rows for key in row}
    for field in wanted:
        if rows and field not in known:
            close = difflib.get_close_matches(field, sorted(known), 1, 0.6)
            failure = Failure(2, "usage", f"unknown field {field!r} in --fields")
            failure.next_step = (f"Did you mean {close[0]!r}? " if close else "") + "The fields of this command's rows: " + ", ".join(sorted(known)) + "."
            raise failure
    return [{field: row.get(field) for field in wanted} for row in rows]


def adjacent_options(parser):
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="print one versioned JSON envelope")


def add_export(parser):
    parser.add_argument("--format", choices=["jsonl", "csv"], help="export rows on stdout")


def add_query(parser):
    parser.add_argument("--transaction", "--deal", choices=["sale", "rent"], default="sale")
    parser.add_argument("--category", "--kind", "--property", "--estate", type=category, choices=["apartments", "houses", "land"],
                        default="apartments", help="property type; the singular spellings (apartment, house) work too")
    parser.add_argument("--county", help="Romanian county name or slug")
    parser.add_argument("--city", help="Romanian city name or slug")
    for key in ("min-price", "max-price", "min-surface", "max-surface"):
        parser.add_argument("--" + key, "--" + "-".join(reversed(key.split("-"))), type=float, help=key.replace("-", " "))
    parser.add_argument("--rooms", type=int, help="exact room count")
    parser.add_argument("--floor", type=int, help="exact floor, zero for ground")
    parser.add_argument("--seller", choices=["private", "agency"], help="seller type")
    parser.add_argument("--currency", type=str.upper, choices=["EUR", "RON"], help="price currency")


def add_dry_run(parser):
    parser.add_argument("--dry-run", action="store_true", help="print the estimated number of site requests and send none")


def add_cache(parser):
    parser.add_argument("--fresh", action="store_true", help="ignore cached HTTP responses")
    parser.add_argument("--max-age", type=parse_age, help="maximum cache age in seconds")


def cursor(value):
    if not re.fullmatch(r"[1-9][0-9]{0,8}(?::[1-9][0-9]{0,8})?", value):
        raise argparse.ArgumentTypeError("expected the next_cursor returned by search")
    page, _, offset = value.partition(":")
    return int(page), int(offset or 0)


NOTES = r"""

Using it:
- Requests are GETs with the cookies of the user's Chrome profile, read from disk (IMOBILIARE_CHROME_PROFILE; they come from having opened imobiliare.ro in that Chrome). A block ends the run. `doctor --json` shows the robots report and the cool-down; `selftest` is offline, --live reads public pages.
- Start with one page. --dry-run first for --all-pages or --details. A run has a request cap (higher with --all-pages); budget_reached plus next_cursor resumes it. All pages only for a scoped search; check the completeness and request counts.
- --format jsonl or csv for rows. A missing value may be an absent field or an unverified site shape.
- `diff` needs two complete snapshots with the same filters; local history starts with the first successful one.
- Search: `search --county Cluj --city Cluj-Napoca --deal rent --kind apartments --max-price 600 --limit 5 --json` (the flags of the olx, storia and publi24 CLIs; --transaction, --category, --property, --estate, --price-max, --amount, --all are aliases; --fields id,price trims rows). --city needs --county; prices in EUR unless --currency RON; `unverified` counts ads that do not state a filtered field.
- `detail URL --json` reads one listing.
- Exit 5: stop and report, never loop. Read ok, outcome, exit_code and next_step, not the message text. A wrong flag exits 2 with the corrected command in error.next_step.
- In a pipe use `set -o pipefail`; never `| head -c` the JSON: use jq or --limit."""


def make_parser():
    root = Parser(prog="imobiliare", description="Read public Imobiliare.ro listings.", formatter_class=argparse.RawDescriptionHelpFormatter,
                  epilog="Exit codes: 0 ok, empty or not found; 1 local failure; 2 usage; 3 the site asks for a sign-in; 4 upstream or page shape changed; 5 blocked or cooling down" + NOTES)
    adjacent_options(root)
    commands = root.add_subparsers(dest="command", required=True)

    def command(name, description):
        sub = commands.add_parser(name, help=description, description=description)
        adjacent_options(sub)
        return sub

    for name, description in (
        ("doctor", "inspect local configuration, paths, cooldown and robots status"),
        ("drift", "check packaged shapes or one live search or detail page"),
        ("selftest", "check read commands offline or on public pages"),
    ):
        sub = command(name, description)
        sub.add_argument("--live", action="store_true", help="perform a small live read")
        if name == "drift":
            sub.add_argument("--url", help="search or detail URL for --live")
    sub = command("search", "search listings with local filters")
    add_query(sub)
    add_cache(sub)
    add_export(sub)
    add_dry_run(sub)
    sub.add_argument("--limit", "--amount", "--count", "--max", type=int, help="cap rows, default 30 (one page) without --all-pages")
    sub.add_argument("--fields", type=fields, metavar="A,B", help="keep only these keys of each row (for example id,price)")
    sub.add_argument("--cursor", type=cursor, default=(1, 0), help="resume at a returned next_cursor")
    sub.add_argument("--all-pages", "--all", action="store_true", help="follow the pages to the end; the site's robots.txt opens pages 1 to 10 of a list, narrow with --county/--city for more")
    sub.add_argument("--details", action="store_true", help="fetch detail for each listing")
    sub = command("detail", "read one listing by its public URL")
    sub.add_argument("url")
    add_cache(sub)
    add_export(sub)
    sub = command("raw", "GET a public route and inspect its redacted page payload")
    sub.add_argument("url")
    add_cache(sub)
    sub = command("history", "work with local listing observations")
    history = sub.add_subparsers(dest="history_command")
    for name, description in (("snapshot", "observe one complete search and save it locally"),
                              ("show", "read the local observation series for one listing ID")):
        cmd = history.add_parser(name, help=description, description=description)
        adjacent_options(cmd)
        add_export(cmd)
        if name == "snapshot":
            add_query(cmd)
            cmd.add_argument("--details", action="store_true", help="make extra listing reads to include detail fields in SQLite")
            add_dry_run(cmd)
        else:
            cmd.add_argument("id", help="listing ID")
            cmd.add_argument("--fields", type=fields, metavar="A,B", help="keep only these keys of each row")
    sub = command("diff", "compare the latest two snapshots of the same search")
    add_query(sub)
    sub.add_argument("--fields", type=fields, metavar="A,B", help="keep only these keys of each row")
    add_export(sub)
    return root


def query_filters(options):
    filters = {key: getattr(options, key) for key in FILTERS}
    for key, value in filters.items():
        if key.startswith(("min_", "max_")) and value is not None and (not math.isfinite(value) or value < 0):
            raise Failure(2, "usage", "price and surface bounds must be finite and nonnegative")
    for key in ("price", "surface"):
        low, high = filters["min_" + key], filters["max_" + key]
        if low is not None and high is not None and low > high:
            raise Failure(2, "usage", f"minimum {key} exceeds maximum")
    if filters["rooms"] is not None and filters["rooms"] < 1:
        raise Failure(2, "usage", "rooms must be positive")
    return filters


def run(options, client):
    command = options.command
    database = history_path()
    if command == "selftest":
        data = selftest(client, options.live)
        return data, "selftest_failed" if any(row["status"] == "fail" for row in data["checks"]) else "ok"
    if command == "doctor":
        if options.live:
            client.robots(fresh=True)
        return {**client.diagnostics(), "version": version("imobiliare-cli"), "config": str(config_path()),
                "config_names": ["IMOBILIARE_MAX_AGE", "IMOBILIARE_CHROME_PROFILE", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                                 "XDG_STATE_HOME", "XDG_DATA_HOME"],
                "history": str(database), "requests": client.requests}, "ok"
    if command == "drift":
        if options.url and not options.live:
            raise Failure(2, "usage", "--url requires --live")
        data = drift(client, (options.url or "/vanzare-apartamente") if options.live else None)
        return {**data, "requests": client.requests}, "ok"
    if command in {"raw", "detail"}:
        url = public_url(options.url, detail=command == "detail")
        entry = client.get(url, fresh=options.fresh)
        data = {key: entry[key] for key in ("source_url", "retrieved_utc", "status")}
        data["requests"] = client.requests
        if entry["status"] in (404, 410) and command == "detail":
            return {**data, "items": []}, "not_found"
        if command == "detail":
            warnings = set()
            row, web_version = detail_page(entry, warnings=warnings)
            return {**data, "items": [row], "web_version": web_version, "warnings": sorted(warnings)}, "ok"
        if url.endswith("/robots.txt"):
            return {**data, "robots": entry["body"]}, "ok"
        if entry["status"] in (404, 410):
            return data, "not_found"
        page = Page(entry)
        return {**data, "web_version": page.version, "props": sanitized(page.props),
                "jsonld": sanitized(page.jsonld)}, "ok"
    if command == "history" and options.history_command is None:
        raise Failure(2, "usage", "choose history snapshot or history show")
    if command == "history" and options.history_command == "show":
        if not re.fullmatch(r"[0-9]+", options.id):
            raise Failure(2, "usage", "expected a numeric listing ID")
        items = observations(database, options.id)
        return {"items": items, "requests": 0}, "ok" if items else "not_found"
    filters = query_filters(options)
    scope = scope_key(search_url(options), filters)
    if command == "diff":
        data = compare(database, scope)
        if data is None:
            return {"items": [], "reason": "Two snapshots of this search are required", "requests": 0}, "not_found"
        return {**data, "requests": 0}, "ok" if data["items"] else "empty"
    snapshot = command == "history"
    if command == "search":
        if options.limit is not None and options.limit < 1:
            raise Failure(2, "usage", "limit must be positive")
        if not options.all_pages and options.limit is None:
            options.limit = PAGE_SIZE
    if getattr(options, "dry_run", False):
        return estimate(client, options, snapshot), "ok"
    started = stamp()
    data = search(client, options, filters, snapshot=snapshot)
    if snapshot:
        data["snapshot_id"] = save_snapshot(database, scope, started, stamp(), data["items"])
    data["requests"] = client.requests
    data["truncated"] = not data["complete"]
    return data, "ok" if data["items"] else "empty" if data["complete"] else "partial"


def estimate(client, options, snapshot):
    """The site requests a search would send (an upper bound, capped by the budget), from the cached first page when there is one."""
    first = read_json(client.cache_path(search_url(options)))
    try:
        last = search_page(first)[1][1] if first else None
    except Failure:
        last = None
    start = 1 if snapshot else options.cursor[0]
    pages = max(1, last - start + 1) if last and (snapshot or options.all_pages) else 1
    robots = 0 if client.cached(ROBOTS) else 1
    details = pages * PAGE_SIZE if options.details else 0
    return {"items": [], "dry_run": True, "estimated_requests": min(robots + pages + details, client.budget), "robots_requests": robots,
            "search_pages": pages, "pages_known": bool(last), "detail_requests": details, "budget": client.budget, "requests": 0}


def selftest(client, live):
    checks = []
    failure = None
    parser = make_parser()

    def check(name, *args, web=False, skip=None):
        nonlocal failure
        if web and not live:
            skip = "requires a live public read"
        if web and failure:
            checks.append({"command": name, "status": "fail", "reason": f"stopped after {failure}"})
            return {}
        if skip:
            checks.append({"command": name, "status": "n.a.", "reason": skip})
            return {}
        try:
            data, outcome = run(parser.parse_args(args), client)
        except Failure as exc:
            if web and exc.status == 5:
                failure = str(exc)
            row = {"command": name, "status": "fail", "reason": f"{exc.code}: {exc}"}
            if isinstance(exc, ResponseDrift):
                row["field"] = exc.field
            checks.append(row)
            return {}
        if outcome == "not_found" and not web:
            status, reason = "n.a.", data.get("reason", "No local observations for this listing.")
        elif web and outcome in {"not_found", "partial"}:
            status, reason = "fail", outcome
        else:
            status, reason = "ok", outcome
        checks.append({"command": name, "status": status, "reason": reason})
        return data

    check("doctor", "doctor")
    check("drift", "drift")
    check("doctor --live", "doctor", "--live", web=True)
    result = check("search", "search", "--fresh", "--limit", "1", web=True)
    item = next(iter(result.get("items", [])), {})
    url = item.get("source_url", "")
    missing = None if url else "no listing URL from search"
    check("detail", "detail", "--fresh", url, web=True, skip=missing)
    check("raw", "raw", "--fresh", url, web=True, skip=missing)
    check("drift --live", "drift", "--live", "--url", url, web=True, skip=missing)
    check("history snapshot", "history", "snapshot", skip="creates local observations")
    check("history show", "history", "show", item.get("id", ""), skip=missing)
    check("diff", "diff")
    return {"mode": "live" if live else "offline", "checks": checks, "requests": client.requests}


def export_rows(rows, output_format, options):
    if output_format == "jsonl":
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
        return
    names = ROW_FIELDS
    if options.command == "search":
        names = (*ROW_FIELDS, "not_found")  # an ad taken down during --details
    if options.command == "diff":
        names = ("id", "change", "source_url", "retrieved_utc", "before", "after")
    if options.command == "history" and options.history_command == "show":
        names = ("snapshot_id", "observed_utc", *ROW_FIELDS)
    writer = csv.DictWriter(sys.stdout, fieldnames=getattr(options, "fields", None) or names)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict))
                         else value for key, value in row.items()})


def main(argv=None):
    try:
        try:
            return execute(sys.argv[1:] if argv is None else argv)
        finally:
            sys.stdout.flush()  # here, not at shutdown, also after --help
    except BrokenPipeError:
        sys.stdout = open("/dev/null", "w", encoding="utf-8")  # no second flush of the closed pipe at shutdown
        return 1


def execute(argv):
    machine = "--json" in argv
    client = None
    parsed = None
    data: dict
    try:
        parsed = make_parser().parse_args(argv)
        output_format = getattr(parsed, "format", None)
        if machine and output_format:
            raise Failure(2, "usage", "choose either --json or --format")
        age = getattr(parsed, "max_age", None)
        everything = getattr(parsed, "all_pages", False) or getattr(parsed, "history_command", None) == "snapshot"
        client = Client(max_age() if age is None else age, BUDGET_ALL if everything else BUDGET)
        data, outcome = run(parsed, client)
        if getattr(parsed, "fields", None):
            data["items"] = project(data["items"], parsed.fields)
        if parsed.command in ("search", "diff", "history"):  # diff and history show read everything stored
            data = {**data, "truncated": data.get("truncated", False), "next_cursor": data.get("next_cursor")}
        error, status = None, 0
        if outcome == "selftest_failed":
            status = 4
            error = {"code": outcome, "message": "One or more selftest checks failed.", "retryable": False,
                     "write_happened": False, "next_step": ERROR_NEXT[outcome]}
    except Failure as exc:
        status, outcome = exc.status, exc.code
        data = {"requests": client.requests if client else 0}
        message = str(exc)
        if isinstance(exc, ResponseDrift) and parsed:  # only a parsed command reads a page
            command = parsed.command
            if command == "history":
                command += f" {parsed.history_command}"
            data.update(command=command, field=exc.field)
            message = f"imobiliare {command}: {message}"
        error = {"code": exc.code, "message": message, "retryable": exc.retryable,
                 "write_happened": False, "next_step": getattr(exc, "next_step", None) or ERROR_NEXT.get(exc.code, NEXT[status])}
    except (OSError, TypeError, ValueError, sqlite3.Error) as exc:
        status, outcome = 1, "local_failure"
        data = {"requests": client.requests if client else 0}
        error = {"code": outcome, "message": f"Local state or output error ({type(exc).__name__})",
                 "retryable": False, "write_happened": False, "next_step": NEXT[status]}
    if machine:
        print(json.dumps({"schema_version": 2, "ok": status == 0, "outcome": outcome,
                          "exit_code": status, "data": data, "error": error}, ensure_ascii=False))
    elif parsed and parsed.command == "selftest" and "checks" in data:
        print(f"{'COMMAND':20} {'STATUS':6} REASON")
        for row in data["checks"]:
            print(f"{row['command']:20} {row['status']:6} {row['reason']}")
    elif error:
        print(error["message"], file=sys.stderr)
    elif output_format:
        export_rows(data["items"], output_format, parsed)
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return status
