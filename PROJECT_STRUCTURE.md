# Project Structure – Library Tracker

This document describes the refactored architecture and the responsibility of each module.

## Directory tree

```text
library_tracker/
├── library_tracker/
│   ├── __init__.py
│   ├── __main__.py
│   ├── bot_replies.py
│   ├── cli.py
│   ├── config.py
│   ├── database.py
│   ├── isbn.py
│   ├── models.py
│   ├── order_messages.py
│   ├── output.py
│   ├── bookmarklet.py
│   ├── logging_config.py
│   ├── progress.py
│   ├── telegram_messages.py
│   ├── unlisted_messages.py
│   ├── titles.py
│   ├── clients/
│   │   ├── __init__.py
│   │   ├── dnb.py
│   │   ├── library.py
│   │   ├── reado.py
│   │   ├── openlibrary.py
│   │   ├── googlebooks.py
│   │   └── telegram.py
│   ├── parsers/
│   │   ├── __init__.py
│   │   ├── branch_order.py
│   │   └── library.py
│   ├── demo/
│   │   ├── __init__.py
│   │   ├── opac.py
│   │   ├── runner.py
│   │   └── sample_data.py
│   ├── repositories/
│   │   ├── __init__.py
│   │   ├── availability.py
│   │   ├── reado.py
│   │   ├── metadata.py
│   │   ├── matching.py
│   │   ├── library_matches.py
│   │   ├── merkliste_removals.py
│   │   ├── status.py
│   │   ├── telegram_overviews.py
│   │   └── weekly_reports.py
│   └── services/
│       ├── __init__.py
│       ├── branch_orders.py
│       ├── library_scrape.py
│       ├── reado_lists.py
│       ├── reado_sync.py
│       ├── wishlist_import.py
│       ├── metadata.py
│       ├── library_matching.py
│       ├── merkliste_cleanup.py
│       ├── loan_statistics.py
│       ├── weekly_report.py
│       ├── unlisted_entries.py
│       └── sync.py
├── tests/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_bot_replies.py
│   ├── test_cli.py
│   ├── test_database.py
│   ├── test_logging.py
│   ├── test_demo.py
│   ├── test_dnb.py
│   ├── test_entrypoint.py
│   ├── test_googlebooks.py
│   ├── test_telegram.py
│   ├── test_telegram_overviews.py
│   ├── test_isbn.py
│   ├── test_library_client.py
│   ├── test_merkliste_cleanup.py
│   ├── test_merkliste_sync.py
│   ├── test_library_parsers.py
│   ├── test_loan_statistics.py
│   ├── test_openlibrary.py
│   ├── test_output.py
│   ├── test_reado.py
│   ├── test_series_titles.py
│   ├── test_reado_lists.py
│   ├── test_wishlist_import.py
│   ├── test_unlisted_entries.py
│   ├── test_repositories.py
│   ├── test_services.py
│   ├── test_weekly_report.py
│   └── test_status.py
├── .github/
│   ├── AI_CONTEXT.md
│   └── workflows/
│       └── ci.yml
├── cloudflare-worker/
│   ├── README.md
│   ├── worker.js
│   ├── wrangler.toml
│   ├── package.json
│   └── test/
│       └── worker.test.js
├── .git-blame-ignore-revs
├── docs/
│   └── private-runner/
│       ├── README.md
│       ├── command.yml
│       └── daily.yml
├── data/
│   └── library_tracker.db
├── .env
├── .gitignore
├── pyproject.toml
├── README.md
├── PROJECT_STRUCTURE.md
└── ROADMAP.md
```

`data/`, `.env`, `results.md`, coverage artifacts and local IDE files are ignored by Git.

## Dependency direction

```text
cli.py
  ↓
services/
  ↓              ↓
clients/     repositories/
  ↓              ↓
parsers/        SQLite

shared: config.py, isbn.py, models.py, database.py, logging_config.py, output.py, telegram_messages.py, bot_replies.py, progress.py, titles.py

demo/ uses services/ with an offline library client instead of clients/library.py
```

