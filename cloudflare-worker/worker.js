/**
 * library-tracker Cloudflare Worker (free tier, no dependencies, no build step).
 *
 * 1. Cron: starts the daily workflow of the private runner repository on time
 *    via `workflow_dispatch` (GitHub's own `schedule` starts late or not at all).
 * 2. Telegram webhook: accepts bot commands from the configured chat only and
 *    starts a workflow in the private runner that answers in Telegram.
 *
 * 3. Telegram buttons (callback queries): free branch orders with a confirmation
 *    step and removing Merkliste entries without a wishlist book (see
 *    CALLBACK_ACTIONS); the same pattern is meant for renewals later.
 *
 * The Worker stores nothing: it forwards a command name and a number (a count,
 * a copy number or a list fingerprint) to GitHub, and for /wunschliste and
 * /wunschliste2 the ISBNs of a wishlist the user sent with a bookmarklet
 * (READO does not allow automated access, so the lists come from the user). Configuration (see README.md):
 *   secrets: GITHUB_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET
 *   variables: GITHUB_REPO, TELEGRAM_CHAT_ID
 *   optional: GITHUB_BRANCH (main), DAILY_WORKFLOW (daily.yml),
 *             COMMAND_WORKFLOW (command.yml), DAILY_HOUR (3, Berlin time)
 */

export const DEFAULT_TOP = 10;
// A confirm button ("ok:...", "ar:...") is only accepted this long after the runner sent it.
export const CONFIRM_MAX_AGE_MINUTES = 30;
export const MAX_TOP = 50;
// Wishlists sent to the bot; the runner keeps each one on its own.
export const WISHLIST_COMMANDS = { wunschliste: "wunschliste", wunschliste2: "wunschliste2" };

export const BOT_COMMANDS = [
  { command: "status", description: "Datenbank-Statistik und letzter Lauf" },
  { command: "top", description: "Meist ausgeliehene Titel, z. B. /top 10" },
  { command: "fehlend", description: "Wunschlisten-Bücher, die nicht auf der Merkliste sind" },
  { command: "bestellen", description: "Bestellbare Bücher kostenlos bestellen (mit Bestätigung)" },
  { command: "alt", description: "Merkliste-Einträge ohne Wunschliste (mit Entfernen-Button)" },
  { command: "lauf", description: "Täglichen Lauf jetzt starten" },
  { command: "wunschliste", description: "Eigene Wunschliste speichern (Lesezeichen)" },
  { command: "wunschliste2", description: "Zweite Wunschliste speichern (Lesezeichen)" },
  { command: "hilfe", description: "Alle Befehle" },
];

export const HELP_TEXT = [
  "📚 <b>library-tracker</b>",
  "",
  "/status – Datenbank-Statistik und letzter Lauf",
  `/top [Anzahl] – meist ausgeliehene Titel (Standard ${DEFAULT_TOP}, höchstens ${MAX_TOP})`,
  "/fehlend – Wunschlisten-Bücher, die nicht auf der Merkliste sind, mit Grund",
  "/bestellen – Bücher aus einer Zweigstelle kostenlos in die Zentralbibliothek bestellen (Button, dann Bestätigung; nie eine Vormerkung)",
  "/alt – Merkliste-Einträge, die zu keinem Buch auf einer Wunschliste gehören (Button entfernt alle, mit erneuter Prüfung)",
  "/lauf – täglichen Lauf jetzt starten",
  "/wunschliste ISBN … – eigene Wunschliste speichern (Text vom Lesezeichen auf der READO-Liste)",
  "/wunschliste2 ISBN … – zweite Wunschliste speichern; jede Liste bleibt für sich, von der Merkliste fliegt nur, was auf keiner steht",
  "/hilfe – diese Übersicht",
  "",
  "Antworten kommen nach etwa 1–2 Minuten, weil GitHub den Befehl ausführt.",
].join("\n");

