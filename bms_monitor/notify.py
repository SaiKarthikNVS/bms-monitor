from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
import uuid
from typing import Callable, Optional

from .config import Notifiers, TelegramCfg

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, cfg: Notifiers):
        self.cfg = cfg
        self.commands: Optional[TelegramCommands] = None

    def send(self, title: str, message: str, url: Optional[str] = None, photo: Optional[bytes] = None):
        body = message if not url else f"{message}\n{url}"
        if self.cfg.console:
            print(f"\n🔔 {title}\n{body}\n", flush=True)
        if self.cfg.telegram.enabled:
            _telegram(self.cfg.telegram, f"{title}\n{body}", photo)

    def start_commands(self, status_fn: Callable[[], str]) -> Optional["TelegramCommands"]:
        """Listen for /status and /stop from the configured chat (Telegram only)."""
        tg = self.cfg.telegram
        if not (tg.enabled and tg.bot_token and tg.chat_id):
            return None
        self.commands = TelegramCommands(tg, status_fn)
        self.commands.start()
        return self.commands


def _telegram(tg: TelegramCfg, text: str, photo: Optional[bytes] = None):
    for chat_id in [tg.chat_id, *map(str, tg.extra_chat_ids)]:
        _telegram_one(tg, str(chat_id), text, photo)


def _telegram_one(tg: TelegramCfg, chat_id: str, text: str, photo: Optional[bytes] = None):
    if not (tg.bot_token and tg.chat_id):
        log.warning("telegram enabled but bot_token/chat_id missing")
        return
    api = f"https://api.telegram.org/bot{tg.bot_token}"
    if photo:
        b = f"----bms{uuid.uuid4().hex}"
        parts = [("chat_id", chat_id), ("caption", text[:1024])]
        body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                        for k, v in parts)
        body += (f'--{b}\r\nContent-Disposition: form-data; name="photo"; filename="seats.png"\r\n'
                 f"Content-Type: image/png\r\n\r\n").encode() + photo + f"\r\n--{b}--\r\n".encode()
        req = urllib.request.Request(f"{api}/sendPhoto", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    else:
        req = urllib.request.Request(
            f"{api}/sendMessage",
            data=json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": True}).encode(),
            headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 200:
                log.warning("telegram returned %s", r.status)
    except Exception as e:  # noqa: BLE001
        log.warning("telegram send failed: %s", e)


class TelegramCommands(threading.Thread):
    """Background long-poll of getUpdates; /stop sets stop_event, /status replies with status_fn()."""

    def __init__(self, tg: TelegramCfg, status_fn: Callable[[], str]):
        super().__init__(daemon=True)
        self.tg, self.status_fn = tg, status_fn
        self.stop_event = threading.Event()
        self.offset: Optional[int] = None

    def _updates(self, timeout: int, offset: Optional[int]):
        q = {"timeout": timeout}
        if offset is not None:
            q["offset"] = offset
        url = f"https://api.telegram.org/bot{self.tg.bot_token}/getUpdates?" + urllib.parse.urlencode(q)
        with urllib.request.urlopen(url, timeout=timeout + 10) as r:
            return json.load(r)["result"]

    def run(self):
        try:  # skip anything sent before the watch started
            old = self._updates(0, -1)
            self.offset = old[-1]["update_id"] + 1 if old else None
        except Exception as e:  # noqa: BLE001
            log.warning("telegram commands unavailable: %s", e)
            return
        while not self.stop_event.is_set():
            try:
                updates = self._updates(20, self.offset)
            except Exception:  # noqa: BLE001
                time.sleep(5)
                continue
            for u in updates:
                self.offset = u["update_id"] + 1
                m = u.get("message") or {}
                if str((m.get("chat") or {}).get("id")) != str(self.tg.chat_id):
                    continue
                text = (m.get("text") or "").strip().lower()
                if text.startswith("/stop"):
                    _telegram(self.tg, "Stopping the watch.")
                    self.stop_event.set()
                elif text.startswith("/status"):
                    _telegram(self.tg, self.status_fn())