The important rule is that the CLI routes commands but does not contain the business workflows. External HTTP details live in clients; SQL lives in repositories; multi-step operations live in services.

## Core modules

### `cli.py`

The public command-line router. It defines commands, delegates to services/repositories and prints compact summaries. The previous large command implementation was split so the CLI no longer owns metadata resolution, READO synchronization or library matching logic.

### `config.py`

Central configuration boundary:

- loads `.env`
- defines READO list types (including the optional `second_wishlist`) and their environment variables
- `WISHLIST_TYPES` / `WISHLIST_TYPES_SQL`: both wishlists, shared by all queries that ask "is this book on a wishlist?"
- provides `require_env()`, `get_reado_list_url()`, `configured_reado_list_types()`, `second_wishlist_heading()`, `second_wishlist_owner()`, `get_telegram_settings()`, `rare_chance_settings()` (thresholds of the "seltene Chance" marker, defaults 28 days and 75 %) and `weekly_report_weekday()`; `LOCAL_TIMEZONE` (Europe/Berlin) decides the report day
- stores external base URLs

### `isbn.py`

One shared `normalize_isbn()` implementation used by the library catalog, Open Library and Google Books clients.

### `output.py`

Formatting only, no network or database access:

- console and Markdown output of the library scrape
- `merge_duplicate_items()`: shows each book once when several editions are on the Merkliste (same title key and same numbers such as "Band 2", so series volumes stay separate)
- `format_match_report()` for `match-report`, `format_database_status()` for `status`, `format_loan_statistics()` for `loan-stats`

### `telegram_messages.py`

Formatting only: the Telegram HTML messages of the daily run.

- `format_telegram_message()`: overview with the loan reminder, "Ausleihbar", "Bestellbar", added/removed titles, "Bitte prüfen", warnings and the optional second-wishlist section (`_split_by_wishlist()`); one line per book (`short_title()` without subtitle, page count), sorted by page count with books without a count last; books whose `overview_book_key()` (status + title key) is missing from the last sent overview get 🆕, books in `rare_books` get ⭐ plus a legend line
- `due_soon_loans()` / `format_loan_reminders()`: loans due within 3 days (overdue included), shown first as "Bald zurückgeben" with a daily countdown ("fällig morgen", "in 2 Tagen")
- `origin_label()`: whose wishlist a book comes from (" (Name)", " (du + Name)", nothing for own books), shown for added, removed and review titles and in the weekly summary
- `format_weekly_report()`: the weekly summary, one helper per section, empty sections left out

### `bot_replies.py`

Formatting only: Telegram answers to the bot commands `/status` (`format_status_reply()`, same counts as `status`) , `/top N` (`format_top_reply()`, compact list of the most loaned titles) and `/fehlend` (`format_missing_books()`, wishlist books not on the Merkliste grouped by reason; also the plain console output of `missing-books`). Used by `status --telegram`, `loan-stats --telegram` and `missing-books --telegram`.

### `order_messages.py`

Formatting only: Telegram messages and inline buttons of a free branch order (`/bestellen`): `format_order_list()` (one `ob:<copy number>` button per Bestellbar book), `format_order_preview()` (what the library shows, "✅ Ja, kostenlos bestellen" with `ok:<copy number>:<minute>` and "✖️ Abbrechen" `x`), `format_order_result()` and `format_order_refused()`.

### `unlisted_messages.py`

Formatting only: Telegram messages of `/alt`: `format_unlisted_list()` (Merkliste entries without a wishlist book, "🗑 Alle N entfernen" with `ar:<fingerprint>:<minute>` and "✖️ Abbrechen" `x`; also the current list when the Merkliste changed in between), `format_unlisted_removal()` and `format_unlisted_refused()`.

### `cloudflare-worker/`