/** Parse "/top@MyBot 5" into { name: "top", count: 5 }; null for non-commands. */
export function parseCommand(text) {
  const match = /^\/([a-zA-Z_][a-zA-Z0-9_]*)(?:@\w+)?(?:\s+(.*))?$/s.exec((text || "").trim());
  if (!match) return null;
  const name = match[1].toLowerCase();
  const argument = (match[2] || "").trim();
  if (name === "status") return { name: "status" };
  if (name === "fehlend" || name === "fehlt") return { name: "fehlend" };
  if (name === "lauf" || name === "sync") return { name: "lauf" };
  if (name === "bestellen" || name === "bestellung") return { name: "bestellen" };
  if (name === "alt" || name === "alte") return { name: "alt" };
  if (name === "top") {
    const parsed = Number.parseInt(argument, 10);
    const count = Number.isFinite(parsed) ? Math.min(Math.max(parsed, 1), MAX_TOP) : DEFAULT_TOP;
    return { name: "top", count };
  }
  if (name === "hilfe" || name === "help" || name === "start") return { name: "hilfe" };
  if (WISHLIST_COMMANDS[name]) {
    return { name: WISHLIST_COMMANDS[name], isbns: parseIsbns(argument) };
  }
  return { name: "unknown" };
}

/** ISBN-13s in a message, each once (the runner checks the check digits). */
export function parseIsbns(text) {
  return [...new Set((text || "").match(/(?<!\d)97[89]\d{10}(?!\d)/g) || [])];
}

/** Hour of the day in Berlin (handles summer/winter time). */
export function berlinHour(date) {
  const hour = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Berlin",
    hour: "2-digit",
    hourCycle: "h23",
  }).format(date);
  return Number.parseInt(hour, 10);
}

/** Compare two strings without leaking the position of the first difference. */
export function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** Call a Telegram Bot API method; returns the parsed answer (or { ok: false }). */
export async function telegramApi(env, method, body, fetchFn = fetch) {
  const response = await fetchFn(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  try {
    return await response.json();
  } catch {
    return { ok: response.ok };
  }
}

export async function sendTelegram(env, text, fetchFn = fetch) {
  const response = await fetchFn(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      chat_id: env.TELEGRAM_CHAT_ID,
      text,
      parse_mode: "HTML",
      disable_web_page_preview: true,
    }),
  });
  return response.ok;
}

/** Start a workflow in the private runner. Returns null on success, else an error text. */
export async function dispatchWorkflow(env, workflow, inputs = {}, fetchFn = fetch) {
  const url = `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${workflow}/dispatches`;
  const response = await fetchFn(url, {
    method: "POST",
    headers: {
      accept: "application/vnd.github+json",
      authorization: `Bearer ${env.GITHUB_TOKEN}`,
      "content-type": "application/json",
      "user-agent": "library-tracker-worker",
      "x-github-api-version": "2022-11-28",
    },
    body: JSON.stringify({ ref: env.GITHUB_BRANCH || "main", inputs }),
  });
  if (response.status === 204 || response.ok) return null;
  const hints = {
    401: "Token ungültig oder abgelaufen",
    403: "Token hat keine Actions-Schreibrechte",
    404: "Repository, Workflow-Datei oder Token-Zugriff falsch",
    422: "Branch falsch oder Workflow ohne workflow_dispatch",
  };
  return `GitHub HTTP ${response.status}${hints[response.status] ? ` (${hints[response.status]})` : ""}`;
}

