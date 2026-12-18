# Library Tracker

`library-tracker` is a private Python application that connects reading data from **READO** with the online catalog of **Stadtbibliothek Bremen**.

Once a day it reads the READO wishlist, finds German print editions of every wished-for book, searches them in the Bremen catalog, keeps the library *Merkliste* in sync (adds found books, removes books that left the wishlist) and sends a short Telegram overview of what can be borrowed in the central library or ordered from another branch, plus a reminder for loans due in the next 3 days.

```mermaid
flowchart LR
    R["READO lists"] -->|"1 new wishlist books"| DB[("SQLite")]
    M["Open Library<br/>Google Books<br/>DNB"] -->|"2–3 ISBNs of other editions"| DB
    DB -->|"4 ISBN candidates"| C["Bremen catalog search"]
    C -->|"5 add found editions"| ML["Library Merkliste"]
    DB -->|"6 remove finished books"| ML
    ML -->|"availability snapshots"| DB
    ML -->|"7 overview, only on changes"| T["Telegram"]
```

The project started as an authenticated scraper for the library's personal wish list and grew step by step into this pipeline. Personal data never touches the public repository: the daily run happens in a separate private repository (see [Automation](#automation)).

## Try it: demo mode

No accounts needed. The demo runs the catalog search, the Merkliste cleanup and additions and the Telegram overview against an offline stand-in for the library catalog with fictional books, in a temporary database:

```bash
python -m pip install -e .
python -m library_tracker demo
```

```text
READO-Listen und Ausgaben (Beispieldaten):
  Wunschliste   Die Kartografin der Nebelinseln – zwei Ausgaben im Katalog, die zweite kommt dazu, ...
  Wunschliste   Kaffee mit Ada – in der Zentrale entliehen, in einer Zweigstelle frei → bestellbar
  ...
So sähe die Telegram-Nachricht aus:

📚 Merkliste – 02.12.2026

Ausleihbar in der Zentralbibliothek (2)
• Sterne über der Weser · 290 S.
• Die Kartografin der Nebelinseln · 412 S.

Bestellbar aus anderen Zweigstellen (1)
• Kaffee mit Ada · 236 S.

Neu auf der Merkliste (2)
• Sterne über der Weser
• Die Kartografin der Nebelinseln

Von der Merkliste entfernt (2)
• Gärten aus Glas
• Ein Sommer in Worpswede

Bitte prüfen, nicht hinzugefügt (1)
• Das Archiv der Wolken. Band 2
```

Each sample book shows one rule of the daily run: two editions shown once, a free branch copy ("bestellbar"), a reference-only copy that is ignored, a German edition found through the DNB, a single volume held back for review, an e-book and a finished book removed from the Merkliste, and a book the catalog does not have. The demo uses the real services and HTML parsers; only the library client (`demo/opac.py`) is replaced by an offline one, and the READO and metadata steps are seeded from `demo/sample_data.py`. `--db demo.db` keeps the database for a closer look (e.g. with `sqlite3`).

## Current capabilities

### Stadtbibliothek Bremen

