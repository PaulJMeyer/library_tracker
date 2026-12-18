# AI_CONTEXT

## Purpose

`library-tracker` is a private Python integration project connecting READO reading lists with the Stadtbibliothek Bremen catalog.

READO is the source of truth for reading state. The daily `sync` command caches bibliographic metadata, maps wishlist works to German print editions, searches those ISBNs in the Bremen catalog, keeps the library Merkliste in sync and sends a Telegram overview. Personal runs happen in a separate private runner repository; the public repository must never contain personal data.

## Current architecture

- `clients/` — external systems (Bremen library, READO, Open Library, Google Books, DNB, Telegram)
- `parsers/` — deterministic Bremen HTML parsing
- `repositories/` — SQLite reads/writes grouped by responsibility
- `services/` — multi-step workflows
- `cli.py` — command routing and compact output only
- `database.py` — schema and versioned migrations (`PRAGMA user_version`, append-only `MIGRATIONS`: change `SCHEMA_SQL` and append a migration, never edit a released one)
- `models.py` — typed contracts
- `isbn.py` — shared ISBN normalization
- `titles.py` — title helpers (`strip_sort_markers`, `normalize_title`, strict `merkliste_title_key`)
- `logging_config.py` — structured logging (text or JSON lines with run id and pipeline step; `LOG_LEVEL`, `LOG_FORMAT`, `LOG_FILE`)
- `progress.py` — progress messages via the package logger (stderr)
- `output.py` — console and Markdown output, `merge_duplicate_items`
- `telegram_messages.py` — Telegram overview and weekly summary (formatting only)
- `bot_replies.py` — Telegram answers to bot commands (`status --telegram`, `loan-stats --telegram`)
- `order_messages.py` + `services/branch_orders.py` + `parsers/branch_order.py` — free branch orders from Telegram (`/bestellen` → button → check → confirm within 30 min); only `doBestellung`, never `doVormerkung` (paid reservation); opening `doBestellung` already places the order, so only the confirm step may open it
- `unlisted_messages.py` + `services/unlisted_entries.py` — `/alt`: Merkliste entries that belong to no wishlist book, removed only via the button (`ar:<fingerprint>:<minute>`, 30 min) after a fresh Merkliste read with the same fingerprint
- `cloudflare-worker/` — JavaScript Worker: punctual daily start via `workflow_dispatch` and Telegram webhook for commands; forwards only command names, never personal data
- `demo/` — offline demo (`library-tracker demo`): fictional sample data, `DemoLibraryClient` renders OPAC-like HTML; keep `demo/sample_data.py` free of real personal data
- code style: `ruff check` and `ruff format` (line length 100) run in CI
- database access in services: `with open_database() as connection:`

## Current READO workflow

Since December 2026 READO is not read by the tracker (READO declined automated access, no export). The user sends each wishlist to the bot with a bookmarklet (`bookmarklet.py`; `/wunschliste`, `/wunschliste2`); `services/wishlist_import.py` compares it with the database, answers, and writes a list file kept as an artifact per wishlist; the daily run applies the newest one (`WISHLIST_FILE`, `SECOND_WISHLIST_FILE`). The two wishlists are independent: a book leaves the Merkliste only when it is on neither. The direct READO reading below only runs when a `READO_*` variable is set.

Configured list types:

- wishlist
- second_wishlist (optional, another READO account)
- tbr
- reading
- completed
- abandoned

The wishlists decide what is on the Merkliste. The daily run reads only the wishlists; tbr/reading/completed/abandoned only with `READO_FINISHED_LISTS=1`. Books that leave a wishlist (and, when read, books on tbr/reading/completed/abandoned that are not on a wishlist) are removed from the library Merkliste with all their editions; entries that never came from a wishlist are only removed via `/alt` with a confirmed button; entries of books still on a wishlist are kept. E-books (Online-Zweigstelle) are never shown or added. List membership is stored separately from bibliographic cache data. Moving a book between lists must not delete resolved work/edition metadata.

## Current metadata workflow

Only active wishlist books get metadata.

1. unresolved wishlist ISBNs → Open Library
2. Open Library `not_found` → Google Books fallback
3. active wishlist works → Open Library editions
4. store German and English editions
5. exclude explicit ebook/audio formats
6. Deutsche Nationalbibliothek for German editions and translations
7. Bremen matching priority:
   - original READO ISBN
   - German confirmed print ISBN-13 (Open Library)
   - German print ISBN-13 (DNB)
   - German unknown-format ISBN-13
   - English edition
8. catalog search is incremental (`catalog_searches`), hits are stored in `library_matches`

## Daily pipeline (`services/sync.py`)

```text
wishlists sent to the bot (list files), then READO wishlists from the public profiles (READO_PROFILE; fixed READO_*_URL links as fallback; finished lists only with READO_FINISHED_LISTS), one step per list
→ metadata for new wishlist books
→ incremental catalog search
→ read Merkliste
→ remove e-book entries, entries added for another book of the same series (status `other_title`) and books that left a wishlist (or are on a finished list), in the same OPAC session as the read (checkbox values change with every login)
→ add every found edition of a wishlist book (only "in die Merkliste"; same catalog record by copy number only once; editions from a title search that are another book of the series, e.g. "Westwell - hot & cold" for "Westwell - Adam & Valerie", are skipped)
→ fresh-session re-read (only after changes)
→ assign titles to the second wishlist (if configured)
→ Telegram overview (only if changed or with warnings; each book once, page counts)
```

Failing steps become warnings; the remaining steps still run. A READO list is only treated as empty when READO says so on a normally loaded page; a list that failed to load stays unchanged (an empty list ends all its memberships, which would otherwise trigger Merkliste changes). When READO answers with its Cloudflare bot check (since December 2026), `ReadoBlockedError` stops the remaining READO lists and the run sends one warning with the date of the stored lists; READO is then paused (retries after 1, 2, 4, then every 7 days, state in `reado_blocks`). The bot check is never bypassed. The CLI logs every `sync` run in `sync_runs`; `status` prints counts from the database. See `ROADMAP.md` for planned features.

## Hard safety constraint

Never automatically create a paid reservation (`Vormerkung`). Paid reservations cost money.

If the interface contains terms such as `Vormerkung`, `Gebühren`, or `1,- Euro`, no automated paid action may be triggered.

Free branch orders may be implemented only in a later phase and only behind explicit user confirmation.

## Coding principles

- simple readable functions
- no unnecessary class hierarchy
- one client class per stateful external session is acceptable
- keep HTTP, parsing, persistence and orchestration separated
- cache external metadata; do not repeatedly bulk-query resolved data
- low request volume and deliberate delays
- full type hints and `mypy`
- behavioral `pytest` tests with mocked external requests
- temporary SQLite databases in tests
- never commit credentials, API keys or the local database
- every change updates README.md and ROADMAP.md (and PROJECT_STRUCTURE.md / this file when the structure changes)
