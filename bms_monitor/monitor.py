from __future__ import annotations

import logging
import random
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

from .config import Config, Theatre
from .models import Show
from .notify import Notifier
from .parsers import open_categories
from .scraper import BlockedError, BmsBrowser
from .state import State

log = logging.getLogger(__name__)

SeatId = Tuple[str, str]   # (row, number)


# ---------------------------------------------------------------------------
# seat-unblock watch (primary mode)
# ---------------------------------------------------------------------------
def newly_available(prev: Optional[Set[SeatId]], seats) -> Tuple[Set[SeatId], Set[SeatId]]:
    """Return (seats available now, seats that were not available last time)."""
    now = {(s.row, s.number) for s in seats if s.available}
    return now, (now - prev if prev is not None else set())


def show_datetime(show: Show) -> Optional[datetime]:
    try:
        return datetime.strptime(f"{show.date} {show.time}", "%Y-%m-%d %I:%M %p")
    except ValueError:
        return None


def poll_interval(cfg: Config, starts: List[Optional[datetime]], now: datetime) -> Tuple[int, str]:
    """Fast polling inside fast_window_hours of the nearest show, slow before that."""
    window = timedelta(hours=cfg.fast_window_hours)
    if any(s is None or s - now <= window for s in starts):
        return cfg.unblock_interval_seconds, "fast"
    return cfg.slow_interval_seconds, "slow"


def watch_unblock(targets: List[Tuple[Theatre, Show]], cfg: Config, notifier: Notifier,
                  browsers: Dict[str, BmsBrowser]):
    """Poll the seat layouts of (theatre, show) targets until each starts; alert on every release wave.

    `browsers` holds one browser tab per (theatre name, show date), so venue pages are never shared.
    """
    starts = {s.key: show_datetime(s) for _, s in targets}
    prev: Dict[str, Set[SeatId]] = {}
    opened: Dict[str, Dict[SeatId, datetime]] = {}   # released seats we keep an eye on
    status = {"text": "starting"}
    cmds = notifier.start_commands(lambda: status["text"])
    backoff = 1
    log.info("watching %d show(s); alert on %d+ newly bookable seats", len(targets), cfg.unblock_min_seats)
    while True:
        now_t = datetime.now()
        active = [(t, s) for t, s in targets if starts[s.key] is None or now_t < starts[s.key]]
        if not active:
            log.info("all showtimes reached, watch finished")
            break
        if cmds and cmds.stop_event.is_set():
            log.info("stopped from Telegram")
            break
        interval, mode = poll_interval(cfg, [starts[s.key] for _, s in active], now_t)
        lines = []
        for theatre, show in active:
            browser = browsers[(theatre.name, show.date)]
            try:
                seats, seat_url = browser.get_seat_layout(theatre, show)
                backoff = 1
            except BlockedError as e:
                backoff = min(backoff * 2, 8)
                pause = cfg.unblock_interval_seconds * backoff
                log.error("%s", e)
                notifier.send("BMS watch paused", f"Site blocked the browser; retrying in {pause}s")
                time.sleep(pause)
                break
            if not seats:
                log.warning("%s: seat layout not parsed this round (see dumps/)", show.time)
                continue
            now, new = newly_available(prev.get(show.key), seats)
            link = show.layout_url(theatre.url) or seat_url
            head = f"{show.movie} — {show.date} {show.time}"
            if show.key not in prev:
                notifier.send(f"👀 Watching {theatre.name}",
                              f"{head}\n{len(now)}/{len(seats)} seats bookable right now", link,
                              photo=browser.screenshot())
            elif len(new) >= cfg.unblock_min_seats:
                rows = Counter(r for r, _ in new)
                notifier.send(f"🎟️ Seats unblocked at {theatre.name}",
                              f"{head}\n{len(new)} seats just opened: "
                              + ", ".join(f"{r} ×{n}" for r, n in sorted(rows.items()))
                              + f"\n{len(now)}/{len(seats)} bookable in total", link,
                              photo=browser.screenshot())
                opened.setdefault(show.key, {}).update({s: datetime.now() for s in new})
            # released seats that vanished again soon after: the theatre does release, and it sells fast
            tracked = {s: t for s, t in opened.get(show.key, {}).items() if datetime.now() - t < timedelta(minutes=30)}
            gone = [s for s in tracked if s not in now]
            if len(gone) >= cfg.unblock_min_seats:
                notifier.send(f"⚠️ Released seats went fast at {theatre.name}",
                              f"{head}\n{len(gone)} of the seats opened at "
                              f"{min(tracked[s] for s in gone):%H:%M} are already taken\n"
                              f"{len(now)}/{len(seats)} bookable", link)
                for s in gone:
                    tracked.pop(s)
            opened[show.key] = tracked
            prev[show.key] = now
            lines.append(f"{theatre.name} {show.time}: {len(now)}/{len(seats)} bookable, +{len(new)} new")
        else:
            status["text"] = f"{mode} mode, every {interval}s\n" + "\n".join(lines)
            log.info("%s | %s mode, next in %ds", " | ".join(lines), mode, interval)
            time.sleep(interval + random.uniform(0, 5))


# ---------------------------------------------------------------------------
# new-shows watch (secondary mode)
# ---------------------------------------------------------------------------
def scan_theatre(theatre: Theatre, state: State, notifier: Notifier, browser: BmsBrowser, dates=None):
    """Re-read the venue page: alert on new shows and on price categories that just opened."""
    shows = [s for s in browser.get_showtimes(theatre, dates=dates) if theatre.wants_movie(s.movie)]
    baseline = state.baseline_done(theatre.name)
    new_shows = []
    for s in shows:
        is_new, newly_open = state.upsert_show(s, open_categories(s.attrs))
        if is_new:
            new_shows.append(s)
        elif newly_open:  # a whole price category (e.g. GOLD) held back by the theatre just opened
            notifier.send(f"🎟️ Category opened at {theatre.name}",
                          f"{s.movie} — {s.date} {s.time}\n{', '.join(sorted(newly_open))} now bookable",
                          theatre.url)
    if new_shows and baseline:
        by_movie = {}
        for s in new_shows:
            by_movie.setdefault(s.movie, []).append(f"{s.date} {s.time}")
        for movie, times in by_movie.items():
            notifier.send(f"🎬 New show at {theatre.name}", f"{movie}: {', '.join(times)}", theatre.url)
    elif new_shows:
        log.info("[%s] baseline recorded: %d shows (no notifications on first scan)",
                 theatre.name, len(new_shows))
    state.mark_baseline(theatre.name)


def watch_new_shows(theatres, cfg: Config, state: State, notifier: Notifier, browser: BmsBrowser, dates=None):
    backoff = 1
    while True:
        blocked = False
        for t in theatres:
            try:
                scan_theatre(t, state, notifier, browser, dates)
                blocked = blocked or browser.blocked   # a later date was blocked: partial result
            except BlockedError as e:
                log.error("%s", e)
                blocked = True
            except Exception:  # noqa: BLE001
                log.exception("[%s] scan failed", t.name)
        backoff = min(backoff * 2, 8) if blocked else 1
        delay = cfg.poll_interval_minutes * 60 * backoff + random.uniform(0, 60)
        if blocked:
            notifier.send("BMS monitor paused", f"Site blocked the browser; retrying in {delay/60:.0f} min")
        log.info("next scan in %.0f s", delay)
        time.sleep(delay)
