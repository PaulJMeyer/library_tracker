# Library Tracker

`library-tracker` is a private Python application that connects reading data from **READO** with the online catalog of **Stadtbibliothek Bremen**.

Once a day it reads the READO wishlist, finds German print editions of every wished-for book, searches them in the Bremen catalog, keeps the library *Merkliste* in sync (adds found books, removes books that were read or abandoned) and sends a short Telegram overview of what can be borrowed in the central library or ordered from another branch, plus a reminder for loans due in the next 3 days.

```text
READO lists ──► metadata (Open Library, Google Books, DNB) ──► German ISBN candidates
                                                                   │
Telegram ◄── availability overview ◄── library Merkliste ◄── Bremen catalog search
```

The project started as an authenticated scraper for the library's personal wish list and grew step by step into this pipeline. Personal data never touches the public repository: the daily run happens in a separate private repository (see [Automation](#automation)).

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

### READO

Public READO lists can be synchronized independently:

- `wishlist`
- `second_wishlist` (optional: the wishlist of a second READO account, treated like the own wishlist)
- `tbr`
- `reading`
- `completed`
- `abandoned` (Abgebrochen)

List membership is stored separately from the bibliographic book cache, so moving a book between READO lists does not discard metadata that has already been resolved.

A list counts as empty only when the page loaded normally (no redirect, HTTP 2xx) and READO says it has no books ("keine Bücher", "0 Bücher", "Liste ist leer", ...). Then all memberships of that list end, without a warning. A page that shows neither book links nor such a message stays an error: the list is left unchanged and the run reports a warning. If a list that had books is suddenly empty, the run reports this once as a warning.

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

# READO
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
python -m library_tracker merkliste-cleanup  # remove books on finished READO lists from the Merkliste

# Diagnose: why do wishlist books (not) match? (reads stored state only)
python -m library_tracker match-report

# Database statistics: books per READO list, catalog matches, open ISBNs, last run
python -m library_tracker status
python -m library_tracker status --telegram   # answer to the bot command /status
```

`status` only reads the local database and prints counts, no titles: active books per READO list, wishlist books with a catalog hit, ISBNs of wishlist books that were never searched in the catalog, and the last `sync` run (start, end, warnings; a run without an end did not finish), the last Merkliste read and the last Telegram message.

With `--telegram`, `status` and `loan-stats` send their result as a compact Telegram message instead of printing it (`loan-stats` then shows 10 titles by default, at most 50). These are the answers to the bot commands `/status` and `/top`.


`library-match` checks one active READO wishlist entry and stops at the first catalog hit among its prioritized ISBN candidates. `match-books` works through all active wishlist books, stores every searched ISBN in `catalog_searches` and continues with the next ISBNs on the following run, so books with many editions are covered over several runs. It does not stop at the first hit: every edition found in the catalog is stored in `catalog_editions`. ISBNs without a hit are searched again after 30 days, found ISBNs never. `merkliste-add` puts every found edition on the Merkliste (English editions only if the catalog has no other edition of the book; e-book-only editions do not count, so an English hardcover is added when the catalog only has an e-book otherwise), skips catalog records that are already on the Merkliste (same copy number; title comparison if the catalog shows no copies) and retries failed additions on the next run. An edition that was added (or found on the Merkliste) earlier but whose catalog record is no longer on the Merkliste is added again. If the hit is an alternative edition (not the exact READO ISBN) and a single volume of a multi-volume edition ("Band 3", "Bd. 2", "Vol. 1"), it is not added but reported for manual review. Fully loaned Merkliste entries are no longer removed automatically. Records whose copies are all e-books of the Online-Zweigstelle are not added either (status `ebook`). `merkliste-cleanup` removes e-book-only entries and books, with all their editions, that are on a finished READO list (TBR, reading, completed, abandoned) and not on a wishlist; each book is checked once (state in `merkliste_removals`). Entries that belong to a book still on a wishlist are kept, and a book that comes back to a wishlist is added again. Titles are compared with a strict key (series part kept, subtitle after ':' and leading article dropped), copy numbers first wherever known.

`loan-stats` reads only stored snapshots (no network). Every `scrape`/`sync` run stores the status of each copy on the Merkliste; per copy and day (UTC) only the last snapshot counts, so extra manual runs do not skew the result. Reference-only copies, the prison library, e-books and copies with status `unbekannt` are ignored. For each title it shows the **loan quota** (share of observed copy-days on which a copy was loaned or ordered), the share of days on which **no** copy was free, the number of observed days and copies, and whether a copy was free on the last observed day. A high loan quota combined with a free copy today is what the planned "seltene Chance" marker will look for. The quota becomes meaningful after a few weeks of daily runs; use `--min-days` to hide titles with little data.


## Architecture

The refactor separates external systems, parsing, persistence and orchestration:

```text
CLI
 ↓
