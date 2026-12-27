"""Outbound notifications to the bot owner's allowlisted private chat."""

import html
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request
from setup_studio import NoRedirect


def owner_config():
    entries = {}
    for line in (Path.home() / ".hermes/.env").read_text().splitlines():
        name, _, value = line.removeprefix("export ").partition("=")
        if name in {
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_HOME_CHANNEL",
            "TELEGRAM_ALLOWED_USERS",
        }:
            entries[name] = value.strip().strip("\"'")
    owner = entries.get("TELEGRAM_HOME_CHANNEL", "")
    token = entries.get("TELEGRAM_BOT_TOKEN", "")
    if (
        not re.fullmatch(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}", token)
        or not owner.isdecimal()
        or owner not in re.findall(r"-?\d+", entries.get("TELEGRAM_ALLOWED_USERS", ""))
    ):
        raise ValueError("Configure an allowlisted private owner chat in Hermes.")
    return token, owner


class RetryAfter(Exception):
    pass


def notify_owner(title, body):
    token, owner = owner_config()
    payload = {
        "chat_id": owner,
        "rich_message": {
            "html": "<b>" + html.escape(title[:90]) + "</b>\n" + html.escape(body[:350])
        },
        "skip_entity_detection": True,
    }
    req = Request(
        "https://api.telegram.org/bot" + token + "/sendRichMessage",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            req, timeout=10
        ) as response:
            result = json.load(response)
    except HTTPError as err:
        if err.code == 429:
            try:
                seconds = int(
                    json.load(err).get("parameters", {}).get("retry_after", 60)
                )
            except (ValueError, OSError):
                seconds = 60
            raise RetryAfter(max(1, min(seconds, 86400))) from None
        raise RuntimeError(f"Telegram returned HTTP {err.code}") from None
    item = result.get("result", {})
    if (
        not result.get("ok")
        or str(item.get("chat", {}).get("id")) != owner
        or not item.get("message_id")
    ):
        raise RuntimeError("Telegram delivery was not acknowledged")
    return item["message_id"]