/** Handle one Telegram update. Messages from other chats are ignored silently. */
export async function handleUpdate(update, env, fetchFn = fetch) {
  const message = update && (update.message || update.edited_message);
  if (!message || !message.chat || String(message.chat.id) !== String(env.TELEGRAM_CHAT_ID)) {
    return "ignored";
  }
  const command = parseCommand(message.text);
  if (!command || command.name === "unknown" || command.name === "hilfe") {
    await sendTelegram(env, HELP_TEXT, fetchFn);
    return "help";
  }

  let workflow = env.COMMAND_WORKFLOW || "command.yml";
  let inputs = { command: command.name };
  if (command.name === "bestellen") {
    inputs = { command: "bestellbar" };
  }
  let ack = `⏳ /${command.name} läuft, die Antwort kommt in 1–2 Minuten.`;
  if (command.name === "top") {
    inputs = { command: "top", count: String(command.count) };
    ack = `⏳ /top ${command.count} läuft, die Antwort kommt in 1–2 Minuten.`;
  } else if (command.isbns) {
    if (!command.isbns.length) {
      await sendTelegram(
        env,
        `⚠️ /${command.name} ohne ISBN. Den Text bitte mit dem Lesezeichen auf der READO-Liste erzeugen.`,
        fetchFn,
      );
      return "empty";
    }
    inputs = { command: command.name, target: command.isbns.join(" ") };
    ack = `⏳ ${command.isbns.length} ISBNs empfangen, die Antwort kommt in 1–2 Minuten.`;
  } else if (command.name === "lauf") {
    workflow = env.DAILY_WORKFLOW || "daily.yml";
    inputs = {};
    ack = "⏳ Der tägliche Lauf startet jetzt. Die Übersicht kommt wie gewohnt, wenn sich etwas geändert hat.";
  }

  const error = await dispatchWorkflow(env, workflow, inputs, fetchFn);
  await sendTelegram(env, error ? `⚠️ Konnte /${command.name} nicht starten: ${error}.` : ack, fetchFn);
  return error ? "error" : command.name;
}

/**
 * Buttons sent by the runner. Callback data is "<action>:<id>[:<minute>]":
 *   ob:<copy number>            check a free branch order (nothing is ordered yet)
 *   ok:<copy number>:<minute>   confirm that order (only within CONFIRM_MAX_AGE_MINUTES;
 *                               minute = Unix minutes in base 36, set by the runner)
 *   ar:<fingerprint>:<minute>   remove the Merkliste entries without a wishlist book
 *                               that /alt showed (same age limit; the runner checks
 *                               the fingerprint against the Merkliste again)
 *   x                           cancel: remove the buttons
 * A later renew button can add an entry here with its own command.
 */
export const CALLBACK_ACTIONS = {
  ob: { command: "bestellen-pruefen", ack: "Prüfe die Bestellung … (1–2 Minuten)" },
  ok: {
    command: "bestellen",
    ack: "Bestellung wird gesendet … (1–2 Minuten)",
    confirm: true,
    expired: "Der Button ist abgelaufen. Nichts bestellt, bitte /bestellen neu starten.",
  },
  ar: {
    command: "alt-entfernen",
    ack: "Einträge werden entfernt … (einige Minuten)",
    confirm: true,
    expired: "Der Button ist abgelaufen. Nichts entfernt, bitte /alt neu starten.",
  },
};

/** Parse callback data; null when it does not match the format. */
export function parseCallback(data) {
  if (data === "x") return { action: "x" };
  const match = /^([a-z]{1,8}):(\d{4,20})(?::([0-9a-z]{1,10}))?$/.exec(data || "");
  if (!match || !Object.hasOwn(CALLBACK_ACTIONS, match[1])) return null;
  const minute = match[3] === undefined ? null : Number.parseInt(match[3], 36);
  return { action: match[1], id: match[2], minute };
}

/** Handle a button tap. Only taps from the configured chat count. */
export async function handleCallback(query, env, fetchFn = fetch, now = Date.now()) {
  const message = query && query.message;
  if (!message || !message.chat || String(message.chat.id) !== String(env.TELEGRAM_CHAT_ID)) {
    return "ignored";
  }
  const answer = (text) => telegramApi(env, "answerCallbackQuery", { callback_query_id: query.id, text }, fetchFn);
  const removeButtons = () =>
    telegramApi(
      env,
      "editMessageReplyMarkup",
      { chat_id: message.chat.id, message_id: message.message_id, reply_markup: { inline_keyboard: [] } },
      fetchFn,
    );

  const parsed = parseCallback(query.data);
  if (!parsed) {
    await answer("Unbekannter Button.");
    return "unknown";
  }
  if (parsed.action === "x") {
    await removeButtons();
    await answer("Abgebrochen, nichts geändert.");
    return "cancelled";
  }
  const action = CALLBACK_ACTIONS[parsed.action];
  if (action.confirm) {
    // Remove the confirm button first, so a second tap cannot run it twice.
    await removeButtons();
    const ageMinutes = parsed.minute === null ? Infinity : Math.floor(now / 60000) - parsed.minute;
    if (!(ageMinutes >= 0 && ageMinutes <= CONFIRM_MAX_AGE_MINUTES)) {
      await answer(action.expired);
      return "expired";
    }
  }
  const error = await dispatchWorkflow(
    env,
    env.COMMAND_WORKFLOW || "command.yml",
    { command: action.command, target: parsed.id },
    fetchFn,
  );
  if (error) {
    await answer("Konnte nicht starten.");
    await sendTelegram(env, `⚠️ Konnte ${action.command} nicht starten: ${error}.`, fetchFn);
    return "error";
  }
  await answer(action.ack);
  return action.command;
}