services/
 ├── library_scrape
 ├── reado_sync
 ├── metadata
 ├── library_matching
 ├── merkliste_cleanup
 ├── loan_statistics
 └── sync (full pipeline)
 ↓
clients/                    repositories/
 ├── library               ├── availability
 ├── reado                 ├── reado
 ├── openlibrary           ├── metadata
 ├── googlebooks           ├── matching
 ├── dnb                   ├── library_matches
 │                         ├── merkliste_removals
 │                         └── telegram_overviews
 └── telegram
        ↓                         ↓
external services               SQLite

parsers/library.py handles Bremen-specific HTML parsing.
```

Shared ISBN normalization lives in `isbn.py`, title comparison in `titles.py`, progress output in `progress.py` and console, Markdown and Telegram formatting (including showing each book once) in `output.py`; SQLite schema/migrations and the `open_database()` context manager remain in `database.py`; `models.py` contains the typed structures passed between layers.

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

READO_WISHLIST_URL=...
# optional: wishlist of a second READO account, shown in its own Telegram section
READO_SECOND_WISHLIST_URL=...
READO_SECOND_WISHLIST_NAME=...
READO_TBR_URL=...
READO_READING_URL=...
READO_COMPLETED_URL=...
READO_ABANDONED_URL=...

OPENLIBRARY_CONTACT_EMAIL=...
GOOGLE_BOOKS_API_KEY=...

TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```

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

A small Cloudflare Worker ([cloudflare-worker](cloudflare-worker/README.md), free tier, no personal data) starts the daily run on time at 03:17 Berlin time via `workflow_dispatch`, because GitHub's own schedule starts late or not at all on free accounts. It also receives Telegram bot commands (`/status`, `/top 10`, `/lauf`, `/hilfe`) from the configured chat only and starts a workflow in the private runner that answers in Telegram after about 1–2 minutes.

The scheduled pipeline (`sync --telegram`) runs these steps once a day; every step is cached, so a normal run only does new work:

1. read the READO lists (each list separately, one failing list does not block the others)
2. resolve metadata and editions for new wishlist books only
3. search the catalog for up to 15 not yet searched ISBNs per wishlist book (books without a hit first, then up to 150 ISBNs per run for further editions of books that already have one)
4. read the library Merkliste
5. remove e-book-only entries and books that moved to a finished READO list or left the second wishlist (books still on a wishlist are kept)
6. add newly found wishlist books and newly found editions of wishlist books (no e-books); if anything was added or removed, read the Merkliste again in a fresh library session
7. send the Telegram overview (loans due in the next 3 days first, then available, orderable, added, removed, warnings; each book listed once even with several editions), but only if it differs from the last message; runs with warnings always send, and so does every run while a loan is due soon; books on the optional second wishlist get their own section)


Planned features are listed in the [roadmap](ROADMAP.md).

## Safety and scope

This is a private tool for a personal library account.

Paid reservations (`Vormerkung`) must **never** be triggered automatically. Free branch orders may be considered later, but only behind explicit user confirmation. Public deployment and high-volume scraping are not goals of the project.
