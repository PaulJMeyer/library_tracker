# Library Tracker Roadmap

**Status (December 2026):** the base version (November 2026) and **all P1 goals are complete**: on-time start and Telegram commands via a Cloudflare Worker, more useful Telegram messages (🆕, ⭐ "seltene Chance", loan reminders, weekly summary), loan statistics with `/top N` and a second READO wishlist. Since December 2026, Bestellbar books can be ordered for free from Telegram (`/bestellen`, with a confirmation step). The fine-tuning up to 7 December 2026 made the Merkliste sync reliable (removals really happen, other books of a series, graphic novels and short editions stay off, failed additions warn only once) and added structured logging and versioned database migrations.
The daily run in the private runner reads READO, matches wishlist books against the Bremen catalog, keeps the library Merkliste in sync and sends a Telegram overview.

## Next up

1. **Renew loans from Telegram** (P2): a button under "Bald zurückgeben" with a confirmation step.
2. **Return forecast** (P3): "vermutlich ab 3.12. wieder da" for loaned wishlist books, from due dates and past loan durations.
3. **Own server** (long-term): choose the device (Steam Deck, free online server or Raspberry Pi); logging and schema migrations are already prepared for it.

Features that change the Telegram message are done one after another, not in parallel.

## Open

### P1 — READO access

- [x] READO asked (December 2026): no export, no API, automated access not allowed. The READO secrets are deleted; the tracker no longer reads READO.
- [x] wishlists sent to the bot instead: two bookmarklets (own and second wishlist) turn the READO list open in the user's browser into `/wunschliste …` / `/wunschliste2 …`; each list is kept on its own, a book leaves the Merkliste only when it is on neither (December 2026)
- [ ] if useful: share single READO books to the bot (the ISBN is in the shared link) to add them without the full list

### P2 — Loans and orders from Telegram (only with explicit confirmation)

- [ ] renew loans with a button and a confirmation step (can reuse the button pattern of `/bestellen`: `CALLBACK_ACTIONS` in the Worker)

### P2 — Books without an ISBN match

- [ ] if further misses show up: careful title/author search in the catalog itself with "Bitte prüfen"

### P3 — Statistics and visuals

- [ ] return forecast ("vermutlich ab 3.12. wieder da") from due dates and past loan durations
- [ ] weekly chart in Telegram (most loaned titles, longest on the wishlist, availability heatmap, branches)
- [ ] static HTML dashboard: built with personal data in the private runner, with sample data as a public demo

## Long-term goal

### Own server

The Cloudflare Worker is in place. Later the tracker should run on its own server.
Which one is still open: Steam Deck, a free online server or a Raspberry Pi.

- [ ] daily run as a timer on the server (replaces GitHub Actions and the Worker start)
- [ ] Telegram bot via long polling: commands answered in seconds, no public address needed

### Own app

- [ ] once everything works: present the tracker as its own app, e.g. a web app (PWA) on the
  phone home screen with the overview, statistics and buttons for renewals

## Done

### P1 — Reliable start and interactive Telegram (complete)

GitHub starts scheduled runs late or not at all on free accounts, and the bot
could only send messages. A small Cloudflare Worker (free tier)

- [x] starts the daily workflow on time via `workflow_dispatch` (replaces the GitHub `schedule`; 03:17 Berlin in summer and winter)
- [x] receives Telegram messages through a webhook (only from the configured chat ID, with a secret token)
- [x] starts a GitHub workflow for each command, which answers in Telegram (about 1–2 minutes): `/status`, `/top N`, `/fehlend` (wishlist books not on the Merkliste), `/bestellen` (free branch orders with buttons), `/alt` (Merkliste entries without a wishlist book, remove button), `/lauf` (daily run now), `/hilfe`

Code in [`cloudflare-worker/`](cloudflare-worker/README.md), answers via `command.yml` in the private runner.

### P1 — More useful Telegram messages (complete)

