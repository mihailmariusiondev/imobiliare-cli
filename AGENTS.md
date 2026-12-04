# Imobiliare CLI

Read public Imobiliare.ro listings and compare locally stored price observations.

- `src/imobiliare/` contains the CLI, public GET client, parsers and SQLite history.
- `tests/` uses synthetic responses. `skill/` documents command selection.
- Run `uv sync --locked --group dev`, then `uv run --locked pytest` for offline tests.
- Run `uv run --locked python scripts/command-inventory.py` after changing CLI help.
- Use public GETs, respect robots.txt and stop when the site blocks a request.
- Never commit personal data. Put local settings in `$XDG_CONFIG_HOME/imobiliare/config` or environment variables.
