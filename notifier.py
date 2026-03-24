"""
notifier.py
-----------
Telegram notification helper. Simple, fire-and-forget.
If it fails, it logs and continues — never stops the bot.
"""

import os
import logging

import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
_ENABLED = bool(_TOKEN and _CHAT_ID)

if not _ENABLED:
    logger.warning("Telegram not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing). Notifications disabled.")


def send(text: str) -> None:
    """
    Send a message to the configured Telegram chat.
    Silently fails if Telegram is not configured or the request fails.
    """
    if not _ENABLED:
        return
    try:
        url = f"https://api.telegram.org/bot{_TOKEN}/sendMessage"
        response = requests.post(
            url,
            json={"chat_id": _CHAT_ID, "text": text},
            timeout=5,
        )
        if not response.ok:
            logger.warning("Telegram send failed: %s", response.text)
    except Exception as exc:
        logger.warning("Telegram notification error: %s", exc)
