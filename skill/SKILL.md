---
name: imobiliare-cli
description: "Use for any Imobiliare.ro task: search Romanian apartment, house or land listings, read one, compare local price snapshots. The imobiliare CLI does it with no browser, so never open imobiliare.ro in Chrome for these."
---

1. Check `command -v imobiliare`. If available, run `imobiliare doctor --json`.
2. All site requests are GETs with the owner Chrome profile's clearance cookies, read from disk (`IMOBILIARE_CHROME_PROFILE`; the cookies come from the owner having opened imobiliare.ro in that Chrome). A block ends the run. Inspect the robots report and cooldown in doctor. Use `imobiliare selftest` for offline checks and add `--live` to exercise public reads when the service is available.
3. Read `imobiliare --help` for the command list and append `--help` to any command for its exact flags. Start with one page. Run `--dry-run` first for `--all-pages` or `--details`. A run sends at most 20 requests (200 with `--all-pages`); `budget_reached` plus `next_cursor` resumes it later. Use all pages only for a scoped search and check the completeness and request counts.
4. Use `--json` for the envelope or `--format jsonl` or `--format csv` for rows. A missing value may reflect an absent field or an unverified upstream shape.
5. Use local snapshots to track observed asking prices over time. Two complete snapshots with identical filters are required for a diff. The local history begins with the first successful observation.

```sh
imobiliare doctor --json
imobiliare search --county Bihor --city Oradea --help
imobiliare history snapshot --county Bihor --city Oradea --help
```

## Traps

- Pipes: `set -o pipefail` first, or the exit code you see is the pipe's, not the CLI's. Never `| head -c N` on JSON (it cuts the envelope mid-object): use `--json | jq '...'` or the limit flag (`--limit N`).
- Exit codes: 0 ok or preview, 1 local failure, 2 usage (fix the arguments), 3 not logged in or session expired, 4 upstream failed or response drift (`write_unverified`: a write may have landed, read it back, never resend), 5 blocked or cool-down (stop and report, never loop). Read `ok`, `outcome`, `exit_code` and the `next_step` hint of the JSON envelope, not the message text.
- Search flags match the sibling CLIs (olx, storia, publi24): `imobiliare search --city Cluj-Napoca --deal rent --kind apartments --max-price 600 --limit 5 --json`; `--transaction`, `--category`, `--property`, `--estate`, `--price-max`, `--amount`, `--all` are accepted aliases. `--fields id,price` trims each row. A wrong flag exits 2 with the corrected command in `error.next_step`.
- `imobiliare detail URL --json` reads one listing by its public URL.