A single-file Cloudflare Worker (JavaScript, no dependencies, tested with `node --test` in CI). Its cron triggers start the private runner's `daily.yml` at 03:17 Berlin time via `workflow_dispatch`; its `/telegram` webhook accepts commands from the configured chat only (secret token header) and starts `command.yml` (`/status`, `/top`, `/fehlend`, `/bestellen`, `/alt`) or `daily.yml` (`/lauf`). Button taps (`callback_query`) are mapped by `CALLBACK_ACTIONS` (`ob` = check an order, `ok` = confirm it, `ar` = remove the entries `/alt` listed, both only within 30 minutes and after removing the buttons, `x` = cancel) to `command.yml` with the copy number or list fingerprint as `target`; renew buttons can be added there later. It never handles personal data. `/setup` registers the webhook (messages and button taps) and the command menu.

### `progress.py`

`log()`: progress messages of long-running steps become INFO records of the package logger (stderr), so stdout stays for results. Services take it as the default `progress`/`log` callback; tests pass their own.

### `logging_config.py`

- `configure_logging()`: called once in `cli.main()`; `LOG_LEVEL`, `LOG_FORMAT` (`text` or `json`), `LOG_FILE`
- `get_logger(name)`: logger below `library_tracker`
- `log_run(run_id)` / `log_step(name)`: context managers that add the sync run id and the pipeline step to every record inside them (`SyncReport.step()` and `cli._run_sync()` use them)
- `TextFormatter` (one readable line, UTC time, `[run=… step=…]`, extra fields as `key=value`) and `JsonFormatter` (one JSON object per line)

### `titles.py`

Title helpers shared by the catalog, Open Library and DNB code:

- `strip_sort_markers()`: removes the catalog's non-sorting markers ("¬Der¬ Fremde")
- `normalize_title()`: loose comparison for metadata matching (drops subtitles after ':' or ' - ')
- `merkliste_title_key()`: when two catalog titles count as the same book (overview merging, second-wishlist section, Merkliste add and cleanup). Keeps series titles like "Reihe - Teil 1" apart, drops subtitles after ':' and a leading article. Copy numbers are compared first wherever they are known.
- `subtitle_conflict()`: whether a catalog title is another book of the same series as the wanted book (same main title, a different book named after it: "Westwell - hot & cold" vs. "Westwell - Adam & Valerie"); generic subtitles ("Roman") never conflict, and a wanted title without a subtitle only conflicts with a numbered later part that has its own name ("Red Rising - Zeitalter des Lichts, 1" for "Red Rising"; "Band 1" alone does not)
- `book_key()` / `book_key_text()`: title key plus the numbers in the title ("Band 2"), so volumes stay apart; used to merge editions in the overview and for the "seltene Chance" statistics

### `models.py`

Typed contracts shared between layers. Important groups:

- library: `Copy`, `Item`, `Loan`, `AvailabilitySnapshot`
- library wish list: `MemorizeEntry`, `MemorizePage`
- READO: `ReadoListEntry`, `ReadoListSyncResult`, `ReadoListType`
- metadata: Open Library and Google Books resolution/edition structures
- matching: `LibraryIsbnCandidate`, `LibraryMatchAttempt`, `LibraryMatchResult`

### `database.py`

Owns SQLite infrastructure only:

- connection creation (`get_connection()`, path `data/library_tracker.db` unless given)
- `use_database(path)`: context manager that points `open_database()` at another file (used by the demo mode)
- `open_database()`: context manager used by services and the CLI; opens, initializes and closes the database
- foreign-key activation
- complete schema initialization (`SCHEMA_SQL`, always the current schema)
- versioned migrations: `MIGRATIONS` (append only), `SCHEMA_VERSION`, `get_schema_version()` (`PRAGMA user_version`); `initialize_database()` stamps a new database with the current version, runs only the missing migrations on an existing one (each in a transaction with its version number, after a `<db>.backup-v<N>` copy) and raises `DatabaseVersionError` for a database from a newer version
- migration 1 bundles the checks from before versioning: the legacy `reado_books.on_wishlist` column to list memberships, the rebuild of `library_matches`/`catalog_editions` when their status CHECK constraint is older than the newest status, and added columns of `telegram_overviews` and `dnb_lookups`
- migration 2 adds `catalog_editions.memorize_failures`; editions already `failed` start at 1, so they do not warn again
- migration 3 adds `reado_blocks` (the pause after a READO bot check)
- consistency rule on every start: each first match is also a catalog edition

