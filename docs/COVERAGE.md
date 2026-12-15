# Coverage: Imobiliare.ro site features and their CLI commands

Status of this file: **incomplete on purpose.** Imobiliare.ro answers anonymous requests to search and listing pages
with a DataDome challenge (HTTP 403), and the CLI keeps a cooldown after such an answer (`imobiliare doctor` shows it).
No site page, bundle or route table could be read without breaking that cooldown, so no feature of the site beyond the
three routes below has been inventoried, and none of the commands has ever been run against the live site. Everything
below rests on synthetic fixtures in the offline suite. Statuses: **done (offline only)**, **blocked** (needs a first
read of the live site), **needs test account**.

| Site feature | Command | Status |
|---|---|---|
| Search results (`/vanzare-{category}[/{county}[/{city}]]`, `/inchirieri-...`) | `search` (filters applied locally) | done (offline only) |
| One listing (`/oferta/{slug}-{id}`) | `detail` | done (offline only) |
| Public page payload | `raw` | done (offline only) |
| Local price history, snapshots, differences | `history snapshot`, `history show`, `diff` | done (offline only) |
| robots.txt policy | `doctor --live` | done (the only route read live: HTTP 200) |
| Agencies, developments, price statistics, map, saved ads and searches, alerts, my ads, messages, posting | | blocked (not inventoried) |
| Anything behind a login | | needs test account |

<!-- counts:start -->
Rows: 7. Done offline only 5 (robots.txt was read live), blocked 1, needs test account 1. The site's feature list is unknown (see above), so no total can be stated.
<!-- counts:end -->

## What unblocks the inventory

1. After the cooldown, one read of the site's route table, sitemap and navigation from a real browser session of the owner
   (the same way the Publi24 CLI uses the owner Chrome's Cloudflare clearance cookie through `cli-session`), recorded with
   REA (`rea observe-web-session`), then this table is filled in from it.
2. If the clearance cookie can be reused over plain HTTP with Chrome's TLS fingerprint (the Publi24 recipe), the CLI
   gets an `auth-import`-style bootstrap and `search` and `detail` can be verified live for the first time.