/** Register the webhook (with secret token) and the command menu at Telegram. */
export async function setup(env, origin, fetchFn = fetch) {
  const api = `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}`;
  const post = (method, body) =>
    fetchFn(`${api}/${method}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }).then((response) => response.json());
  const webhook = await post("setWebhook", {
    url: `${origin}/telegram`,
    secret_token: env.TELEGRAM_WEBHOOK_SECRET,
    allowed_updates: ["message", "callback_query"],
    drop_pending_updates: true,
  });
  const commands = await post("setMyCommands", { commands: BOT_COMMANDS });
  return { webhook: Boolean(webhook.ok), commands: Boolean(commands.ok), description: webhook.description || "" };
}

export async function runScheduled(scheduledTime, env, fetchFn = fetch) {
  // Two cron triggers (01:17 and 02:17 UTC); only the one that is DAILY_HOUR in Berlin starts the run.
  if (berlinHour(new Date(scheduledTime)) !== Number(env.DAILY_HOUR || 3)) return "skipped";
  const error = await dispatchWorkflow(env, env.DAILY_WORKFLOW || "daily.yml", {}, fetchFn);
  if (error) {
    await sendTelegram(env, `⚠️ Der tägliche Lauf konnte nicht gestartet werden: ${error}.`, fetchFn);
    return "error";
  }
  return "started";
}

const missingConfig = (env) =>
  ["GITHUB_TOKEN", "GITHUB_REPO", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_WEBHOOK_SECRET"].filter(
    (name) => !env[name],
  );

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const missing = missingConfig(env);
    if (missing.length) return new Response(`Fehlende Einstellungen: ${missing.join(", ")}`, { status: 500 });

    if (url.pathname === "/telegram" && request.method === "POST") {
      if (!safeEqual(request.headers.get("x-telegram-bot-api-secret-token"), env.TELEGRAM_WEBHOOK_SECRET)) {
        return new Response("forbidden", { status: 403 });
      }
      let update;
      try {
        update = await request.json();
      } catch {
        return new Response("ok");
      }
      try {
        if (update && update.callback_query) await handleCallback(update.callback_query, env);
        else await handleUpdate(update, env);
      } catch (error) {
        console.log(`Update failed: ${error && error.name}`);
      }
      // Always 200, otherwise Telegram repeats the update.
      return new Response("ok");
    }

    if (url.pathname === "/setup" && request.method === "GET") {
      if (!safeEqual(url.searchParams.get("secret"), env.TELEGRAM_WEBHOOK_SECRET)) {
        return new Response("forbidden", { status: 403 });
      }
      const result = await setup(env, url.origin);
      const ok = result.webhook && result.commands;
      const text = ok
        ? "✅ Webhook und Befehlsmenü eingerichtet. Schick dem Bot jetzt /status."
        : `❌ Einrichtung fehlgeschlagen: ${JSON.stringify(result)}`;
      return new Response(text, { status: ok ? 200 : 502, headers: { "content-type": "text/plain; charset=utf-8" } });
    }

    return new Response("library-tracker worker läuft.", { headers: { "content-type": "text/plain; charset=utf-8" } });
  },

  async scheduled(controller, env, ctx) {
    ctx.waitUntil(runScheduled(controller.scheduledTime, env));
  },
};