The schema is created with one `executescript()` block rather than many repeated setup calls.

## Clients

### `clients/library.py`

One authenticated boundary for Stadtbibliothek Bremen. A `LibraryClient` contains the active `requests.Session` and CSId.

Responsibilities:

- login
- throttled GET/POST requests
- library wish-list pagination
- wish-list removal requests
- availability-page loading
- account-page loading
- ISBN catalog search
- free branch orders: `login(start_url=pickup_start_url(...))` logs in from the pickup library's profile (opening the usual login page would reset it), `place_free_order()` opens only `doBestellung` links (which places the order at once) and refuses anything that mentions a reservation or a fee

The client does not parse domain data itself; it delegates HTML interpretation to `parsers/library.py`.

### `clients/reado.py`

Playwright integration for public READO lists:

- validates READO list URLs
- scrolls dynamically loaded lists
- extracts ISBN-bearing book links
- deduplicates entries
- tells an empty list (page loaded, no redirect, READO says "keine Bücher"/"0 Bücher"/"Liste ist leer") from a list that failed to load (`ReadoError`)
- recognizes the Cloudflare bot check ("Just a moment...") that READO shows automated browsers since December 2026 (`ReadoBlockedError`, a subclass of `ReadoError`)
- `parse_profile_lists()` / `read_profile_lists()`: list URLs from a public profile page (section headings "Wishlist", "Stack", "Reading", "Read", "Abandoned"; "Favorites" is ignored)

### `clients/openlibrary.py`

Open Library integration:

- batch work resolution by ISBN
- exact ISBN fallback for missing/ambiguous batch results
- edition pagination
- language filtering (`de`, `en`)
- print/e-book/audio classification
- edition ISBN extraction

### `clients/googlebooks.py`

Fallback metadata lookup:

- API-key header authentication
- exact ISBN verification against returned identifiers
- retry/backoff for transient HTTP status codes
- normalized metadata result structures

### `clients/dnb.py`

Deutsche Nationalbibliothek catalog via SRU (MARC21-xml):

- ISBN lookup (`num=`) for title and authors
- title/author search for German print editions, filtering out e-books, audio, other languages and other books of the same series (`subtitle_conflict`); reads all result pages (`search_all()`, up to 300 records), because classics have well over 50 records, newest first, and older print editions are on later pages
- ISBN-10 values are converted to ISBN-13

### `clients/telegram.py`

Sends the daily overview to a Telegram chat:

- HTML-formatted `sendMessage` calls, optionally with inline buttons below the last part (`buttons=`, callback data at most 64 bytes)
- splits long overviews at line breaks to respect Telegram's 4096-character limit
- error messages never include the bot token

## Parser

### `parsers/library.py`

All Bremen-specific HTML parsing lives in one place:

- CSId extraction
- wish-list form/entry parsing
- copy/status parsing
- title parsing
- account/loan parsing
- catalog-hit URL detection (every hit of a list: hits share the search `identifier` and differ by `curPos`)

### `parsers/branch_order.py`

The pages of a free branch order: the state and action link of the "Bestellung (kostenlos)/Vormerkung (1,- Euro)" tab (`parse_availability_action()`; both buttons are labelled "auswählen", only `doBestellung` vs. `doVormerkung` tells them apart), and the answer after opening the order link (`parse_order_result()`: success only when the OPAC says so). Opening `doBestellung` in a logged-in session already places the order (the page after it only has an "OK" button), so there is no form to check or submit.

Parsing functions are deterministic and do not issue network requests.

## Repositories

### `repositories/availability.py`

- upsert copy metadata
- store availability snapshots
- query complete copy history
- query latest snapshot
- query the last status per copy and day (input for the loan quota)

### `repositories/reado.py`

- persist READO books
- maintain independent active memberships for wishlist, second wishlist, TBR, reading, completed and abandoned
- return newly discovered books and removed memberships
- `last_reado_read()`: when a wishlist was last read successfully (for the bot-check warning)
- `get_reado_block()`, `record_reado_block()`, `clear_reado_block()`, `reado_attempt_due()`, `next_reado_attempt()`: the pause after a bot check (1, 2, 4, then every 7 days)

