# Private runner

The public repository contains only code, tests and CI. Scheduled runs that
log in to the library, read personal lists or store personal data run in a
separate **private** repository, so logs, artifacts and results are never
public.

## Setup

1. Create a new private GitHub repository, for example `library-tracker-runner`.
2. Copy [`daily.yml`](daily.yml) to `.github/workflows/daily.yml` in that repository.
3. In the private repository, add these secrets under
   *Settings → Secrets and variables → Actions*:
   - `LIBRARY_USERNAME`
   - `LIBRARY_PASSWORD`
   - READO no longer allows automated access, so leave the READO secrets below unset: the wishlists are sent to the bot with two bookmarklets (`/wunschliste`, `/wunschliste2`, see "Bot commands"); `daily.yml` restores them as `WISHLIST_FILE`/`SECOND_WISHLIST_FILE`. Only for a READO account that allows it:
   - `READO_PROFILE` ( your READO user name, the last part of `https://reado.app/de/profile/<name>`. Every run reads the current list links from that public profile, so READO changing a list ID or deleting a list does not break the run.)
   - `READO_SECOND_PROFILE` (optional; user name of a second READO account, for example a partner's. Its wishlist is searched and put on the same Merkliste and gets its own Telegram section. The owner's name for the heading goes into `READO_SECOND_WISHLIST_NAME`, set directly in `daily.yml`.)
   - Fallback without a profile: `READO_WISHLIST_URL` (then required), `READO_SECOND_WISHLIST_URL`, `READO_TBR_URL`, `READO_READING_URL`, `READO_COMPLETED_URL`, `READO_ABANDONED_URL` (full public list URLs including `?source=profile&userId=...`). They are also used when the profile cannot be read. The finished lists (TBR/reading/completed/abandoned) are only read when `READO_FINISHED_LISTS: "1"` is set in `daily.yml`; by default only the wishlists are read, because a book that leaves a wishlist leaves the Merkliste anyway.
   - `OPENLIBRARY_CONTACT_EMAIL`
   - `GOOGLE_BOOKS_API_KEY` (optional)
   - `TELEGRAM_BOT_TOKEN` (from @BotFather)
   - `TELEGRAM_CHAT_ID` (your chat ID, see below)
4. Optionally move the existing database: download the latest
   `library-tracker-db` artifact from the public repository's last
   scheduled run and upload it once via a manual run, or simply let the
   first private run start with an empty database.
5. Start the workflow once via *Actions → Daily library run → Run workflow*.
6. For a punctual start and Telegram commands, also copy [`command.yml`](command.yml) to
   `.github/workflows/command.yml` and set up the Cloudflare Worker as described in
   [cloudflare-worker/README.md](../../cloudflare-worker/README.md). `daily.yml` has no
   `schedule:` any more because the Worker starts it; without the Worker, enable the commented
   `schedule:` block again.

The workflow installs `library-tracker` from the public repository's
`master` branch, so merged changes are picked up on the next run.

## What the daily run does

`library-tracker sync --telegram` runs the whole pipeline:

