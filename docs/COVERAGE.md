# Coverage: Imobiliare.ro site features and their CLI commands

Status of this file: **incomplete on purpose.** The search page shape was captured from a real page; the listing page was not
captured yet, so `detail` is covered by a synthetic fixture only. Nothing has been run against the live site by the CLI
since: the reuse of the Chrome profile's cookies over plain HTTP (through `cli-session`) is implemented and tested offline only.
Statuses: **done (offline only)**, **pending** (needs a first read of the live site), **needs login**.

| Site feature | Command | Status |
|---|---|---|
| Search results (`/vanzare-{category}[/{county}[/{city}]]`, `/inchirieri-...`) | `search` (30 cards per page, filters applied to the card fields) | done (offline only; shape captured from a real page) |
| One listing (`/oferta/{slug}-{id}`) | `detail`, `search --details` | pending (no live payload captured yet) |
| Public page payload | `raw` | done (offline only) |
| Local price history, snapshots, differences | `history snapshot`, `history show`, `diff` | done (offline only) |
| robots.txt policy | `doctor --live` | done (read live once, HTTP 200) |
| Agencies, developments, price statistics, map, saved ads and searches, alerts, my ads, messages, posting | | pending (not inventoried) |
| Anything behind a login | | needs login |

<!-- counts:start -->
Rows: 7. Done offline only 4 (robots.txt was read live), pending 2, needs login 1. The site's feature list is unknown (see above), so no total can be stated.
<!-- counts:end -->

## What a search page loads

- Search page: one document GET (Inertia HTML with a `data-page` payload), 30 cards per page, `?page=N`, `searchMeta`
  with `totalCount`, `currentPage`, `lastPage`. The page's scripts also call `POST /map/listings`, `/map/top_listing`,
  `/map/top_listing_s`, `/map/listings_projects`, `GET /fragments/location/search`, `GET /api/v1/locations/{id}/boundary`,
  `GET /survey/eligible` and the site's telemetry; the CLI sends only the document GET (CONTRACT rule 16).
- Cookies on the domain: `imobiliare_session`, `XSRF-TOKEN` and visitor cookies.

## What is left

1. One paced live `imobiliare search` and one `imobiliare detail` from the installed command, and `doctor --live`.
2. A real listing page payload to replace the synthetic detail fixture, then this table is filled in from it.