### `repositories/metadata.py`

- query unresolved ISBNs of active wishlist books (other lists need no metadata)
- persist Open Library work resolutions
- select Google Books fallbacks
- persist Google Books metadata
- select unsynced wishlist works
- persist Open Library editions and sync markers

### `repositories/matching.py`

Builds the prioritized ISBN list for one active READO wishlist book:

1. original READO ISBN
2. German `confirmed` print ISBN-13 (Open Library)
3. German print ISBN-13 (DNB)
4. German `unknown`-format ISBN-13 (Open Library)
5. English ISBN-13 (Open Library)

Duplicates are removed. Books on either wishlist count as active.

### `repositories/status.py`

- `reado_blocks`: one row while READO shows its Cloudflare bot check (start of the block, blocked attempts in a row, last attempt)
- `sync_runs`: start, end and warnings of every `sync` run (written by the CLI; no end means the run did not finish)
- `get_database_status()`: counts for the `status` command (books per READO list, catalog matches and editions, searched and never-searched ISBNs, last run, last Merkliste read and Telegram message)

### `repositories/library_matches.py`

Stores the incremental catalog state:

- `catalog_searches`: every ISBN searched in the Bremen catalog, with hit URL and time
- `library_matches`: the first catalog hit per READO wishlist book and its Merkliste status (`added`, `already_listed`, `failed` (retried with growing pauses; `catalog_editions.memorize_failures` counts failures in a row, only the first one is a warning), `needs_review`, `ebook`: only e-books of the online branch, never added; such Merkliste entries are removed; `other_title`: another book of the same series found by a title search, or an alternative edition that is a graphic novel/comic/manga or shorter than 80 pages, never added)
- `catalog_editions`: every catalog edition found per wishlist book, with catalog title, copy numbers (identify the catalog record on the Merkliste), Merkliste status and failed attempts in a row (`memorize_failures`)
- `get_active_wishlist_lists()` and `get_edition_statuses()`: current wishlists and Merkliste status of every found edition per book, for `missing-books`
- `get_book_titles()`, `get_edition_sources()`, `get_titled_editions()`: known titles of each book (Open Library, Google Books, DNB, READO URL slug without the author) and where each edition came from, for the series check (`is_other_book`)
- `get_wishlist_owners()`: which wishlists (own, second) are behind each catalog title, for the owner labels in Telegram; current wishlists count, for books on none any more the ones they were on

### `repositories/merkliste_removals.py`

State of the Merkliste cleanup per READO book (`removed`, `not_on_merkliste`, `not_in_catalog`, `failed`):

- books on a finished READO list that are not on a wishlist and still need a check
- title keys and copy numbers of wishlist books, so their entries are never removed
- forgets removals of books that came back to a wishlist, so they are added again

### `repositories/telegram_overviews.py`

Fingerprint (hash) of the last Telegram overview per chat, so `sync --telegram` only sends when the overview changed. The date line does not count; the loan reminder counts down daily, so the overview is sent every day while a loan is due soon. It also stores the books of the last sent overview (`books`, one `overview_book_key` per line), so the next overview marks books that are new in a section with 🆕. The fingerprint is taken from the message without the 🆕 and ⭐ markers and without the ⭐ legend, so a marker alone never causes a resend.

### `repositories/weekly_reports.py`

Queries for the weekly summary (titles added to or removed from the Merkliste, new wishlist books and runs since a date) and the last weekly report per chat (`weekly_reports`: ISO week and local send time), so the report goes out once per report day.

## Services

### `services/library_scrape.py`

Orchestrates the legacy library-wishlist workflow:

1. log in
2. read all library wish-list pages
3. load and parse availability
4. persist all scraped copies/snapshots
5. sort visible items (fully loaned titles are hidden, not removed)
6. load current loans

### `services/reado_lists.py`

