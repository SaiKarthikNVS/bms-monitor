from __future__ import annotations

import argparse
import logging
import sys
import threading
from contextlib import ExitStack
from dataclasses import replace
from datetime import date, datetime, timedelta

from .config import load_config
from .monitor import show_datetime, watch_new_shows, watch_unblock
from .notify import Notifier
from .scraper import BmsBrowser
from .state import State


def pick(prompt, items, fmt=str):
    if len(items) == 1:
        print(f"{prompt}: {fmt(items[0])}")
        return items[0]
    print(f"\n{prompt}")
    for i, it in enumerate(items, 1):
        print(f"  {i}) {fmt(it)}")
    while True:
        s = input(f"> [1-{len(items)}]: ").strip()
        if s.isdigit() and 1 <= int(s) <= len(items):
            return items[int(s) - 1]


def pick_many(prompt, items, fmt=str):
    if len(items) == 1:
        return items
    print(f"\n{prompt}")
    for i, it in enumerate(items, 1):
        print(f"  {i}) {fmt(it)}")
    while True:
        s = input("> numbers separated by commas, or 'all': ").strip().lower()
        if s == "all":
            return items
        nums = [int(x) for x in s.replace(" ", "").split(",") if x.isdigit()]
        if nums and all(1 <= n <= len(items) for n in nums):
            return [items[n - 1] for n in dict.fromkeys(nums)]


def parse_date(text, today=None):
    """'18 Dec', '18/12', '18-12' or '2026-12-18' -> date; a date without a year that has passed means next year."""
    today = today or date.today()
    text = text.strip()
    if text.isdigit() and 1 <= int(text) <= 31:
        nxt = today.replace(day=1) + timedelta(days=32)
        for y, m in ((today.year, today.month), (nxt.year, nxt.month)):
            try:
                if date(y, m, int(text)) >= today:
                    return date(y, m, int(text))
            except ValueError:
                pass
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        pass
    for fmt in ("%d %b", "%d %B", "%d/%m", "%d-%m"):
        for year in (today.year, today.year + 1):
            try:  # parse with a year: newer Pythons reject day-of-month formats without one
                d = datetime.strptime(f"{text} {year}", f"{fmt} %Y").date()
            except ValueError:
                continue
            if d >= today:
                return d
    return None


def ask_dates(prompt):
    """Typed comma-separated dates; [] for a blank answer."""
    while True:
        parts = [p for p in input(prompt).split(",") if p.strip()]
        dates = [parse_date(p) for p in parts]
        if all(dates):
            return dates
        print("  could not read that; use e.g. 18 Dec, 19 Dec")


def pick_date(theatre):
    days = [date.today() + timedelta(days=i) for i in range(theatre.days_ahead + 1)]
    d = pick(f"Date — {theatre.name}", days + ["Other date…"], lambda x: x if isinstance(x, str) else
             ("Today" if x == date.today() else x.strftime("%A")) + x.strftime(", %d %b"))
    while isinstance(d, str):
        d = (ask_dates("> date (e.g. 18 Dec): ") or [d])[0]
    return d


def _browser(cfg):
    return BmsBrowser(headless=cfg.headless, dump_dir=cfg.dump_dir, channel=cfg.browser_channel,
                      cdp_url=cfg.cdp_url)


def _new_shows(cfg, notifier, theatres, dates):
    # own Playwright + tab: Playwright's sync API cannot be shared across threads
    try:
        with _browser(cfg) as br:
            watch_new_shows(theatres, cfg, State(cfg.state_db), notifier, br, dates)
    except Exception:  # noqa: BLE001
        logging.exception("new-shows watch stopped")


def _ask_new_shows(theatres, default_dates=None):
    """(theatres with the movie filter applied, dates to scan or None for the next days_ahead days)."""
    if default_dates:
        blank = ", ".join(f"{d:%d %b}" for d in default_dates)
    else:
        blank = f"next {max(t.days_ahead for t in theatres) + 1} days"
    dates = ask_dates(f"\nNew shows: dates to scan, e.g. 16 Dec (blank = {blank}): ") or default_dates
    movie = input("New shows: only movies whose title contains, e.g. Dune (blank = config): ").strip()
    theatres = [replace(t, movies=[movie]) if movie else t for t in theatres]
    return theatres, dates


