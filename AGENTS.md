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
- `uv`, Python >=3.11; dependency `Protego` (robots.txt).

## Gotchas
- Tests run with sockets disabled (`--disable-socket`) on synthetic responses.
- `IMOBILIARE_MAX_AGE` (default 900 s): environment first, then `${XDG_CONFIG_HOME:-~/.config}/imobiliare/config`. Cache, state and history use the other XDG dirs under `imobiliare/`.
- Anonymous GETs only, robots.txt obeyed; exit 5 means blocked, stop and honor the cooldown.
- `--live` (doctor, drift, selftest) hits the real site: manual only.