`plan_reado_lists()` decides which READO lists a run reads and from which URL. With `READO_PROFILE` the URLs come from the public profile, so a list whose ID changed is found again and a list the profile no longer shows is skipped (log note, no warning, memberships unchanged). `READO_SECOND_PROFILE` provides the second wishlist. The `READO_*_URL` variables are the fallback without a profile or when the profile cannot be read (then with a warning). A missing wishlist is a warning, but only when some READO variable is set: without any (`reado_configured()`), READO is not read at all and the wishlists come from the bot. A Cloudflare bot check on a profile sets `plan.blocked` instead of a warning; the second profile is then not tried. The finished lists (TBR, reading, completed, abandoned) are only planned with `READO_FINISHED_LISTS` (`config.finished_lists_enabled()`); otherwise their profile sections are skipped and set `READO_*_URL` variables are ignored with a log note.

### `services/wishlist_import.py`

Wishlists sent to the Telegram bot (READO does not allow automated access since December 2026). `parse_isbns()` takes the valid ISBN-13s of a bot message; `preview_import()` compares a list with the stored one (new, no longer on it, still on the other wishlist) and `format_import_reply()` writes the answer, with the state of the other wishlist and the rule that only books on neither list leave the Merkliste. `write_list_file()`/`read_list_file()` keep the list as a small file (send time + ISBNs; the command workflow keeps it as an artifact per wishlist), `configured_list_files()` reads `WISHLIST_FILE`/`SECOND_WISHLIST_FILE`, and `apply_import()` saves one wishlist's memberships without touching the other (an empty READO link keeps a stored one).

### `bookmarklet.py`

The two bookmarklets (`bookmarklet_url()`, `bookmarklet_source()`): run on a READO list the user opened, they scroll to the end, collect the ISBNs of the book links and show `/wunschliste …` or `/wunschliste2 …` with a copy button. Which list a message is for is fixed by the bookmarklet.

### `services/reado_sync.py`

Reads all requested READO lists **before** modifying SQLite, preventing a transient list-loading failure from being mistaken for an empty list. Then it synchronizes memberships in one local database session.

### `services/metadata.py`

Orchestrates cached external metadata work:

- Open Library resolution for unresolved wishlist ISBNs only
- Google Books fallback for Open Library `not_found` results only
- Open Library edition sync for active wishlist works only

### `services/library_matching.py`

- direct catalog search for one ISBN
- prioritized matching for one active READO wishlist book
- `match_wishlist_books`: incremental search for all editions of all wishlist books (15 new ISBNs per book and run, books without a hit first, at most 150 ISBNs per run for further editions, recheck misses after 30 days)
- `add_matches_to_merkliste`: open each found edition's catalog hit and follow only its "in die Merkliste" link; skips catalog records already on the Merkliste (copy numbers, title as fallback) and e-book-only records (status `ebook`); of several hits for one ISBN the first that is not e-book only is used (`_printed_hit`). An alternative edition from a title search that is another book of the same series is not added (status `other_title`, `is_other_book`); neither is an alternative edition that is a graphic novel, comic or manga or has fewer than `MIN_EDITION_PAGES` (80) pages (`is_adaptation`, page count from the hit page). English editions are only added when the catalog has no other edition that is not e-book only; once an edition turns out to be e-book only, the English editions of that book are tried in the same run. Before adding, editions marked `added`/`already_listed` whose copy numbers are no longer on the Merkliste are reset, so they are added again. A failed edition is retried after `retry_delay()` (1, 2, 4, 8, 16, then 30 days, with 3 hours of slack for later run starts); only its first failure returns `failed` (a warning in `sync`), later ones return `failed_again` and are only logged
- `build_match_report`: diagnostic report from stored state
- `build_missing_report`: active wishlist books (both wishlists) that are not on the Merkliste, with reason (`not_found`, `searching`, `ebook_only`, `needs_review`, `pending`), author and owner, for `missing-books` and `/fehlend`

### `services/merkliste_cleanup.py`

