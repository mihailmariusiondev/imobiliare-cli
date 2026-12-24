# imobiliare-cli

Read public Imobiliare.ro listings and compare local asking-price observations.

**Unofficial, not affiliated with Imobiliare.ro.** This tool uses public GETs. Local commands work without an account.

The tool never starts a browser: it uses the cookies your own Chrome already holds for the site, read from the profile's files on disk (through `cli-session`), and sends plain GETs. Set `IMOBILIARE_CHROME_PROFILE` (see Configuration) and open imobiliare.ro once in that Chrome. The search page shape was captured from a real page; the listing page (`detail`) was not captured yet. Offline checks use synthetic examples.

## Install

From a checkout, on Linux or macOS with Python 3.11 or later:

```sh
git clone https://github.com/mihailmariusiondev/imobiliare-cli.git && cd imobiliare-cli
python3 -m pip install .
```

Use an activated virtual environment if your system manages its Python installation.

## Commands

<!-- command-inventory:start -->
| Command | Purpose | Flags |
| --- | --- | --- |
| `imobiliare` | Read public Imobiliare.ro listings. | `--help`, `--json` |
| `imobiliare doctor` | inspect local configuration, paths, cooldown and robots status | `--help`, `--json`, `--live` |
| `imobiliare drift` | check packaged shapes or one live search or detail page | `--help`, `--json`, `--live`, `--url` |
| `imobiliare selftest` | check read commands offline or on public pages | `--help`, `--json`, `--live` |
| `imobiliare search` | search listings with local filters | `--help`, `--json`, `--transaction`, `--category`, `--county`, `--city`, `--min-price`, `--max-price`, `--min-surface`, `--max-surface`, `--rooms`, `--floor`, `--seller`, `--currency`, `--fresh`, `--max-age`, `--format`, `--dry-run`, `--limit`, `--fields`, `--cursor`, `--all-pages`, `--details` |
| `imobiliare detail` | read one listing by its public URL | `--help`, `--json`, `--fresh`, `--max-age`, `--format` |
| `imobiliare raw` | GET a public route and inspect its redacted page payload | `--help`, `--json`, `--fresh`, `--max-age` |
| `imobiliare history` | work with local listing observations | `--help`, `--json` |
| `imobiliare history snapshot` | observe one complete search and save it locally | `--help`, `--json`, `--format`, `--transaction`, `--category`, `--county`, `--city`, `--min-price`, `--max-price`, `--min-surface`, `--max-surface`, `--rooms`, `--floor`, `--seller`, `--currency`, `--details`, `--dry-run` |
| `imobiliare history show` | read the local observation series for one listing ID | `--help`, `--json`, `--format`, `--fields` |
| `imobiliare diff` | compare the latest two snapshots of the same search | `--help`, `--json`, `--transaction`, `--category`, `--county`, `--city`, `--min-price`, `--max-price`, `--min-surface`, `--max-surface`, `--rooms`, `--floor`, `--seller`, `--currency`, `--fields`, `--format` |
<!-- command-inventory:end -->

## Quick start

```sh
imobiliare search --county Bihor --city Oradea --json
imobiliare search --transaction rent --county Bihor --city Oradea --rooms 2 --max-price 550 --currency EUR --all-pages --details --format jsonl
imobiliare detail 'https://www.imobiliare.ro/oferta/example-100000001' --json
imobiliare history snapshot --county Bihor --city Oradea --details --json
imobiliare history show 100000001 --format csv
imobiliare diff --county Bihor --city Oradea --json
imobiliare raw /robots.txt --json
imobiliare doctor --live --json
imobiliare selftest
imobiliare selftest --live --json
imobiliare drift --json
imobiliare drift --live --url /vanzare-apartamente/judetul-bihor/oradea --json
```

Use the actual public URL returned by search for detail. Apartments and sale are the category and transaction defaults. County and city have no defaults. Other category choices are houses and land. `--city` needs `--county`: the site has no route for a town alone. Search filters compare exact rooms and floor, inclusive price and surface bounds, currency, and private or agency seller type. A price bound compares ads in EUR unless `--currency RON` is given, and a warning says so. `--min-surface` and `--max-surface` compare the plot of a land ad and the usable area of the rest, never the plot of a house.

