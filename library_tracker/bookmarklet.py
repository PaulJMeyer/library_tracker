"""Bookmarklets that turn a READO list the user has open into a bot message.

The user opens the wishlist in their own browser; tapping the bookmarklet scrolls
the page to the end (READO loads books while scrolling), collects the ISBNs of the
book links on it and shows a ready-made message ("/wunschliste 978... 978...") with
a copy button, to be sent to the Telegram bot. Nothing is sent anywhere by the
bookmarklet itself, and READO only sees a normal page view by the user.
"""

from __future__ import annotations

import re
from urllib.parse import quote

from library_tracker.services.wishlist_import import BOT_COMMANDS, ImportListType

# Telegram splits longer messages, and the bot only reads the first part.
MAX_MESSAGE_LENGTH = 4096

# Plain ES2017 without "//" comments, so it survives being joined into one line.
_SOURCE = """
(async () => {
  const command = "/__COMMAND__";
  const label = "__LABEL__";
  const isbns = new Set();
  const collect = () => {
    for (const link of document.querySelectorAll('a[href*="/book/"]')) {
      const path = new URL(link.getAttribute("href"), location.href).pathname;
      const match = /\\/book\\/[^\\/]+\\/(97[89]\\d{10})\\/?$/.exec(path);
      if (match) isbns.add(match[1]);
    }
  };
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;inset:12px;z-index:2147483647;background:#fff;"
    + "color:#000;border:2px solid #333;border-radius:8px;padding:12px;"
    + "font:16px sans-serif;display:flex;flex-direction:column;gap:8px;overflow:auto";
  const info = document.createElement("div");
  info.textContent = label + ": Liste wird bis zum Ende geladen …";
  box.appendChild(info);
  document.body.appendChild(box);
  let last = -1;
  let unchanged = 0;
  for (let round = 0; round < 120 && unchanged < 4; round += 1) {
    collect();
    if (isbns.size === last) unchanged += 1; else { last = isbns.size; unchanged = 0; }
    window.scrollBy(0, -300);
    await new Promise((resolve) => setTimeout(resolve, 100));
    window.scrollTo(0, document.body.scrollHeight);
    await new Promise((resolve) => setTimeout(resolve, 700));
  }
  collect();
  const text = command + " " + [...isbns].join(" ");
  if (!isbns.size) {
    info.textContent = label + ": keine Bücher gefunden. Ist eine READO-Liste geöffnet?";
  } else if (text.length > __MAX__) {
    info.textContent = label + ": " + isbns.size + " Bücher sind zu viele für eine "
      + "Telegram-Nachricht. Bitte melden, dann wird die Nachricht aufgeteilt.";
  } else {
    info.textContent = label + ": " + isbns.size + " Bücher gefunden. Stimmt die Zahl "
      + "mit READO überein? Dann kopieren und an den Bot schicken.";
  }
  const field = document.createElement("textarea");
  field.value = isbns.size ? text : "";
  field.readOnly = true;
  field.style.cssText = "flex:1;min-height:6em;font:12px monospace";
  const copy = document.createElement("button");
  copy.textContent = "Kopieren";
  copy.onclick = async () => {
    field.select();
    try { await navigator.clipboard.writeText(field.value); }
    catch (error) { document.execCommand("copy"); }
    copy.textContent = "Kopiert ✓";
  };
  const close = document.createElement("button");
  close.textContent = "Schließen";
  close.onclick = () => box.remove();
  box.append(field, copy, close);
  window.scrollTo(0, 0);
})();
"""

LABELS: dict[ImportListType, str] = {
    "wishlist": "Meine Wunschliste",
    "second_wishlist": "Zweite Wunschliste",
}


def bookmarklet_source(list_type: ImportListType) -> str:
    """Readable JavaScript of the bookmarklet for one wishlist."""
    return (
        _SOURCE.replace("__COMMAND__", BOT_COMMANDS[list_type])
        .replace("__LABEL__", LABELS[list_type])
        .replace("__MAX__", str(MAX_MESSAGE_LENGTH))
        .strip()
    )


def bookmarklet_url(list_type: ImportListType) -> str:
    """The `javascript:` address to save as a bookmark."""
    one_line = re.sub(r"\s*\n\s*", " ", bookmarklet_source(list_type))
    return "javascript:" + quote(one_line, safe="()=>{}[];,.:+!?*'/=")