Removes e-book-only entries (online branch) from the Merkliste, entries library-tracker added for another book of a series or as a graphic novel or very short alternative edition (`remove_other_books_from_merkliste`: stored editions that fail the series check, and alternative editions whose Merkliste entry is a graphic novel/comic/manga or has fewer than 80 pages (`find_adaptations`, page count from the Merkliste read; the exact READO ISBN and entries that are also the READO edition stay), get the status `other_title`; their entries are removed when the edition was `added`, kept when it was already on the Merkliste, and retried when the delete fails), and books that are on a finished READO list (TBR, reading, completed, abandoned) or were deleted from either wishlist, and are not on a wishlist now, from the Merkliste (a wishlist without any active book removes nothing: that rather means a failed load). It removes every edition: Merkliste entries matching a stored catalog title or copy number of any found edition, otherwise it uses one catalog search per book (30 per run). Each book is checked once (`merkliste_removals`); failed removals are retried, and a book that returns to a wishlist is put on the Merkliste again and can be removed again later. Entries that belong to a book still on a wishlist are never removed. `LibraryClient.remove_entries()` deletes each entry in the OPAC session that read the Merkliste, because the checkbox values change with every login (a new session found none of them, so nothing was deleted and all other entries counted as gone). It opens the entry's page right before the delete (the OPAC only deletes from the page shown last), names the entry by its own checkbox field on that page, requires the OPAC's answer "Einträge wurden gelöscht" and then reads the Merkliste again; an entry the session does not show counts as not removed and is retried; Merkliste pages are always requested by explicit position (`methodToCall=pos&curPos=N`), because `methodToCall=show` returns the page viewed last, not the first one; it returns True only when the entries are gone, because the OPAC also answers ignored deletes with HTTP 200. If other entries disappeared as well, it raises an error, so the run reports a failed removal.

### `services/loan_statistics.py`

Computes the loan quota per Merkliste title from the daily copy statuses (`loan-stats`): share of copy-days loaned or ordered, share of days without any free copy, observed days/copies and whether a copy was free on the last observed day. Only lendable copies with a known status count (same location rules as "bestellbar"). Sorted highest quota first; used by `/top N`. `rows_per_book()` counts all editions of a book together (used by `rare_chance_books()` and the weekly "most loaned" list). `rare_chance_books()` picks the books for the ⭐ "seltene Chance" marker: all editions of a book counted together, only days before today, first observed day at least `RARE_CHANCE_MIN_DAYS` ago and no free copy on at least `RARE_CHANCE_MIN_QUOTA` of the days. `sync --telegram` calls it through `get_rare_chance_books()`; if it fails, the overview is sent without stars.

### `services/weekly_report.py`

Builds the weekly summary (`WeeklyReport`) of the 7 days ending today from the database only: Merkliste changes, books that became free or loaned (state today compared with the last day before the week; books new this week or no longer on the Merkliste are left out), ⭐ chances that were free on a day of the week (books free only outside the Zentralbibliothek listed in `orderable_only`, shown as "(bestellbar)"), the three most loaned books (`most_loaned_books`: all editions together, quota over all observed days), current loans (when the daily run passes them) and status counts. `weekly_report_due()` decides whether the daily run sends it: on the report weekday (`WEEKLY_REPORT_WEEKDAY`, default Sunday), the first one on the next run, a missed one on the next run, at most one a day. `telegram_messages.format_weekly_report()` turns it into the Telegram message; `sync --telegram` sends it after the overview and only logs a failure.

### `services/branch_orders.py`

Free branch orders from Telegram in three steps: `get_orderable_books()` (books that were Bestellbar in the last daily run, from the database), `prepare_order()` (log in with the pickup library, find the Merkliste entry by copy number, require `bestellbar` and a `doBestellung` link, but do not open it) and `place_order()` (the same checks again, then `place_free_order()`, which orders). Every refusal is an `OrderRefused` with a German reason for Telegram; a loaned book is refused because only a paid reservation would be possible.

### `services/unlisted_entries.py`