- [x] send only when something changed (`--always` to force)
- [x] short weekly summary (`weekly-report`; sent by the daily run on Sundays, the first one on the next run; `WEEKLY_REPORT_WEEKDAY` changes the day, `0` turns it off): Merkliste changes, books that became available or loaned, ⭐ chances of the week, most loaned titles, current loans, wishlist and run status
- [x] weekly summary fine-tuning: most loaned titles counted per book (all editions together, over all observed days), "(bestellbar)" behind books free only outside the Zentralbibliothek, due dates as "08.12.", singular/plural for new books and open ISBNs, "Noch … ISBNs zu suchen" left out when nothing is open
- [x] mark titles that are new in the overview since the last sent message (🆕; also when a book moves from Bestellbar to Ausleihbar; the marker alone does not trigger a resend)
- [x] easier to read: one short line per book (no shelf or branch, subtitle dropped), sorted by page count, shortest first
- [x] "seltene Chance" ⭐: mark titles that are usually unavailable but available today (no free copy on at least 75 % of the observed days, all editions counted together); only for books with at least 4 weeks of data (`RARE_CHANCE_MIN_DAYS`, `RARE_CHANCE_MIN_QUOTA`); the marker alone does not trigger a resend
- [x] show the same work only once in the Telegram message when several editions are on the Merkliste (also in "Neu auf der Merkliste")
- [x] loan reminders: loans due in the next 3 days (and overdue ones) at the top of the Telegram message ("Bald zurückgeben"); while something is due the message is sent every day

### P1 — Availability statistics (complete)

- [x] loan quota per title from the daily availability snapshots (`loan-stats`; also the basis for "seltene Chance" ⭐)
- [x] Telegram command for the X most loaned books (e.g. `/top 10`), sorted by loan quota, highest first

### P1 — Second READO account (complete)

- [x] monitor the wishlist of another READO account with the same rules (`READO_SECOND_WISHLIST_URL`, books go on the same library Merkliste)
- [x] separate state per account: list membership is stored per READO list (`wishlist`, `second_wishlist`, finished lists), so it is known which account wants a book; matches and Merkliste entries are shared per book, a book leaves the Merkliste only when no wishlist has it any more (when it leaves either wishlist or moves to a finished list)
- [x] show whose wishlist a book comes from under "Neu auf der Merkliste", "Von der Merkliste entfernt", "Bitte prüfen" and in the weekly summary ("(Name)" or "(du + Name)"; own books unmarked)
- [x] separate section at the end of the Telegram message ("Von X's Wunschliste:" with available and orderable titles, name from `READO_SECOND_WISHLIST_NAME`)

### Free branch orders from Telegram

- [x] free branch orders ("Bestellung") with a button and a confirmation step, clearly separated from paid reservations: `/bestellen` lists the Bestellbar books with one button each; a tap checks at the library that the free order is offered, without opening it (pickup library `LIBRARY_PICKUP_BRANCH`, default Zentralbibliothek) and asks "✅ Ja, kostenlos bestellen" (valid 30 minutes, removed after the tap); only the free `doBestellung` is ever followed, never the paid `doVormerkung` (December 2026)
- [x] the check no longer orders: opening the `doBestellung` link already places the order (the library then only shows "OK"), and the first version opened it during the check, so "Unsichtbare Frauen" was ordered before the confirmation; now only "✅ Ja, kostenlos bestellen" opens it, and nothing on the page after it is submitted (13 December 2026)
- [x] copy status shown as a link is read correctly: in the order session (started with the pickup library) the OPAC shows "bestellbar" and "entliehen bis …" as links with a hidden tooltip, the parser dropped them and took every copy for loaned, so "Unsichtbare Frauen" was refused although two branch copies could be ordered (13 December 2026)

### Books without an ISBN match

About 20 wishlist books have no catalog hit for any known ISBN. First check by hand
which of them the library actually has; only then decide how to find them
automatically (e.g. a careful title/author search with "Bitte prüfen").