def interactive(cfg, notifier):
    mode = pick("What do you want to watch?", ["Seat unblocking", "New shows at a theatre", "Both"])
    if mode.startswith("New"):
        theatres, dates = _ask_new_shows(cfg.theatres)
        with _browser(cfg) as br:
            watch_new_shows(theatres, cfg, State(cfg.state_db), notifier, br, dates)
        return

    with _browser(cfg) as root, ExitStack() as stack:
        browsers, targets = {}, []   # one tab per (theatre, date): a tab tracks one venue page
        asked = {}                   # theatre name -> (theatre, dates picked), shows found or not
        while True:
            for theatre in pick_many("Theatres", cfg.theatres, lambda t: t.name):
                d = pick_date(theatre)
                asked.setdefault(theatre.name, (theatre, set()))[1].add(d)
                key = (theatre.name, d.isoformat())
                if key not in browsers:
                    browsers[key] = root if not browsers else root.new_tab()
                    if browsers[key] is not root:
                        stack.callback(browsers[key].close_tab)
                print("loading showtimes…")
                shows = browsers[key].get_showtimes(theatre, dates=[d])
                if not shows:
                    print(f"no showtimes at {theatre.name} on {d:%d %b} yet, skipping its seat watch")
                    continue
                movie = pick(f"Movie — {theatre.name}", sorted({s.movie for s in shows}))
                picked = pick_many(f"Showtimes — {theatre.name}", [s for s in shows if s.movie == movie],
                                   lambda s: f"{s.time}  {s.attrs.get('ScreenName', '')}")
                targets += [(theatre, s) for s in picked
                            if not (show_datetime(s) and show_datetime(s) < datetime.now())
                            and all(s.key != o.key for _, o in targets)]
            if input("\nWatch seats for more shows (another date or movie)? [y/N]: ").strip().lower() != "y":
                break
        if not targets:
            sys.exit("nothing to watch (shows already started?)")
        if mode == "Both":
            theatres, dates = _ask_new_shows([t for t, _ in asked.values()],
                                             sorted(set().union(*(ds for _, ds in asked.values()))))
            threading.Thread(target=_new_shows, args=(cfg, notifier, theatres, dates), daemon=True).start()
        print(f"\nWatching {len(targets)} show(s): every {cfg.slow_interval_seconds}s, then every "
              f"{cfg.unblock_interval_seconds}s from {cfg.fast_window_hours}h before showtime. "
              "Ctrl+C or Telegram /stop to stop; /status for a summary.\n")
        try:
            watch_unblock(targets, cfg, notifier, browsers)
        except KeyboardInterrupt:
            print("\nstopped")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bms_monitor", description="BookMyShow seat-unblock / new-show watcher")
    ap.add_argument("-c", "--config", default="config.yaml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("test-notify", help="send a test notification")
    disc = sub.add_parser("discover", help="dump one theatre's raw page data for calibration")
    disc.add_argument("theatre")
    disc.add_argument("--seats", action="store_true", help="also open the first show's seat layout")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config(args.config)
    notifier = Notifier(cfg.notifiers)

    if args.cmd == "test-notify":
        notifier.send("BMS monitor", "Notifications are working ✅")
    elif args.cmd == "discover":
        theatre = next((t for t in cfg.theatres if t.name.lower() == args.theatre.lower()), None) \
            or sys.exit(f"no theatre named {args.theatre!r} in config")
        with _browser(cfg) as br:
            shows = br.get_showtimes(theatre, dump_always=True, dates=[date.today()])
            for s in shows:
                print("  ", s, s.attrs.get("ScreenName", ""))
            if args.seats and shows:
                seats, seat_url = br.get_seat_layout(theatre, shows[0], dump_always=True)
                print("seat layout URL:", seat_url)
                by_row = {}
                for s in seats:
                    by_row.setdefault(s.row, []).append(s)
                for row in sorted(by_row):
                    rs = by_row[row]
                    print(f"  row {row:<3} {sum(s.available for s in rs):>3}/{len(rs):<3} bookable  {rs[0].category or ''}")
    else:
        try:
            interactive(cfg, notifier)
        except KeyboardInterrupt:
            print("\nstopped")


if __name__ == "__main__":
    main()
