import assert from "node:assert/strict";
import { test } from "node:test";

import worker, {
  berlinHour,
  handleCallback,
  handleUpdate,
  parseCallback,
  parseCommand,
  runScheduled,
  safeEqual,
} from "../worker.js";

const env = {
  GITHUB_TOKEN: "gh-token",
  GITHUB_REPO: "owner/runner",
  TELEGRAM_BOT_TOKEN: "123:bot",
  TELEGRAM_CHAT_ID: "42",
  TELEGRAM_WEBHOOK_SECRET: "s3cret",
};

function fakeFetch(githubStatus = 204) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url, body: JSON.parse(init.body) });
    if (url.startsWith("https://api.github.com")) return new Response(null, { status: githubStatus });
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  };
  return { fn, calls };
}

const update = (text, chatId = 42) => ({ message: { chat: { id: chatId }, text } });

test("parseCommand understands commands, bot suffixes and limits", () => {
  assert.deepEqual(parseCommand("/status"), { name: "status" });
  assert.deepEqual(parseCommand("/status@LibraryBot"), { name: "status" });
  assert.deepEqual(parseCommand("/top"), { name: "top", count: 10 });
  assert.deepEqual(parseCommand("/top 5"), { name: "top", count: 5 });
  assert.deepEqual(parseCommand("/top 999"), { name: "top", count: 50 });
  assert.deepEqual(parseCommand("/top 0"), { name: "top", count: 1 });
  assert.deepEqual(parseCommand("/top abc"), { name: "top", count: 10 });
  assert.deepEqual(parseCommand("/lauf"), { name: "lauf" });
  assert.deepEqual(parseCommand("/fehlend"), { name: "fehlend" });
  assert.deepEqual(parseCommand("/bestellen"), { name: "bestellen" });
  assert.deepEqual(parseCommand("/start"), { name: "hilfe" });
  assert.deepEqual(parseCommand("/foo"), { name: "unknown" });
  assert.equal(parseCommand("hallo"), null);
  assert.equal(parseCommand(undefined), null);
});

test("berlinHour follows summer and winter time", () => {
  assert.equal(berlinHour(new Date("2026-12-02T02:17:00Z")), 3);
  assert.equal(berlinHour(new Date("2026-07-02T01:17:00Z")), 3);
  assert.equal(berlinHour(new Date("2026-07-02T02:17:00Z")), 4);
});

test("safeEqual", () => {
  assert.ok(safeEqual("abc", "abc"));
  assert.ok(!safeEqual("abc", "abd"));
  assert.ok(!safeEqual(null, "abc"));
});

test("messages from other chats are ignored", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("/status", 7), env, fn), "ignored");
  assert.equal(calls.length, 0);
});

test("/top dispatches the command workflow and acknowledges", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("/top 3"), env, fn), "top");
  assert.equal(calls[0].url, "https://api.github.com/repos/owner/runner/actions/workflows/command.yml/dispatches");
  assert.deepEqual(calls[0].body, { ref: "main", inputs: { command: "top", count: "3" } });
  assert.equal(calls[1].body.chat_id, "42");
  assert.match(calls[1].body.text, /\/top 3 läuft/);
});

test("/lauf dispatches the daily workflow without inputs", async () => {
  const { fn, calls } = fakeFetch();
  await handleUpdate(update("/lauf"), env, fn);
  assert.match(calls[0].url, /workflows\/daily\.yml\/dispatches$/);
  assert.deepEqual(calls[0].body.inputs, {});
});

test("/fehlend dispatches the command workflow", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("/fehlend"), env, fn), "fehlend");
  assert.match(calls[0].url, /workflows\/command\.yml\/dispatches$/);
  assert.deepEqual(calls[0].body.inputs, { command: "fehlend" });
  assert.match(calls[1].body.text, /\/fehlend läuft/);
});

test("/wunschliste and /wunschliste2 forward the ISBNs to the command workflow", async () => {
  assert.deepEqual(parseCommand("/wunschliste2 9783442314508, 9783442314508 x 12345"), {
    name: "wunschliste2",
    isbns: ["9783442314508"],
  });
  const { fn, calls } = fakeFetch();
  const text = "/wunschliste 9783442314508 9780141036144";
  assert.equal(await handleUpdate(update(text), env, fn), "wunschliste");
  assert.deepEqual(calls[0].body.inputs, {
    command: "wunschliste",
    target: "9783442314508 9780141036144",
  });
  assert.match(calls[1].body.text, /2 ISBNs empfangen/);
});

test("/wunschliste without ISBNs starts nothing", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("/wunschliste2"), env, fn), "empty");
  assert.equal(calls.length, 1);
  assert.match(calls[0].body.text, /ohne ISBN/);
});

test("GitHub errors are reported in Telegram", async () => {
  const { fn, calls } = fakeFetch(401);
  assert.equal(await handleUpdate(update("/status"), env, fn), "error");
  assert.match(calls[1].body.text, /HTTP 401 \(Token ungültig oder abgelaufen\)/);
});

test("unknown text gets the help text without a dispatch", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("hallo"), env, fn), "help");
  assert.equal(calls.length, 1);
  assert.match(calls[0].body.text, /\/status/);
});