Each search returns one page by default (30 rows, the site's own page size, one GET of the page `?page=N` the web page itself requests) and a `next_cursor` when a continuation is known. Pass it back with the same query. Filters are applied to the fields on the result cards; a listing whose card lacks the filtered field is omitted and counted in `unverified`. When the list changes while it is read, a search keeps its rows and warns; an ad taken down during `--details` is marked `not_found`. A snapshot stops instead. Listing pages are read only with `--details`. A run sends at most 20 site requests (200 with `--all-pages` and for `history snapshot`), one at a time, at least 10 seconds apart; when the budget is used up the result says `budget_reached` and `next_cursor` resumes it in a later run. `--dry-run` prints the estimated request count and sends nothing (the count is exact once the first page is cached). `--all-pages` follows the reported continuation, subject to robots rules and that budget. It has no row cap unless `--limit` is provided. The returned `pages` counts parsed search pages. `requests` counts site GET attempts, including robots and detail, and excludes cache hits. `site_total` is the site's reported number when available. `complete` means the end was confirmed for the selected span; `truncated` is its opposite, and `next_cursor` is null when there is no page to resume at (a later page is gone, or the site's total does not match the rows read). Export clients that need metadata should use the JSON envelope and convert the returned `items` locally.

Snapshot fetches a complete search from page one with a fresh cache policy and saves it in one local SQLite transaction. Matching snapshots use the same normalized search URL and active filters. Diff reads the last two snapshots of that scope. A removed row was absent from the newer observation. A change in the asking amount, currency or period counts as a repricing when both prices and currencies are present. Missing amounts remain unknown. Snapshots and caches are local files. The server receives zero mutation requests, so there is no preview or execute flag.

## Configuration

Settings are resolved in this order. Environment variables take precedence over the optional non-secret `${XDG_CONFIG_HOME:-~/.config}/imobiliare/config` file ([example](config.example)), then generic defaults. The file accepts `KEY=VALUE` lines, full-line `#` comments, and quoted values. No secrets are required.

- `IMOBILIARE_MAX_AGE` sets cache age in seconds. The default is 900. On supported commands, `--max-age` overrides it and `--fresh` bypasses cache.
- `IMOBILIARE_CHROME_PROFILE` is the Chrome user-data directory whose cookies are used (default `~/.config/google-chrome`). The first request copies that profile's imobiliare.ro cookies to `${XDG_DATA_HOME:-~/.local/share}/imobiliare/cookies.json` (mode 0600); a refused request makes one re-read of the profile, and the request is repeated once only if Chrome holds newer cookies.
- Cache lives under `${XDG_CACHE_HOME:-~/.cache}/imobiliare`. The request clock and cooldown live under `${XDG_STATE_HOME:-~/.local/state}/imobiliare`.
- SQLite history lives under `${XDG_DATA_HOME:-~/.local/share}/imobiliare/history.sqlite3`.

## Output and exit codes

`--json` before or after a command prints one envelope with `schema_version` (2), `ok`, `outcome`, `exit_code`, `data`, and `error`. An error has `code`, `message`, `retryable`, `write_happened` (always false for site writes), and `next_step`. `empty` means a complete query matched nothing. `not_found` is a missing lookup or missing snapshot pair. `partial` means an empty page or span was inconclusive.

A usage error is an envelope too (exit 2): `error.message` names the bad flag or command as typed and `error.next_step` is the corrected command when one valid word is one slip away (`imobiliare search --ctiy X` suggests `--city`). `--fields id,price` keeps only those keys of each row (search, diff, history show); `search`, `diff` and `history` report `next_cursor` and `truncated`. The search flags are shared with olx, storia and publi24: `--transaction`/`--deal`, `--category`/`--kind`/`--property`/`--estate` (singular or plural values), `--min-price`/`--price-min` and the other bounds, `--limit`/`--amount`/`--count`, `--all-pages`/`--all`.

`--format jsonl` or `--format csv` prints rows only and is an alternative to `--json`. The CSV of `search` ends with a `not_found` column. Nested CSV fields are JSON text. Rows carry `source_url` and `retrieved_utc`. Missing fields are null in JSON. When price per m² is derived, `price_per_m2_source` reads `computed`.

| Exit | Meaning |
|---:|---|
| 0 | Read succeeded, lookup was missing, or a query was empty or partial |
| 1 | Local failure |
| 2 | Usage error |
| 3 | Upstream requested authentication |
| 4 | Upstream unavailable or unverified response or pagination |
| 5 | Robots exclusion, HTTP block, rate limit, challenge or active cooldown |

## Troubleshooting

`doctor --json` is offline. It reports cached robots rules for representative paths, cache and state paths, the cookie source, the request budget and the current cooldown record. `doctor --live` issues at most one robots.txt request. Requests are serialized and spaced at least 10 seconds apart, or longer with a server delay. HTTP 403, 429 or a browser challenge stops the run and sets a durable cooldown, with `Retry-After` honored when supplied. A server error delays the next attempt. The HTTP client uses direct connections.

The observed robots file disallows `/api/` and many query parameters, and permits bare `?page=2` through `?page=10`. It also disallows `sort=` and `sortby=` (robots.txt read 28/11/2026), so there is no `--sort`: sort the returned rows locally, for example with `--format jsonl | jq -s 'sort_by(.price)'`. A larger search can stop with exit 5. The CLI refuses an unverified pagination end with exit 4. `raw` accepts public search and listing routes and robots.txt. It returns redacted page data to help diagnose parser drift. `drift` uses packaged synthetic fixtures, and `drift --live` compares one page after checking robots. It reports the web build identifier when present.

`selftest` checks local diagnostics and packaged parser fixtures without HTTP. `selftest --live` adds a robots read, a one-page search, and detail, raw and drift checks using a listing discovered by that search. It also checks the local read commands and reports when local observations are missing. It never takes a snapshot. A public-site block stops further requests and the command exits nonzero. Without `--json` it prints a status table.

Every parsed search and detail, including reads used by snapshots, checks that the page contains a results array with usable listing URLs or a listing matching the requested ID. A required structure failure returns exit 4 and outcome `drift`, with `data.command` and `data.field` also shown in the diagnostic message. Failing selftest rows identify the command and field. Missing, null, empty or unrecognized optional listing and pagination values are reported as field paths in `data.warnings`. The read returns data with exit 0 when its required structure is valid. Full pagination and snapshots still require a verified end. The search fixture follows the structure of a real search page (values synthetic); the listing fixture is a guess, because no real listing page could be captured.

Run `uv sync --locked --group dev` and `uv run --locked pytest` to exercise the offline suite. The suite disables sockets with pytest-socket.

## Release

Version 0.2.0. See the [changelog](CHANGELOG.md), [MIT licence](LICENSE) and [security reporting instructions](SECURITY.md).