- [x] list of all wishlist books (both wishlists, with owner) that are not on the Merkliste, grouped by reason (`missing-books`, Telegram `/fehlend`)
- [x] check the "not found" books by hand in the catalog (December 2026: only "Die Zeitmaschine" was there; others only as film, audio, e-book, other language or by another author)
- [x] DNB title/author search reads all result pages, not only the first 50 records (the library's edition of "Die Zeitmaschine" was on a later page); books without a hit are looked up again once
- [x] `missing-books` shows the German DNB title instead of the original title from Open Library, with composed accents

### Library foundation

- [x] authenticated Stadtbibliothek Bremen session + CSId
- [x] multi-page Merkliste scraping (robust against the OPAC repeating the last page)
- [x] copy-level availability, due dates, central library vs. branches
- [x] "bestellbar" excludes the prison library, reference-only copies and e-books (Online-Zweigstelle)
- [x] SQLite copy and availability history
- [x] catalog search by ISBN with retries and re-login

### READO and metadata

- [x] public READO lists: wishlist, TBR, reading, completed, abandoned
- [x] list links read from the public READO profile on every run (`READO_PROFILE`, `READO_SECOND_PROFILE`): changed list IDs are found again, deleted lists are skipped instead of failing the run (December 2026, after the "Abgebrochen" list disappeared)
- [x] READO's Cloudflare bot check is recognized: the remaining READO lists are skipped and the Telegram message has one clear warning with the date of the stored lists instead of seven "fehlgeschlagen" lines; the rest of the run uses the stored lists; READO is then paused and asked again after 1, 2, 4 and then every 7 days (December 2026)
- [x] list membership stored separately from cached book metadata
- [x] Open Library works and editions, Google Books fallback, title/author linking
- [x] Deutsche Nationalbibliothek (SRU) for German editions and translations
- [x] prioritized ISBN candidates (READO → German print → DNB → unknown format → English)
- [x] metadata only for wishlist books

### Daily pipeline (`sync --telegram`)

- [x] incremental catalog search: every searched ISBN is stored, 15 new ISBNs per book and run, misses rechecked after 30 days
- [x] add found wishlist books to the Merkliste (only the free "in die Merkliste" link)
- [x] all editions of a wishlist book that the catalog has go on the Merkliste (duplicates detected by copy number, all editions removed once the book is finished)
- [x] single volumes of multi-volume alternative editions go to "Bitte prüfen" instead
- [x] other books of the same series are no longer taken for the wishlist book: a DNB or Open Library title search for "Westwell - Adam & Valerie" also found "Westwell - hot & cold", "heavy & light" and "bright & dark" (same main title and author), which landed on the Merkliste; such editions get the status `other_title` and are not added, and entries library-tracker added that way are removed again (December 2026)
- [x] remove books from the Merkliste once they are on a finished READO list (books still on a wishlist are kept, books back on a wishlist are added again)
- [x] only the wishlists decide what is on the Merkliste: the daily run reads only the wishlists (the finished lists TBR, reading, completed, abandoned only with `READO_FINISHED_LISTS=1`, since a book that leaves a wishlist leaves the Merkliste anyway; fewer READO requests). Entries from before library-tracker or added by hand are listed with `/alt` and removed with one button after a fresh check of the Merkliste; a book to keep goes on the READO wishlist (December 2026)
- [x] books deleted from the own wishlist in READO (without moving to another list) leave the Merkliste too, with all their editions; until now only books on a finished list or leaving the second wishlist were removed, so a book that had been on the wishlist and on "Gelesen" at the same time stayed after it was deleted from the wishlist. A wishlist that suddenly has no book at all removes nothing (rather a failed load) (December 2026)
- [x] graphic novels, comics, mangas and very short alternative editions (under 80 pages) are not put on the Merkliste (status `other_title`); the exact READO ISBN is always added (December 2026)
- [x] such graphic novels and short alternative editions that were added before are removed from the Merkliste again (e.g. the 47-page graphic novel of "Farm der Tiere"; page count from the Merkliste read; the exact READO ISBN and entries that are also the READO edition stay) (December 2026)
- [x] e-books are neither shown nor put on the Merkliste; e-book entries already there are removed
- [x] Merkliste removals really happen again: the checkbox values of the entries change with every login, so deleting after a new login found none of them, deleted nothing and reported all 78 other entries as gone; each entry is now deleted in the session that read the Merkliste, and the OPAC's answer "Einträge wurden gelöscht" is required (December 2026)
- [x] numbered later parts of a series with their own name are no longer taken for the first book ("Red Rising - Zeitalter des Lichts, 1" and "Das dunkle Zeitalter, Teil 1/2" for "Red Rising"); they get the status `other_title` and are removed again (December 2026)
- [x] Merkliste removals are checked: each entry is deleted from a freshly loaded Merkliste page and only counts as removed when it is really gone (the OPAC answers ignored deletes with HTTP 200, so the same titles showed up as "removed" in every Telegram message); the delete names the entry by its own checkbox on the current page, and a removal that makes other entries vanish is reported
- [x] the warning about failed Merkliste removals names the titles, and the run log says whether the library ignored the delete or other entries vanished
- [x] wishlist editions that disappeared from the Merkliste (deleted by hand or by mistake) are added again on the next run
- [x] an e-book-only edition no longer keeps an English print edition off the Merkliste (English editions are only skipped when another non-e-book edition is in the catalog)
- [x] Merkliste entries on earlier pages are really deleted: the OPAC only deletes from the page the session shows at that moment (after reading all pages that was the last one), so the entry's page is opened again right before its delete (e-books kept failing to be removed)
- [x] every hit of a catalog search is seen, not only the first (all hits of one list share the search identifier); when an ISBN finds a print record and an e-book, the print record goes on the Merkliste
- [x] Telegram overview with available and orderable titles (with page counts), added and removed titles plus warnings
- [x] Merkliste re-read in a fresh library session after adding or removing entries (the old session only returned the first page)
- [x] Merkliste pages are read by explicit position: the OPAC's "show" returns the page viewed last, so after availability pages or a delete the read stopped early (the check after a removal saw 0 of 78 entries and warned although the delete had worked)
- [x] failing steps become warnings, the rest of the run continues
- [x] an edition that cannot be put on the Merkliste warns only once (with its title) and is retried with growing pauses (1, 2, 4, 8, 16, then every 30 days) instead of every day, so a permanent failure no longer sends a Telegram message and fails the run every day (December 2026)
- [x] an empty READO list is accepted, a list that failed to load is a warning and stays unchanged
- [x] private runner repository; the public repository holds no personal data

### Robustness and maintenance

- [x] treat a READO list that is really empty differently from a list that failed to load (one warning when a list suddenly loses all its books)
- [x] `status` command with database statistics (books, matches, open ISBNs, last run; runs are logged in `sync_runs`)
- [x] code cleanup after the November merges: `open_database()`, one progress logger, title helpers in `titles.py`, shared wishlist SQL
- [x] refactor after P1 (no behaviour change): Telegram messages moved from `output.py` to `telegram_messages.py` with one helper per section, shared `parse_german_date()` for due dates, `rows_per_book()` for counting all editions of a book together
- [x] structured logging for the scheduled run: every line with UTC time, level, run id and pipeline step, start/end/duration of each step, warnings and errors as `WARNING`/`ERROR` (with traceback); `LOG_LEVEL`, `LOG_FORMAT=json`, `LOG_FILE` (December 2026, preparation for an own server)
- [x] `ruff` for formatting and linting in CI

### Portfolio polish

- [x] demo mode with sample data, so the pipeline can be tried without accounts (`demo`, offline catalog with fictional books)
- [x] architecture diagram in the README (Mermaid: daily data flow, layers, deployment)
- [x] versioned schema migrations: the schema version is stored in the database (`PRAGMA user_version`), new databases start at the current version, existing ones run only the missing migrations, each in its own transaction, after a backup copy (`<db>.backup-v<N>`); a database from a newer version is refused (December 2026)

## Safety constraint

Paid reservations (`Vormerkung`, currently 1 €) must **never** be triggered automatically.
Renewals and free branch orders may only be triggered with explicit user confirmation, with a clear distinction from paid reservations (branch orders: only the OPAC's `doBestellung`, after the confirm button; `doVormerkung` is refused everywhere).

The project remains a private, low-volume automation tool rather than a public scraping service.
