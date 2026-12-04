---
name: imobiliare-cli
description: Read public Imobiliare.ro listings and compare local price observations. Use for Romanian apartment, house or land searches, listing detail and local market comparisons.
---

1. Check `command -v imobiliare`. If available, run `imobiliare doctor --json`.
2. All site requests are anonymous public GETs. A block ends the run. Inspect the robots report and cooldown in doctor. Use `imobiliare selftest` for offline checks and add `--live` to exercise public reads when the service is available.
3. Read `imobiliare --help` for the command list and append `--help` to any command for its exact flags. Start with one page. Use all pages only for a scoped search and check the completeness and request counts.
4. Use `--json` for the envelope or `--format jsonl` or `--format csv` for rows. A missing value may reflect an absent field or an unverified upstream shape.
5. Use local snapshots to track observed asking prices over time. Two complete snapshots with identical filters are required for a diff. The local history begins with the first successful observation.

```sh
imobiliare doctor --json
imobiliare search --county Bihor --city Oradea --help
imobiliare history snapshot --county Bihor --city Oradea --help
```