Merkliste entries that belong to no book on either wishlist (compared with the stored catalog titles and copy numbers of every edition, like the cleanup's keep rule), for `/alt`: `find_unlisted_in_database()` (from the copies of the last daily run, one per title, no e-books), `fingerprint()` (10 digits from the sorted title keys) and `remove_unlisted()` (live Merkliste read in the same session; removes only when the fingerprint still matches, otherwise returns the current list in `changed`). Both refuse (`UnlistedRefused`) while no wishlist has a book.

### `services/sync.py`

Runs the full pipeline step by step (wishlists sent to the bot, each on its own and only if its list file exists, READO lists one by one, metadata, catalog search, Merkliste read/clean up/add, re-read in a fresh library session after changes, assignment of titles to the second wishlist). A failing step is recorded as a warning and the remaining steps still run. A READO list that is now empty but had books before adds one warning. A READO bot check stops the remaining READO lists, adds one warning and pauses READO: it is asked again after 1, 2, 4 and then every 7 days (paused days are only logged, the stored lists are used); the first attempt that gets through ends the pause. `run_library_steps()` holds the steps that need a logged-in library (catalog search to Merkliste re-read), so the demo mode can run them against its offline catalog. The CLI then formats the Telegram overview and sends it if it changed (or if there are warnings), and logs the run in `sync_runs`.

## Demo mode

### `demo/`

`library-tracker demo` tries the pipeline without accounts or network:

- `sample_data.py`: fictional READO books, catalog records and one loan; each book shows one rule (two editions shown once, free branch copy, reference-only copy, DNB edition, single volume for review, e-book, finished book, not in the catalog)
- `opac.py`: `DemoLibraryClient`, a `LibraryClient` subclass that renders small OPAC-like HTML pages, so the real parsers and services run unchanged (same guard against non-Merkliste catalog actions)
- `runner.py`: seeds the READO and metadata tables in a temporary database (`use_database()`), runs `run_library_steps()` and returns the report and the Telegram message

## SQLite data model

Important tables:

- `copies`
- `availability_snapshots`
- `reado_books`
- `reado_list_memberships`
- `openlibrary_works`
- `bibliographic_resolutions`
- `openlibrary_editions`
- `openlibrary_edition_languages`
- `openlibrary_edition_isbns`
- `openlibrary_edition_syncs`
- `openlibrary_title_links`
- `google_books_volumes`
- `google_books_identifiers`
- `google_books_resolutions`
- `dnb_lookups` (`search_version`: books without a catalog hit that were looked up with an older edition search are looked up again once)
- `dnb_editions`
- `catalog_searches`
- `library_matches`
- `catalog_editions`
- `merkliste_removals`
- `telegram_overviews`
- `sync_runs`

Bibliographic cache and READO list membership are deliberately separate. A book may leave one READO list or move to another without losing resolved work/edition metadata.

## Tests

The refactored suite is smaller and more focused. It covers:

- ISBN normalization
- library parsers
- authenticated library client behavior
- READO link/list logic
- Open Library resolution and editions
- Google Books resolution
- DNB lookups
- Merkliste add (all editions, e-books, duplicates, other books of a series) and cleanup (finished books, wishlist books kept, wrongly added series books removed)
- Telegram client and "send only on change"
- free branch orders (order vs. reservation links, the check never opens the order link, refusals, nothing ordered without a free order, buttons)
- schema creation, versioned migrations (backup, rollback of a failing migration, newer database refused)
- structured logging (run id, step, JSON and text format, log file)
- all repository areas
- service orchestration
- CLI routing and entry point
- console/Markdown output
- demo mode (offline end-to-end run of the library steps)

SQLite tests use temporary databases. External requests are mocked; pytest does not make live API/catalog calls.

## Automation

`ci.yml` runs `ruff check`, `ruff format --check`, type checking and tests on pushes/PRs to `master`. `.git-blame-ignore-revs` lists commits that only reformat code.

Scheduled, authenticated runs live in a separate private repository. `docs/private-runner/daily.yml` is the workflow template: it installs the package from this repository, restores and uploads the SQLite artifact privately and keeps `results.md` out of Git.

The daily pipeline is described in `README.md`; planned features are in `ROADMAP.md`.