- authenticated login with `requests.Session`, cookies and CSId
- read the personal library wish list across multiple pages
- parse titles, page counts (from the catalog's extent field), physical copies, branches, status and due dates
- distinguish Zentralbibliothek from branch libraries
- classify titles as `ausleihbar` (free copy in the Zentralbibliothek), `bestellbar` (free copy in another branch that can be ordered; prison library, reference-only copies and e-books of the Online-Zweigstelle excluded), `entliehen`, `bestellt` or `unbekannt`
- read current loans from the account page
- store copy metadata and availability snapshots in SQLite
- compute the loan quota per Merkliste title from the daily snapshots (`loan-stats`)
- search the catalog by ISBN, incrementally across runs (every searched ISBN is stored)
- add every catalog edition of a wishlist book to the library Merkliste (free "in die Merkliste" link only; the same catalog record is recognized by its copy numbers and added only once; e-book-only records are never added)
- free branch orders from Telegram with a confirmation step (`/bestellen`; only the free `doBestellung`, never the paid reservation `doVormerkung`)

### READO

**Since December 2026 the wishlists are sent to the Telegram bot.** READO answers automated browsers with a Cloudflare bot check, and when asked, READO declined to allow automated access and has no export. So library-tracker no longer reads READO itself. Instead the user opens a READO wishlist in their own browser and taps a bookmarklet (`library-tracker bookmarklet wishlist` / `second_wishlist` prints it): it scrolls the page to the end, collects the ISBNs of the book links on it and shows a ready message (`/wunschliste 978… 978…` or `/wunschliste2 …`) with a copy button. Sent to the bot, the Cloudflare Worker starts the command workflow, which compares the list with the database and answers ("Deine Wunschliste gespeichert: 52 Bücher, ➕ 3 neu …, ➖ 1 nicht mehr drauf …, Alex' Wunschliste: 38 Bücher, Stand 11.12."), and keeps it as an artifact of its own (`wishlist`, `second-wishlist`). The daily run applies the newest list of each (`WISHLIST_FILE`, `SECOND_WISHLIST_FILE`).

The two wishlists stay independent, as with two READO profiles: which list a message is for is fixed by the bookmarklet, not by the page; sending one list never changes the other; and a book leaves the Merkliste only when it is on neither wishlist. A book that is read moves to another READO list and so leaves the wishlist, which is enough to remove it. A list that was never sent, or whose artifact expired after 90 days, keeps its stored state. READO only sees a normal page view by the user.

The direct READO reading below is still there (for READO accounts that allow it), but only runs when a `READO_*` variable is set.

Public READO lists can be synchronized independently:

- `wishlist`
- `second_wishlist` (optional: the wishlist of a second READO account, treated like the own wishlist)
- `tbr`
- `reading`
- `completed`
- `abandoned` (Abgebrochen)

The daily run only reads the wishlists. The finished lists (`tbr`, `reading`, `completed`, `abandoned`) are read only with `READO_FINISHED_LISTS=1`: a book that leaves a wishlist leaves the Merkliste anyway, so they only matter for Merkliste entries that never came from a wishlist, and each list is one more READO request. Merkliste entries that belong to no wishlist book (for example from before library-tracker) are listed by `unlisted-entries` (`/alt`) and can be removed there with one confirmed button.

List membership is stored separately from the bibliographic book cache, so moving a book between READO lists does not discard metadata that has already been resolved.

A list counts as empty only when the page loaded normally (no redirect, HTTP 2xx) and READO says it has no books ("keine Bücher", "0 Bücher", "Liste ist leer", ...). Then all memberships of that list end, without a warning. A page that shows neither book links nor such a message stays an error: the list is left unchanged and the run reports a warning. If a list that had books is suddenly empty, the run reports this once as a warning.

Since December 2026 READO sometimes answers automated browsers with a Cloudflare bot check ("Just a moment...") instead of the page. The tracker recognizes that page, does not try to get past it, stops reading READO for the rest of the run and sends **one** warning instead of one per profile and list: "READO blockiert gerade den automatischen Zugriff (Cloudflare-Prüfung), verwende Listen vom 14.12.". The rest of the run (catalog, Merkliste, Telegram overview) works with the READO lists stored at that date.

After such a block the tracker leaves READO alone for a while instead of running into the check every day: it tries again after 1, 2, 4 and then every 7 days (table `reado_blocks`). Only these attempts warn, and the warning names the next one ("…; nächster Versuch am 20.12."); on the days in between the run only logs the pause. The first attempt that gets through ends the pause, and READO is read daily again.

### Bibliographic resolution

- Open Library resolves READO ISBNs to works
- unresolved Open Library ISBNs can fall back to Google Books
- Open Library editions are cached for active wishlist works
- German and English editions are retained
- explicit ebook/audio formats are excluded from print candidates
- editions without a language tag count as German when their ISBN starts with 978-3
- ISBN-10-only editions get a derived ISBN-13
- Google-Books-only ISBNs are linked to an Open Library work by title/author search
- the Deutsche Nationalbibliothek (public SRU interface, no key) is searched by ISBN and by
  title/author for German print editions, which covers German titles and translations that
  Open Library and Google Books miss
- catalog ISBN candidates are prioritized as:
  1. original READO ISBN
  2. confirmed German print edition (Open Library)
  3. German print edition (DNB)
  4. German edition with unknown physical format
  5. English edition

A real end-to-end match is already verified where the original READO ISBN was not found in Bremen but an alternative German edition of the same work was.

## CLI

```bash
# Offline demo with fictional books (no accounts, no network)
python -m library_tracker demo

# Full pipeline: READO -> metadata -> catalog -> Merkliste -> overview
python -m library_tracker sync
python -m library_tracker sync --telegram            # only sends if the overview changed
python -m library_tracker sync --telegram --always   # send even if nothing changed

# Library wish-list scrape + availability history
python -m library_tracker
python -m library_tracker scrape
python -m library_tracker scrape --telegram   # also send the overview via Telegram
python -m library_tracker telegram-test

# Availability history for one physical copy
python -m library_tracker history <media_number>

# Loan quota per Merkliste title (from the stored daily snapshots, highest first)
python -m library_tracker loan-stats
python -m library_tracker loan-stats --top 10 --min-days 14
python -m library_tracker loan-stats --top 10 --telegram   # answer to the bot command /top 10

# Weekly summary of the last 7 days (from the database; the daily run sends it on Sundays)
python -m library_tracker weekly-report
python -m library_tracker weekly-report --telegram

# Wishlists sent to the bot (the command workflow runs this for /wunschliste, /wunschliste2)
python -m library_tracker wishlist-import wishlist --isbns "978… 978…" --out lists/wishlist.txt
python -m library_tracker bookmarklet wishlist           # javascript: address for the bookmark
python -m library_tracker bookmarklet second_wishlist --source   # readable JavaScript

# READO (direct reading, only where READO allows it)
python -m library_tracker reado-wishlist
python -m library_tracker reado-sync
python -m library_tracker reado-sync --headless

# Bibliographic metadata
python -m library_tracker openlibrary-resolve
python -m library_tracker googlebooks-resolve
python -m library_tracker openlibrary-link-titles     # title/author search for Google-Books-only ISBNs
python -m library_tracker openlibrary-editions
python -m library_tracker openlibrary-editions --refresh   # reload editions after parser improvements
python -m library_tracker dnb-editions          # German print editions from the Deutsche Nationalbibliothek

# Bremen catalog
python -m library_tracker library-search <isbn>
python -m library_tracker library-match <reado_isbn>
python -m library_tracker match-books        # search up to 15 new ISBNs per wishlist book
python -m library_tracker merkliste-add      # add found books to the library Merkliste
python -m library_tracker merkliste-cleanup  # remove books that left a wishlist (and e-books etc.) from the Merkliste

# Merkliste entries that belong to no wishlist book (bot command /alt and its button)
python -m library_tracker unlisted-entries                        # list them (last daily run)
python -m library_tracker unlisted-remove <fingerprint> --confirm # remove exactly the listed ones

# Diagnose: why do wishlist books (not) match? (reads stored state only)
python -m library_tracker match-report

# Wishlist books that are NOT on the Merkliste, grouped by reason, to check by hand
python -m library_tracker missing-books
python -m library_tracker missing-books --telegram   # answer to the bot command /fehlend

# Free branch orders (bot command /bestellen and its buttons; never a paid reservation)
python -m library_tracker order-list                      # Bestellbar books of the last run with copy numbers
python -m library_tracker order-preview <copy number>     # check at the library, orders nothing
python -m library_tracker order <copy number> --confirm   # send the FREE order

# Database statistics: books per READO list, catalog matches, open ISBNs, last run
python -m library_tracker status
python -m library_tracker status --telegram   # answer to the bot command /status
```

`status` only reads the local database and prints counts, no titles: active books per READO list, wishlist books with a catalog hit, ISBNs of wishlist books that were never searched in the catalog, and the last `sync` run (start, end, warnings; a run without an end did not finish), the last Merkliste read and the last Telegram message.

`missing-books` lists every active book of both wishlists that is not on the Merkliste, with title, author, whose wishlist it is and the READO ISBN, grouped by reason: never found in the catalog (with how many of the known ISBNs were searched and why there are no further editions), found only as an e-book (never counts as found), only a single volume of a multi-volume edition was found ("Bitte prüfen"), the search is still running (ISBNs open) or it was found and is added by the next run. It reads the database only. Use it to check the catalog by hand: if the library has none of the "not found" books, matching works; if it has one, that book shows where matching fails.

With `--telegram`, `status` and `loan-stats` send their result as a compact Telegram message instead of printing it (`loan-stats` then shows 10 titles by default, at most 50). These are the answers to the bot commands `/status` and `/top`; `missing-books --telegram` answers `/fehlend`.

`unlisted-entries` lists the Merkliste entries of the last daily run that belong to no book on either wishlist (compared by catalog title and copy number of every stored edition; e-books are left out because the daily run removes them anyway; nothing is listed while no wishlist has a book). With `--telegram` (bot command `/alt`) the list comes with a button "🗑 Alle N entfernen" (`ar:<fingerprint>:<minute>`, valid 30 minutes) and "✖️ Abbrechen". The button runs `unlisted-remove <fingerprint> --confirm`: it logs in, reads the Merkliste again and removes the entries only if they are still exactly the listed ones (same fingerprint of their titles); otherwise it removes nothing and sends the current list with a new button. A book that should stay goes on a READO wishlist instead; from the next daily run on it is no longer listed.

`order-list`, `order-preview` and `order --confirm` are the three steps of a free branch order from Telegram (`/bestellen`): the list of books that were Bestellbar in the last daily run (one button per book), a check at the library that sends nothing (log in with the pickup library `LIBRARY_PICKUP_BRANCH`, default Zentralbibliothek; open the book's Merkliste entry; the book must be Bestellbar right now and the library must offer the free order `doBestellung`; the link itself is not opened, because opening it already places the order) with a confirm button that is valid for 30 minutes, and the order itself, which repeats every check, opens the free order link and reports the library's answer (nothing on the page after it is submitted). The OPAC labels the free order and the paid reservation (`doVormerkung`, 1 €) with the same "auswählen" button; library-tracker never follows a reservation link and refuses every link that mentions a reservation or a fee. `order` without `--confirm` does nothing.

`weekly-report` builds the weekly summary of the last 7 days from the database only: new wishlist books, titles added to or removed from the Merkliste, books that became free (borrowable or orderable; orderable ones marked "(bestellbar)") or loaned compared with the week before, the ⭐ chances of the week, the three most loaned books (all editions together, loan quota over all observed days, because loans usually last several weeks), current loans with due dates (only in the daily run, which reads the library account) and the status (wishlist books, catalog hits, open ISBNs, runs and runs with warnings). `sync --telegram` sends it as a second message on the report day (Sunday by default, `WEEKLY_REPORT_WEEKDAY=1`…`7`, `0` turns it off), the very first one on the next run; a missed report day is caught up on the next run. If the report fails, the daily run still counts as successful.


`library-match` checks one active READO wishlist entry and stops at the first catalog hit among its prioritized ISBN candidates. `match-books` works through all active wishlist books, stores every searched ISBN in `catalog_searches` and continues with the next ISBNs on the following run, so books with many editions are covered over several runs. It does not stop at the first hit: every edition found in the catalog is stored in `catalog_editions`. ISBNs without a hit are searched again after 30 days, found ISBNs never. `merkliste-add` puts every found edition on the Merkliste (English editions only if the catalog has no other edition of the book; e-book-only editions do not count, so an English hardcover is added when the catalog only has an e-book otherwise), skips catalog records that are already on the Merkliste (same copy number; title comparison if the catalog shows no copies) and retries failed additions with growing pauses: the next day, then after 2, 4, 8 and 16 days and then every 30 days (counter `memorize_failures`, reset by any other result). Only the first failure of an edition is a warning (the Telegram message names the titles); repeated failures are only logged, so they no longer force a Telegram message and a failed workflow run every day. `missing-books` still lists such books as pending. An edition that was added (or found on the Merkliste) earlier but whose catalog record is no longer on the Merkliste is added again. If the hit is an alternative edition (not the exact READO ISBN) and a single volume of a multi-volume edition ("Band 3", "Bd. 2", "Vol. 1"), it is not added but reported for manual review. An alternative edition found by a title search (DNB editions, and Open Library editions when the work was only linked by title) whose catalog title has the same main title as the wanted book but names another book after it ("Westwell - hot & cold" for "Westwell - Adam & Valerie"), or a numbered later part with its own name when the wanted title has no subtitle ("Red Rising - Zeitalter des Lichts, 1" for "Red Rising"), is another book of the series: it is not added (status `other_title`) and counts as not found. The same holds for an alternative edition that is a graphic novel, comic or manga (by its catalog title) or has fewer than 80 pages (by its extent): it is an adaptation, not the wanted book. The exact READO ISBN is always added. Editions of an Open Library work found by ISBN are not checked this way, because translations often carry other subtitles. Fully loaned Merkliste entries are no longer removed automatically. Records whose copies are all e-books of the Online-Zweigstelle are not added either (status `ebook`); when one ISBN finds several catalog records (e.g. a print edition and an e-book listing the print ISBN), the first one that is not e-book only is used. `merkliste-cleanup` removes e-book-only entries, entries library-tracker added for another book of a series or as a graphic novel, comic, manga or alternative edition under 80 pages before those were skipped (see `other_title` above; the exact READO ISBN is never removed this way; entries that were already on the Merkliste are kept, a failed removal is retried) and books, with all their editions, that are on a finished READO list (TBR, reading, completed, abandoned) or were deleted from one of the wishlists, and are not on a wishlist now (a wishlist that has no book at all removes nothing, because that rather means a failed load); each book is checked once (state in `merkliste_removals`). Every entry is deleted in the library session that read the Merkliste, because the checkbox values of the entries change with every login. The entry's page is opened right before the delete (the OPAC only deletes from the page shown last), the entry is named by its own checkbox on that page, the OPAC must answer "Einträge wurden gelöscht", and a removal only counts once a new read of the Merkliste no longer shows the entry; otherwise it is reported as failed (the Telegram warning names the titles) and retried; if other entries vanished as well, the removal is reported as failed too. Entries that belong to a book still on a wishlist are kept, and a book that comes back to a wishlist is added again. Titles are compared with a strict key (series part kept, subtitle after ':' and leading article dropped), copy numbers first wherever known.

`loan-stats` reads only stored snapshots (no network). Every `scrape`/`sync` run stores the status of each copy on the Merkliste; per copy and day (UTC) only the last snapshot counts, so extra manual runs do not skew the result. Reference-only copies, the prison library, e-books and copies with status `unbekannt` are ignored. For each title it shows the **loan quota** (share of observed copy-days on which a copy was loaned or ordered), the share of days on which **no** copy was free, the number of observed days and copies, and whether a copy was free on the last observed day. The quota becomes meaningful after a few weeks of daily runs; use `--min-days` to hide titles with little data.

The Telegram overview marks a book with ⭐ **seltene Chance** when it can be borrowed or ordered today although on at least 75 % of the observed days before today no copy was free (all editions of the book counted together). New books are left out until the first snapshot is at least 28 days old, so a few unlucky days do not count. Both thresholds can be changed with `RARE_CHANCE_MIN_DAYS` (days) and `RARE_CHANCE_MIN_QUOTA` (`0.75` or `75`). A legend line explains the star whenever one is shown.


## Architecture

The code separates external systems, parsing, persistence and orchestration. Dependencies only point downwards:

```mermaid
flowchart TD
    CLI["cli.py<br/>commands, console output"] --> S["services/<br/>sync (daily pipeline) · reado_sync · metadata · library_matching<br/>merkliste_cleanup · library_scrape · loan_statistics"]
    S --> CL["clients/<br/>library · reado · openlibrary · googlebooks · dnb · telegram"]
    S --> RP["repositories/<br/>all SQL"]
    CL --> P["parsers/library.py<br/>OPAC HTML"]
    CL --> EXT(["READO · Bremen OPAC · Open Library<br/>Google Books · DNB · Telegram"])
    RP --> DB[("SQLite")]
    DEMO["demo/<br/>offline catalog + sample data"] -.->|"replaces clients/library"| S
```

Deployment keeps personal data out of this repository:

```mermaid
flowchart LR
    PUB["Public repo<br/>code, tests, CI"] -->|"pip install from GitHub"| PRIV["Private runner repo<br/>daily GitHub Actions run,<br/>secrets, SQLite as artifact"]
    PRIV --> TG["Telegram"]
```

Shared ISBN normalization lives in `isbn.py`, title comparison in `titles.py`, progress output in `progress.py` and console and Markdown formatting (including showing each book once) in `output.py`, the Telegram messages of the daily run in `telegram_messages.py`; SQLite schema, versioned migrations and the `open_database()` context manager remain in `database.py`, log setup (text or JSON lines with run id and step) in `logging_config.py`; `models.py` contains the typed structures passed between layers.

See [PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md) for the detailed module map.

## Installation

```bash
python -m pip install -e ".[dev]"
```

For READO browser automation install the Playwright Chromium runtime once:

```bash
playwright install chromium
```

Local configuration belongs in `.env` and is ignored by Git:

```text
LIBRARY_USERNAME=...
LIBRARY_PASSWORD=...

# READO user name (or profile URL): the list links are read from the public
# profile on every run, so changed list IDs and deleted lists need no new config
READO_PROFILE=...
# optional: profile of a second READO account, its wishlist gets its own Telegram section
READO_SECOND_PROFILE=...
READO_SECOND_WISHLIST_NAME=...

# fallback without a profile (or when the profile cannot be read): fixed list links
READO_WISHLIST_URL=...
READO_SECOND_WISHLIST_URL=...
# optional: also read the finished lists (from the profile, else from these links)
READO_FINISHED_LISTS=1
READO_TBR_URL=...
READO_READING_URL=...
READO_COMPLETED_URL=...
READO_ABANDONED_URL=...

OPENLIBRARY_CONTACT_EMAIL=...
GOOGLE_BOOKS_API_KEY=...

TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# optional: thresholds of the "seltene Chance" marker (defaults: 28 days, 75 %)
RARE_CHANCE_MIN_DAYS=28
RARE_CHANCE_MIN_QUOTA=0.75
# optional: weekday of the weekly summary (1 = Monday ... 7 = Sunday, 0 = none; default 7)
WEEKLY_REPORT_WEEKDAY=7

# optional logging (see "Logging and database migrations")
LOG_LEVEL=INFO        # DEBUG, INFO, WARNING, ERROR
LOG_FORMAT=text       # text or json (one JSON object per line)
LOG_FILE=             # also append the log to this file
```

## Logging and database migrations

Progress, warnings and errors go to stderr as one structured line each, so stdout stays for results. During `sync` every line carries the run id (the row in `sync_runs`) and the pipeline step; each step logs its start, its end with the duration and, if it fails, a `WARNING` with the error type. Unexpected errors are logged as `ERROR` with the traceback. In a long Actions log, search for `WARNING`, `ERROR` or a step name:

```text
2026-12-07T02:17:41+00:00 INFO    [run=42 step=Katalogsuche] Schritt beendet duration_s=12.4
2026-12-07T02:17:55+00:00 WARNING [run=42 step=Merkliste lesen] Schritt fehlgeschlagen: Login failed error=LibraryClientError duration_s=3.1
```

`LOG_FORMAT=json` writes one JSON object per line (`time`, `level`, `logger`, `message`, `run_id`, `step` and fields like `duration_s`) for log tools on a server, `LOG_FILE` additionally appends to a file, `LOG_LEVEL` sets the threshold. The daily run logs titles and ISBNs, which is fine in the private runner; do not publish its logs.

The SQLite schema is versioned with `PRAGMA user_version`. A new database is created at the current version; an existing one runs only the migrations it is missing, each in its own transaction together with the new version number, so a failed migration leaves the last good state and is retried on the next run. Before the first pending migration a file database is copied to `<name>.backup-v<old version>` (only `data/library_tracker.db` is uploaded by the private runner, the copy stays local). A database written by a newer library-tracker is refused instead of being changed. Databases from before versioning count as version 0; migration 1 contains the checks that used to run on every start.

To change the schema: change `SCHEMA_SQL` in `database.py` to the new state and append a function to `MIGRATIONS` that brings an existing database there (e.g. `ALTER TABLE ... ADD COLUMN`). Never change or reorder a released migration. Indexes on new columns belong in the migration, because `SCHEMA_SQL` also runs on old databases before migrating.

## Development checks

```bash
ruff check .
ruff format --check .
mypy
python -m pytest --cov=library_tracker --cov-report=term-missing -v
(cd cloudflare-worker && npm test)   # Cloudflare Worker, Node.js 22, no dependencies
```

`ruff format .` formats the code (line length 100); the one-time reformat commit is listed in `.git-blame-ignore-revs`, so `git blame` skips it.

The refactored test suite favors focused behavioral tests over maintaining a specific coverage percentage.

## Automation

The public repository only runs CI (`ruff`, `mypy`, `pytest` and the Worker tests) on pushes and pull requests.

Scheduled runs that use personal credentials or produce personal data (library scrape, SQLite database, results overview) run in a separate private repository, so logs and artifacts are never public. See [docs/private-runner](docs/private-runner/README.md) for the workflow template and setup.

A small Cloudflare Worker ([cloudflare-worker](cloudflare-worker/README.md), free tier, no personal data) starts the daily run on time at 03:17 Berlin time via `workflow_dispatch`, because GitHub's own schedule starts late or not at all on free accounts. It also receives Telegram bot commands (`/status`, `/top 10`, `/fehlend`, `/bestellen`, `/alt`, `/lauf`, `/hilfe`) and button taps (free branch orders with a confirmation step, removing Merkliste entries without a wishlist book) from the configured chat only and starts a workflow in the private runner that answers in Telegram after about 1–2 minutes.

The scheduled pipeline (`sync --telegram`) runs these steps once a day; every step is cached, so a normal run only does new work:

1. find the READO lists on the public profile (`READO_PROFILE`; lists the profile no longer shows are skipped, fixed `READO_*_URL` links are the fallback) and read them (each list separately, one failing list does not block the others)
2. resolve metadata and editions for new wishlist books only
3. search the catalog for up to 15 not yet searched ISBNs per wishlist book (books without a hit first, then up to 150 ISBNs per run for further editions of books that already have one)
4. read the library Merkliste
5. remove e-book-only entries, entries added for another book of the same series, and books that left a wishlist (or are on a finished READO list, with `READO_FINISHED_LISTS=1`) (books still on a wishlist are kept; a wishlist that is suddenly empty removes nothing)
6. add newly found wishlist books and newly found editions of wishlist books (no e-books); if anything was added or removed, read the Merkliste again in a fresh library session
7. send the Telegram overview (loans due in the next 3 days first, then available, orderable, added, removed, warnings; each book listed once even with several editions, shortest first, as title without subtitle plus page count; books that were not in that section of the last sent overview are marked 🆕, books that are usually unavailable are marked ⭐ "seltene Chance"), but only if it differs from the last message (the 🆕 and ⭐ markers alone never count as a change); runs with warnings always send, and so does every run while a loan is due soon; books on the optional second wishlist get their own section, and added, removed and review titles from it name their owner, e.g. "(Name)" or "(du + Name)"); on Sundays a weekly summary follows as a second message


Planned features are listed in the [roadmap](ROADMAP.md).

## Safety and scope

This is a private tool for a personal library account.

Paid reservations (`Vormerkung`) must **never** be triggered, neither automatically nor by a button. Free branch orders (`Bestellung`) are only sent after an explicit confirmation in Telegram (`/bestellen`, then the book, then "✅ Ja, kostenlos bestellen" within 30 minutes), and every link is checked to be the free order. Public deployment and high-volume scraping are not goals of the project.