1. apply the wishlists sent to the bot (each on its own; READO itself only with READO secrets)
2. resolve metadata for new books only (Open Library, Google Books, DNB editions)
3. search the Bremen catalog: up to 15 not yet searched ISBNs per wishlist book and run. Every search is stored, so books with many editions are covered over several days. ISBNs without a hit are searched again after 30 days.
4. read the library Merkliste
5. remove books that were deleted from either wishlist or moved to another list (and, with `READO_FINISHED_LISTS`, books on a finished READO list that are not on either wishlist) (unless the other wishlist has them; a wishlist that is suddenly empty removes nothing). Each book is checked once; books without a stored catalog title need one catalog search, at most 30 per run.
6. add wishlist books found in the catalog to the Merkliste (only via the catalog's free "in die Merkliste" link, never a reservation)
7. send the Telegram overview, including added and removed titles. Loans due in the next 3 days (or overdue) are listed first under "Bald zurückgeben"; while one is due, the message is sent every day. Titles on the second wishlist are listed in their own section at the end (books on both wishlists appear in both sections). The overview is only sent if it changed since the last message (the date does not count); a hash of the last message is kept in the database artifact. Runs with warnings always send. Use `sync --telegram --always` to force a message.

Removing runs before adding so the Merkliste page data from step 4 stays valid; the result is the same.

If a step fails, the remaining steps still run and the Telegram message
contains a warning. The job is then marked as failed, but the database is
uploaded anyway, so the catalog search progress is kept.

## Telegram

The daily run sends one message with two sections:

- **Ausleihbar in der Zentralbibliothek**: a copy is available in the central library (title and page count, shortest first)
- **Bestellbar aus anderen Zweigstellen**: no copy is free in the central library, but one is in another branch (the prison library, reference-only copies and e-books do not count)

🆕 marks books that were not in that section of the last message, ⭐ "seltene Chance" marks books that were usually unavailable (no free copy on 75 % of the days, only after 4 weeks of data). To change the thresholds, add `RARE_CHANCE_MIN_DAYS` and `RARE_CHANCE_MIN_QUOTA` to the `env` of the sync step in `daily.yml`; without them the defaults apply.

On Sundays a second message follows, the **Wochenbericht** of the last 7 days (the first one right after the update). `WEEKLY_REPORT_WEEKDAY` in the `env` of the sync step changes the day (1 = Monday … 7 = Sunday, 0 = off).

Each book is listed once, even if several editions are on the Merkliste. If a second READO account is set, the titles of its wishlist follow in their own section, and titles added, removed or to check from it carry the owner's name from `READO_SECOND_WISHLIST_NAME` ("(Name)", or "(du + Name)" when both wishlists have the book).

Titles added to the Merkliste in this run are listed under **Neu auf der Merkliste**, removed ones under **Von der Merkliste entfernt**. Alternative editions that are a single volume of a multi-volume edition are not added; they appear once under **Bitte prüfen**. Alternative editions that are graphic novels, comics, mangas or shorter than 80 pages are not added at all; ones added earlier are removed again. Fully loaned titles stay on the Merkliste and are simply not shown.

Setup:

1. In Telegram, send `/newbot` to @BotFather and follow the prompts. Store the token as `TELEGRAM_BOT_TOKEN`.
2. Open the new bot and press **Start**, otherwise it cannot message you.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser. The number in `"chat":{"id":...}` is your `TELEGRAM_CHAT_ID`. If the result is empty, send the bot any message and reload.
4. Locally, `library-tracker telegram-test` sends a test message using the same variables from `.env`.

If sending fails or a step reports a warning, the workflow run is marked as failed, so GitHub notifies you by e-mail.

### Bot commands

With the Cloudflare Worker, the bot answers `/status`, `/top N`, `/fehlend`, `/bestellen`, `/alt`, `/wunschliste`, `/wunschliste2` and `/lauf` (see
[cloudflare-worker/README.md](../../cloudflare-worker/README.md)). The Worker starts
`command.yml`, which installs library-tracker without Chromium, downloads the newest
database artifact (read only, nothing is uploaded) and runs `library-tracker status --telegram`,
`library-tracker loan-stats --telegram --top N`, `library-tracker missing-books --telegram`
or, for `/bestellen` and its buttons, `library-tracker order-list --telegram`,
`library-tracker order-preview <copy number> --telegram` and
`library-tracker order <copy number> --confirm --telegram` (these log in to the library with the
existing `LIBRARY_USERNAME`/`LIBRARY_PASSWORD` secrets; only free branch orders, never a
reservation), and for `/alt` `library-tracker unlisted-entries --telegram` and, after its button,
`library-tracker unlisted-remove <fingerprint> --confirm --telegram` (logs in as well; the job
timeout is 30 minutes because it reads the whole Merkliste). Optional: `LIBRARY_PICKUP_BRANCH` (default `Zentralbibliothek`; also Gröpelingen,
Huchting, Lesum, Osterholz, Vahr, Vegesack).
For `/wunschliste` and `/wunschliste2` (sent with the bookmarklets) it runs
`library-tracker wishlist-import <list> --isbns … --out lists/<list>.txt --telegram` and keeps
the list as an artifact of its own (`wishlist`, `second-wishlist`, 90 days); `daily.yml`
downloads the newest of each and applies it (`WISHLIST_FILE`, `SECOND_WISHLIST_FILE`).
Set `READO_SECOND_WISHLIST_NAME` in `command.yml` to the same first name as in `daily.yml`,
so `/fehlend` names the second wishlist's owner. If the workflow fails, it sends a short
warning to the same chat.

## Rules for the public repository

- No scheduled workflows that use personal credentials.
- No committed scrape output (`results.md` is gitignored).
- No artifacts containing the SQLite database.