test("scheduled run starts only at the Berlin hour", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await runScheduled(Date.parse("2026-12-02T01:17:00Z"), env, fn), "skipped");
  assert.equal(await runScheduled(Date.parse("2026-12-02T02:17:00Z"), env, fn), "started");
  assert.equal(calls.length, 1);
  const failing = fakeFetch(404);
  assert.equal(await runScheduled(Date.parse("2026-12-02T02:17:00Z"), env, failing.fn), "error");
  assert.match(failing.calls[1].body.text, /nicht gestartet/);
});

test("webhook requires the secret token header", async () => {
  const request = (headers) =>
    new Request("https://w.example/telegram", { method: "POST", headers, body: JSON.stringify(update("hallo", 7)) });
  assert.equal((await worker.fetch(request({}), env)).status, 403);
  assert.equal((await worker.fetch(request({ "x-telegram-bot-api-secret-token": "wrong!" }), env)).status, 403);
  assert.equal((await worker.fetch(request({ "x-telegram-bot-api-secret-token": "s3cret" }), env)).status, 200);
});

test("setup requires the secret", async () => {
  const response = await worker.fetch(new Request("https://w.example/setup?secret=nope"), env);
  assert.equal(response.status, 403);
});

test("missing configuration is reported", async () => {
  const response = await worker.fetch(new Request("https://w.example/"), {});
  assert.equal(response.status, 500);
  assert.match(await response.text(), /GITHUB_TOKEN/);
});

const NOW = Date.parse("2026-12-07T18:00:00Z");
const minute36 = (offsetMinutes = 0) => (Math.floor(NOW / 60000) - offsetMinutes).toString(36);
const tap = (data, chatId = 42) => ({ id: "q1", data, message: { chat: { id: chatId }, message_id: 9 } });
const methods = (calls) => calls.map((call) => call.url.split("/").pop());

test("/bestellen asks the runner for the list of orderable books", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("/bestellen"), env, fn), "bestellen");
  assert.deepEqual(calls[0].body.inputs, { command: "bestellbar" });
});

test("parseCallback accepts only known actions and copy numbers", () => {
  assert.deepEqual(parseCallback("ob:2108210478"), { action: "ob", id: "2108210478", minute: null });
  assert.deepEqual(parseCallback("ok:2108210478:z"), { action: "ok", id: "2108210478", minute: 35 });
  assert.deepEqual(parseCallback("x"), { action: "x" });
  assert.equal(parseCallback("vm:2108210478"), null);
  assert.equal(parseCallback("ob:12"), null);
  assert.equal(parseCallback("ob:12345;rm"), null);
  assert.equal(parseCallback(undefined), null);
});

test("an order button starts only the check, without removing the list", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleCallback(tap("ob:2108210478"), env, fn, NOW), "bestellen-pruefen");
  assert.deepEqual(calls[0].body.inputs, { command: "bestellen-pruefen", target: "2108210478" });
  assert.deepEqual(methods(calls), ["dispatches", "answerCallbackQuery"]);
});

test("a fresh confirm button removes its buttons and then orders", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleCallback(tap(`ok:2108210478:${minute36(5)}`), env, fn, NOW), "bestellen");
  assert.deepEqual(methods(calls), ["editMessageReplyMarkup", "dispatches", "answerCallbackQuery"]);
  assert.deepEqual(calls[1].body.inputs, { command: "bestellen", target: "2108210478" });
});

test("an old or undated confirm button orders nothing", async () => {
  for (const data of [`ok:2108210478:${minute36(31)}`, "ok:2108210478", `ok:2108210478:${minute36(-5)}`]) {
    const { fn, calls } = fakeFetch();
    assert.equal(await handleCallback(tap(data), env, fn, NOW), "expired");
    assert.ok(!methods(calls).includes("dispatches"));
  }
});

test("cancel removes the buttons; taps from other chats are ignored", async () => {
  const cancel = fakeFetch();
  assert.equal(await handleCallback(tap("x"), env, cancel.fn, NOW), "cancelled");
  assert.deepEqual(methods(cancel.calls), ["editMessageReplyMarkup", "answerCallbackQuery"]);
  const other = fakeFetch();
  assert.equal(await handleCallback(tap(`ok:2108210478:${minute36()}`, 7), env, other.fn, NOW), "ignored");
  assert.equal(other.calls.length, 0);
});

test("/alt asks the runner for the Merkliste entries without a wishlist book", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleUpdate(update("/alt"), env, fn), "alt");
  assert.deepEqual(calls[0].body.inputs, { command: "alt" });
});

test("a fresh remove button removes its buttons and passes the fingerprint", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleCallback(tap(`ar:0123456789:${minute36(2)}`), env, fn, NOW), "alt-entfernen");
  assert.deepEqual(methods(calls), ["editMessageReplyMarkup", "dispatches", "answerCallbackQuery"]);
  assert.deepEqual(calls[1].body.inputs, { command: "alt-entfernen", target: "0123456789" });
});

test("an old remove button removes nothing", async () => {
  const { fn, calls } = fakeFetch();
  assert.equal(await handleCallback(tap(`ar:0123456789:${minute36(31)}`), env, fn, NOW), "expired");
  assert.ok(!methods(calls).includes("dispatches"));
  assert.match(calls.at(-1).body.text, /Nichts entfernt, bitte \/alt/);
});
