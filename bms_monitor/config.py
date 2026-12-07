from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import yaml


@dataclass
class Theatre:
    name: str
    url: str
    days_ahead: int = 2
    movies: List[str] = field(default_factory=list)   # new-shows mode filter; [] = every movie
    ticket_quantity: int = 2

    def wants_movie(self, title: Optional[str]) -> bool:
        if not self.movies:
            return True
        t = (title or "").lower()
        return any(m.lower() in t for m in self.movies)


@dataclass
class TelegramCfg:
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    extra_chat_ids: List[str] = field(default_factory=list)   # also get alerts; cannot send /stop or /status


@dataclass
class Notifiers:
    console: bool = True
    telegram: TelegramCfg = field(default_factory=TelegramCfg)


@dataclass
class Config:
    theatres: List[Theatre]
    notifiers: Notifiers = field(default_factory=Notifiers)
    unblock_interval_seconds: int = 30     # seat-watch, fast mode: how often the seat layout is reloaded
    slow_interval_seconds: int = 300       # seat-watch, slow mode: until fast_window_hours before the show
    fast_window_hours: float = 4           # theatres release blocked rows ~4h before showtime
    unblock_min_seats: int = 4             # seat-watch: alert when at least this many seats newly open
    poll_interval_minutes: int = 15        # new-shows mode: how often the venue page is re-read
    headless: bool = False
    browser_channel: Optional[str] = "chrome"   # "chrome" = your installed Google Chrome; None = bundled Chromium
    cdp_url: Optional[str] = None               # attach to a Chrome you started yourself (see start-chrome.sh)
    state_db: str = "state.sqlite3"
    dump_dir: Optional[str] = "dumps"


def load_config(path: str) -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}

    theatres = []
    for t in raw.get("theatres", []):
        t.pop("good_seats", None); t.pop("date_in_url", None)   # keys from older configs
        # accept a URL copied with a date on the end (…/PRHN/20261115) and normalise it
        t["url"] = re.sub(r"/\d{8}/?$", "", t["url"].strip().rstrip("/"))
        t["url"] = re.sub(r"^http://", "https://", t["url"])
        theatres.append(Theatre(**t))
    if not theatres:
        raise SystemExit("config: at least one theatre is required")

    n = raw.get("notifiers", {}) or {}
    tg = TelegramCfg(**(n.pop("telegram", {}) or {}))
    notifiers = Notifiers(telegram=tg, **n)

    known = Config.__dataclass_fields__
    rest = {k: v for k, v in raw.items() if k in known and k not in ("theatres", "notifiers")}
    return Config(theatres=theatres, notifiers=notifiers, **rest)
