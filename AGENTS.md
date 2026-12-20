# imobiliare-cli
Read public Imobiliare.ro listings and keep local price snapshots (SQLite) to diff.
Skill: `skill/SKILL.md`

## Commands
| Task | Command |
|------|---------|
| Test | `uv sync --locked --group dev && uv run --locked pytest` |
| Test one | `uv run --locked pytest tests/test_cli.py -k <name>` |
| README command table | `uv run --locked python scripts/command-inventory.py` (`--check` is what CI runs) |

## Runtime
- `uv`, Python >=3.11; dependencies `Protego` (robots.txt) and `cli-session` (Chrome-profile cookies).

## Gotchas
- Tests run with sockets disabled (`--disable-socket`) on synthetic responses.
- `IMOBILIARE_MAX_AGE` (default 900 s): environment first, then `${XDG_CONFIG_HOME:-~/.config}/imobiliare/config`. Cache, state and history use the other XDG dirs under `imobiliare/`.
- GETs only, with the user's Chrome profile cookies read from disk (`IMOBILIARE_CHROME_PROFILE`), never a browser at runtime. robots.txt obeyed; exit 5 means blocked, stop and honor the cooldown.
- cli-session CONTRACT.md rule 16: a run sends 20 requests at most (200 with `--all-pages`, snapshots), `--details` is the only thing that reads listing pages, `--dry-run` counts first.
- Fixtures are synthetic: no real listing id, agency, phone or name in the repo (public).
- `--live` (doctor, drift, selftest) hits the real site: by hand or a scheduled health probe only.
