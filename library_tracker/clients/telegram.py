from __future__ import annotations

import json

import requests

TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_MAX_MESSAGE_LENGTH = 4096
REQUEST_TIMEOUT = 15


# Inline keyboard: rows of (label, callback data). Callback data is at most 64 bytes.
Buttons = list[list[tuple[str, str]]]
MAX_CALLBACK_DATA_BYTES = 64


def inline_keyboard(buttons: Buttons) -> str:
    rows = []
    for row in buttons:
        for _, data in row:
            if len(data.encode()) > MAX_CALLBACK_DATA_BYTES:
                raise ValueError(f"Callback data too long: {data!r}")
        rows.append([{"text": label, "callback_data": data} for label, data in row])
    return json.dumps({"inline_keyboard": rows}, ensure_ascii=False)


class TelegramError(RuntimeError):
    """Raised when a Telegram message cannot be delivered."""


def split_message(text: str, limit: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> list[str]:
    """Split text at line breaks into chunks that fit Telegram's length limit."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


class TelegramClient:
    def __init__(
        self,
        token: str,
        chat_id: str,
        session: requests.Session | None = None,
    ) -> None:
        self.token = token
        self.chat_id = chat_id
        self.session = session or requests.Session()

    def send_message(self, text: str, *, buttons: Buttons | None = None) -> None:
        """Send text (split at Telegram's length limit); `buttons` go below the last part."""
        url = TELEGRAM_API_URL.format(token=self.token)
        chunks = split_message(text)
        for index, chunk in enumerate(chunks):
            data = {
                "chat_id": self.chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            }
            if buttons and index == len(chunks) - 1:
                data["reply_markup"] = inline_keyboard(buttons)
            try:
                response = self.session.post(url, data=data, timeout=REQUEST_TIMEOUT)
            except requests.RequestException as exc:
                # Never include the URL: it contains the bot token.
                raise TelegramError(f"Telegram request failed: {type(exc).__name__}") from None

            if response.status_code != 200:
                description = ""
                try:
                    description = str(response.json().get("description", ""))
                except ValueError:
                    pass
                raise TelegramError(
                    f"Telegram rejected the message (HTTP {response.status_code}) {description}".strip()
                )
