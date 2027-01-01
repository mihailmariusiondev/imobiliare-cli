# Changelog

## Unreleased

- `search --all-pages` on a list longer than the site's robots.txt allows (pages 1 to 10 today) gives those pages with a warning; it failed with exit 5 and gave nothing.
- `cli-session` 0.2.0: every request is added to the count the site tools share.
- `--dry-run` counts the robots.txt request when its saved copy is too old or `--max-age 0` is given (it said one request and sent two).
- `search` reads only the page shape the site sends (`sections[results-list]`, `searchMeta`). Guessed shapes never seen on a real page are gone, so a changed page is `drift` at once.
- Exit 3 says to open the site in your Chrome; it said the tool only makes anonymous reads.
- A reader that closes the pipe early (`| head`) no longer gets a traceback, nor exit 120 after `--help`.
- `--fields` with `--format csv` prints only the asked columns.
- A search resumed with `next_cursor` starts at the first ad not printed; it repeated ads when an earlier page had shown some of the same page's ads.
- `search` fills `previous_price`, `price_period` (the site's word, such as `lună`) and `description` (the card's preview) when the card shows them. It no longer warns about fields a card never carries.
- `detail` and `search --details` read the real listing page: price, currency, surface, rooms, floor, year, place, seller type and photos were empty, with exit 0.
- A block that says `Retry-After: 0` (or a date already past) still starts a cool-down of one minute at least (it was one second).
- A 403 or 429 whose page was cut half-way starts the cool-down like a whole one: it was a retryable network error, and the next request went out at once.
- Land cards carry `land_m2` (the site's `land_area`), so `--min-surface` and `--max-surface` no longer empty a land search. A house's plot no longer passes for its surface, nor gives its price per m².
- A price bound compares only ads in EUR unless `--currency` says otherwise (95,000 RON passed for 95,000 EUR). `unverified` counts ads left out because they do not state a filtered field.
- A new or removed ad during `search --all-pages` or `--details` no longer discards the rows already read; the result says `truncated`, with a null `next_cursor` when there is no page to resume at. An ad taken down during `--details` is marked `not_found`, also in CSV. Snapshots stay strict.
- `--city` without `--county` is a usage error (it ended as HTTP 301). robots.txt is read once a day. No warning for a missing next link when the page number and the last page are known.

- `diff` and `history` carry `truncated` and `next_cursor` like `search`.
- The "Did you mean" of a usage error comes from `cli-session` and only corrects one slip (one letter added, missing or changed, or two neighbours swapped).

- Requests go through `cli-session`: the cookies your own Chrome already holds for the site (`IMOBILIARE_CHROME_PROFILE`). A refused request makes one re-read of the profile and one repeat, only when Chrome holds newer cookies.
- Search reads the real result-card shape (`sections[results-list]`, `searchMeta`); filters use the card fields and no longer fetch a listing page per row. `--details` is the only way to read listing pages.
- A run is capped at 20 site requests (200 with `--all-pages` and `history snapshot`) and reports `budget_reached` with a resumable `next_cursor`; a snapshot cut by the budget is never saved. `--dry-run` prints the estimated request count. The default `--limit` is 30, the site's page size.

- A 5xx answer now starts a short backoff that refuses reads with exit 4 (it used to sleep for `Retry-After` and retry). A state file with an unexpected JSON shape ends in a `local_failure` error instead of a traceback.

- Generate the command inventory from CLI help and add an example configuration.

- Report unavailable optional listing and pagination fields in `data.warnings`. Required structure failures identify the command and field in the JSON envelope and in selftest rows.
- Expand offline tests across supported flag and payload variants.

- Added offline and live read selftest with listing discovery, a failure table and cooldown handling.
- Report parser drift with the failing command and field. Retry guidance distinguishes connection failures from an active cooldown.
- Pace public requests at least 10 seconds apart.
- Added a comparison script for independently captured public-page results.

- README: no `--sort`, because robots.txt disallows `sort=` and `sortby=`; sort exported rows locally.

## 0.2.0 (2026-11-29)

- Release files: MIT `LICENSE`, `SECURITY.md`, this changelog, licence in `pyproject.toml`.

## 0.1.0

- Read-only client with the JSON envelope (schema 2), documented exit codes, offline `doctor`, cool-down on 403/429/challenges and an offline test suite. Earlier history is in git.
