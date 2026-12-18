# Cloudflare Worker: punctual start and Telegram commands

GitHub starts scheduled workflows late or not at all on free accounts, and a
Telegram bot that only sends cannot be asked anything. This small Worker
(Cloudflare free tier, one file, no dependencies) fixes both:

```text
Cloudflare cron (03:17 Berlin) ──► workflow_dispatch daily.yml ──► sync --telegram
Telegram /status, /top 10 ──► Worker ──► workflow_dispatch command.yml ──► answer in Telegram
Telegram /lauf ──────────────► Worker ──► workflow_dispatch daily.yml
Telegram button (/bestellen, /alt) ─► Worker ──► workflow_dispatch command.yml ──► check / order / remove, answer in Telegram
```

The Worker never sees personal data. It accepts messages only from the configured
chat, checks Telegram's secret token header, and forwards a command name and a
number (a count, a copy number or a list fingerprint) to the **private** runner repository. The workflow there reads the newest
database artifact and answers in Telegram after about 1–2 minutes.

| Command | What happens |
| --- | --- |
| `/status` | `library-tracker status --telegram`: counts per list, matches, open ISBNs, last run |
| `/top [N]` | `library-tracker loan-stats --telegram --top N`: the N most loaned Merkliste titles (default 10, at most 50) |
| `/fehlend` | `library-tracker missing-books --telegram`: wishlist books that are not on the Merkliste, grouped by reason (not found, only e-book, single volume, still searching) |
| `/bestellen` | `library-tracker order-list --telegram`: the Bestellbar books of the last daily run, one button each (see below) |
| `/alt` | `library-tracker unlisted-entries --telegram`: Merkliste entries that belong to no book on a READO wishlist (e.g. from before library-tracker), with a button that removes all of them (see below) |
| `/wunschliste ISBN …` | `library-tracker wishlist-import wishlist --isbns … --out lists/wishlist.txt --telegram`: the own wishlist, as produced by the bookmarklet on the READO list; compared with the database, answered, and kept as artifact `wishlist` for the daily run |
| `/wunschliste2 ISBN …` | the same for the second wishlist (artifact `second-wishlist`); each list stays on its own, a book leaves the Merkliste only when it is on neither |
| `/lauf` | starts the daily run now (waits if one is already running) |
| `/hilfe` | list of commands (also for `/start` and any other text) |

## Free branch orders with buttons (`/bestellen`)

A book that is not free in the Zentralbibliothek but free in another branch can be
ordered there for free. The OPAC shows the free order (`doBestellung`) and the paid
reservation (`doVormerkung`, 1 €) under the same tab and labels both buttons "auswählen";
library-tracker only ever follows `doBestellung` and refuses every link or form that
mentions a reservation or a fee.

1. `/bestellen` → list with one button per Bestellbar book (`ob:<copy number>`).
2. Tap a book → the runner logs in with the pickup library (`LIBRARY_PICKUP_BRANCH`,
   default Zentralbibliothek), checks that the book is Bestellbar right now and that the
   library offers the free order, **without opening the order link** (opening it already
   places the order at the library) and answers
   with "✅ Ja, kostenlos bestellen" (`ok:<copy number>:<minute>`) and "✖️ Abbrechen" (`x`).
3. Tap ✅ → the Worker removes the buttons (no second tap), ignores buttons older than
   30 minutes, and the runner repeats every check before it opens the free order link
   (this places the order) and reports the library's answer. Nothing on the page after it
   is submitted.

If anything looks different from a free order (the book is loaned everywhere, the
library offers only a reservation), nothing is ordered and Telegram says why. The
library's answer to an order goes to the runner's Actions log.
## Removing Merkliste entries without a wishlist book (`/alt`)

`/alt` lists the entries of the last daily run that belong to no wishlist book, with
"🗑 Alle N entfernen" (`ar:<fingerprint>:<minute>`) and "✖️ Abbrechen" (`x`). The Worker
removes the buttons on a tap and ignores buttons older than 30 minutes; the runner reads
the Merkliste again and removes the entries only if they are still exactly the listed
ones (same fingerprint), otherwise it sends the current list with a new button.

`CALLBACK_ACTIONS` in `worker.js` is the place for further buttons (e.g. renewals).

## Setup

Everything can be done in a browser, also on a phone.

### 1. GitHub token for the Worker

GitHub → *Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token*

- Repository access: **Only select repositories** → the private runner repository
- Permissions → Repository permissions → **Actions: Read and write** (nothing else)
- Copy the token (`github_pat_…`). Note the expiry date: when it expires, the Worker reports
  "HTTP 401" in Telegram.

### 2. Private runner repository

- Add [`docs/private-runner/command.yml`](../docs/private-runner/command.yml) as `.github/workflows/command.yml`.
- In `.github/workflows/daily.yml`, remove the `schedule:` block and add the `concurrency:` block from
  [`docs/private-runner/daily.yml`](../docs/private-runner/daily.yml).
  No new secrets: both workflows use the existing `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

### 3. Create the Worker

Cloudflare dashboard (free account) → *Workers & Pages → Create → Worker* ("Hello World"),
name `library-tracker` → *Deploy* → *Edit code* → replace everything with
[`worker.js`](worker.js) → *Deploy*.

### 4. Variables and secrets

Worker → *Settings → Variables and Secrets → Add*:

| Name | Type | Value |
| --- | --- | --- |
| `GITHUB_REPO` | Text | `<owner>/<runner repo>` |
| `GITHUB_BRANCH` | Text | default branch of the runner repo (only if not `main`) |
| `TELEGRAM_CHAT_ID` | Text | same as the runner secret |
| `GITHUB_TOKEN` | Secret | token from step 1 |
| `TELEGRAM_BOT_TOKEN` | Secret | same as the runner secret |
| `TELEGRAM_WEBHOOK_SECRET` | Secret | a new random string, 20–60 characters, only letters and digits |

Optional: `DAILY_HOUR` (default `3`), `DAILY_WORKFLOW` (default `daily.yml`),
`COMMAND_WORKFLOW` (default `command.yml`).

### 5. Cron triggers

Worker → *Settings → Trigger events → Add → Cron triggers*: add **`17 1 * * *`** and **`17 2 * * *`**.
Cloudflare cron runs in UTC; the Worker starts the daily run only in the trigger that is
`DAILY_HOUR`:17 in Berlin, so the start stays at 03:17 in summer and winter.
For another minute, change `17` in both triggers; for another hour, change the hours and `DAILY_HOUR`.

### 6. Connect Telegram

Open `https://<worker>.<account>.workers.dev/setup?secret=<TELEGRAM_WEBHOOK_SECRET>` once.
It registers the webhook (with the secret token, for messages and button taps) and the
command menu, and should answer "✅ Webhook und Befehlsmenü eingerichtet". Then send
`/status` to the bot. Open it again after a Worker update that adds commands or buttons
(e.g. `/bestellen`, `/alt`, `/wunschliste`), so Telegram also delivers button taps and shows the new menu.

## Development

```bash
cd cloudflare-worker
npm test                 # node --test, no dependencies
npx wrangler deploy      # optional deploy from a computer, uses wrangler.toml
```

Errors are reported in Telegram: a failed dispatch (expired token, wrong repository) by the
Worker, a failed command by the `command.yml` workflow.
