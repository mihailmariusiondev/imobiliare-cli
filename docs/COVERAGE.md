# Coverage: Imobiliare.ro site features and their CLI commands

Status of this file: **incomplete on purpose.** Imobiliare.ro protects its search and listing pages with Cloudflare and
DataDome. Anonymous plain HTTP gets a DataDome challenge (HTTP 403). One visit in a real Chrome session on 15/12/2026
loaded a search page normally but showed a DataDome slider captcha on the first listing page (one slider try failed and the
site then restricted access temporarily), so the search page shape was captured and the listing page was not. Nothing has
been run against the live site by the CLI since: the cookie reuse over plain HTTP (the Publi24 recipe through
`cli-session`) is implemented and tested offline only. Statuses: **done (offline only)**, **blocked** (needs a first read
of the live site), **needs test account**.

| Site feature | Command | Status |
|---|---|---|
| Search results (`/vanzare-{category}[/{county}[/{city}]]`, `/inchirieri-...`) | `search` (30 cards per page, filters applied to the card fields) | done (offline only; shape captured from a real page) |
| One listing (`/oferta/{slug}-{id}`) | `detail`, `search --details` | blocked (no real payload captured; DataDome captcha) |
| Public page payload | `raw` | done (offline only) |
| Local price history, snapshots, differences | `history snapshot`, `history show`, `diff` | done (offline only) |
| robots.txt policy | `doctor --live` | done (read live once, HTTP 200) |
| Agencies, developments, price statistics, map, saved ads and searches, alerts, my ads, messages, posting | | blocked (not inventoried) |
| Anything behind a login | | needs test account |

<!-- counts:start -->
Rows: 7. Done offline only 4 (robots.txt was read live), blocked 2, needs test account 1. The site's feature list is unknown (see above), so no total can be stated.
<!-- counts:end -->

## What the 15/12/2026 visit recorded

- Search page: one document GET (Inertia HTML with a `data-page` payload), 30 cards per page, `?page=N`, `searchMeta`
  with `totalCount`, `currentPage`, `lastPage`. The page's scripts also call `POST /map/listings`, `/map/top_listing`,
  `/map/top_listing_s`, `/map/listings_projects`, `GET /fragments/location/search`, `GET /api/v1/locations/{id}/boundary`,
  `GET /survey/eligible` and DataDome's telemetry; the CLI sends only the document GET (CONTRACT rule 16).
- Cookies on the domain: `cf_clearance` and `datadome` (about one year), `imobiliare_session`, `XSRF-TOKEN` and visitor cookies.

## What unblocks the rest

1. The owner solves the DataDome slider once in their own Chrome when the temporary restriction has lapsed, then one paced
   live `imobiliare search` and one `imobiliare detail` from the installed command, and `doctor --live`.
2. A real listing page payload to replace the synthetic detail fixture, then this table is filled in from it.
