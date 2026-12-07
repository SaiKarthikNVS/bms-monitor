from __future__ import annotations

import copy
import json
import logging
import random
import re
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, List, Optional, Tuple

from playwright.sync_api import Page, TimeoutError as PWTimeout, sync_playwright

from . import parsers
from .config import Theatre
from .models import Seat, Show

log = logging.getLogger(__name__)

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class BlockedError(RuntimeError):
    """The site served a Cloudflare 'you have been blocked' page instead of content."""


class BmsBrowser:
    """One browser, one tab.

    Cloudflare lets the first full page load through and blocks later ones, so after the
    venue page is open everything else happens inside that page: click the showtime, pick a
    quantity, read the layout, go back, repeat. No new tabs, no new document requests.
    """

    def __init__(self, headless: bool = False, dump_dir: Optional[str] = None,
                 channel: Optional[str] = "chrome", cdp_url: Optional[str] = None):
        self.headless = headless
        self.channel = channel
        self.cdp_url = cdp_url
        self.dump_dir = Path(dump_dir) if dump_dir else None
        self.blocked = False
        self.venue_page_url: Optional[str] = None   # the venue page as the site finally served it

    # --- lifecycle ------------------------------------------------------
    def __enter__(self):
        self._pw = sync_playwright().start()
        if self.cdp_url:
            # A Chrome the user started themselves (start-chrome.sh). Browsers launched by
            # Playwright are flagged by Cloudflare and get 403s on the seat API; this one is not.
            try:
                self._browser = self._pw.chromium.connect_over_cdp(self.cdp_url)
            except Exception as e:  # noqa: BLE001
                raise SystemExit(f"could not attach to Chrome at {self.cdp_url} ({str(e).splitlines()[0]}). "
                                 "Start it with ./start-chrome.sh — if it is already running from an "
                                 "earlier watch, quit it (Cmd+Q) and start it again.") from None
            self._ctx = self._browser.contexts[0]
        else:
            try:
                self._browser = self._pw.chromium.launch(headless=self.headless, channel=self.channel)
            except Exception as e:  # noqa: BLE001  (e.g. Chrome not installed)
                log.warning("could not launch channel %r (%s); using bundled Chromium", self.channel, e)
                self._browser = self._pw.chromium.launch(headless=self.headless)
            self._ctx = self._browser.new_context(
                user_agent=UA, locale="en-IN", timezone_id="Asia/Kolkata",
                viewport={"width": 1366, "height": 900},
            )
        self.page: Page = self._ctx.new_page()
        return self

    def new_tab(self) -> "BmsBrowser":
        """Another tab on the same connection (one Playwright per process); close it with close_tab()."""
        tab = copy.copy(self)
        tab.page = self._ctx.new_page()
        tab.blocked, tab.venue_page_url = False, None
        return tab

    def close_tab(self):
        try:
            self.page.close()
        except Exception:  # noqa: BLE001
            pass

    def __exit__(self, *exc):
        # attached to the user's Chrome: close only our tab, leave their browser alone
        closers = (self.page.close, self._pw.stop) if self.cdp_url else \
                  (self._ctx.close, self._browser.close, self._pw.stop)
        for closer in closers:
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass

    # --- network capture -----------------------------------------------
    @contextmanager
    def _capture_json(self, page: Page, sink: List[Any]):
        self.net: List[dict] = []   # every xhr/fetch/document with its status, for the dumps

        def on_response(resp):
            try:
                if resp.request.resource_type not in ("xhr", "fetch", "document"):
                    return
                self.net.append({"status": resp.status, "type": resp.request.resource_type,
                                 "url": resp.url[:300]})
                if resp.status >= 400:
                    log.warning("HTTP %s %s", resp.status, resp.url[:160])
                body = resp.text()
                if not body or body[0] not in "{[" or len(body) > 5_000_000:
                    return
                sink.append({"url": resp.url, "data": json.loads(body)})
            except Exception:  # noqa: BLE001
                pass
        page.on("response", on_response)
        try:
            yield
        finally:
            page.remove_listener("response", on_response)

    # --- helpers --------------------------------------------------------
    @staticmethod
    def _settle(page: Page, ms: int = 2500):
        try:
            page.wait_for_load_state("networkidle", timeout=15_000)
        except PWTimeout:
            pass
        page.wait_for_timeout(ms)

    def _check_blocked(self, page: Page, blobs: List[Any]):
        title = (page.title() or "").lower()
        if "attention required" in title or "access denied" in title:
            self.blocked = True
            self._dump("blocked", page, blobs)
            raise BlockedError(f"Cloudflare blocked {page.url} — the site is refusing this browser.")

    @staticmethod
    def _dismiss_popups(page: Page):
        # CALIBRATE: cookie / city / T&C dialogs. Harmless if nothing matches.
        for pat in (r"^accept$", r"^i agree$", r"^agree$", r"^ok$", r"^got it$", r"^close$"):
            try:
                btn = page.get_by_role("button", name=re.compile(pat, re.I)).first
                if btn.is_visible(timeout=800):
                    btn.click(timeout=2000)
                    page.wait_for_timeout(500)
            except Exception:  # noqa: BLE001
                pass
        try:
            page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass

    def _dump(self, tag: str, page: Page, blobs: List[Any], extra: Optional[dict] = None):
        if not self.dump_dir:
            return
        d = self.dump_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^A-Za-z0-9]+', '_', tag)[:60]}"
        d.mkdir(parents=True, exist_ok=True)
        try:
            (d / "page.html").write_text(page.content())
            page.screenshot(path=str(d / "page.png"), full_page=True)
        except Exception as e:  # noqa: BLE001
            log.debug("dump page failed: %s", e)
        (d / "responses.json").write_text(json.dumps(blobs, indent=1, default=str)[:20_000_000])
        (d / "network.json").write_text(json.dumps(getattr(self, "net", []), indent=1))
        if extra:
            (d / "parsed.json").write_text(json.dumps(extra, indent=1, default=str))
        log.warning("dumped raw data for calibration -> %s", d)
        return d

    # --- showtimes ------------------------------------------------------
    @staticmethod
    def _date_urls(theatre: Theatre, dates: Optional[List[date]] = None):
        dates = dates or [date.today() + timedelta(days=i) for i in range(theatre.days_ahead + 1)]
        for d in dates:
            yield d, f"{theatre.url}/{d.strftime('%Y%m%d')}"

    def get_showtimes(self, theatre: Theatre, dump_always: bool = False,
                      dates: Optional[List[date]] = None) -> List[Show]:
        shows: List[Show] = []
        page = self.page
        for i, (d, url) in enumerate(self._date_urls(theatre, dates)):
            blobs: List[Any] = []
            with self._capture_json(page, blobs):
                if i:  # browse at human pace between dates
                    page.wait_for_timeout(random.uniform(8_000, 15_000))
                log.info("[%s] loading %s", theatre.name, url)
                page.goto(url, wait_until="domcontentloaded", timeout=60_000, referer=theatre.url)
                self._settle(page)
                try:
                    self._check_blocked(page, blobs)
                except BlockedError:
                    if not shows:
                        raise
                    log.warning("[%s] blocked on %s; keeping the %d shows already found",
                                theatre.name, d, len(shows))
                    break
                self._dismiss_popups(page)
                self._settle(page, 1000)
            self.venue_page_url = page.url
            # the page is server-rendered: the full showtime list (the DOM is virtualised and
            # incomplete) sits in window.__INITIAL_STATE__
            blobs.append({"url": "__INITIAL_STATE__", "data": page.evaluate(
                "() => (window.__INITIAL_STATE__ || {}).venueShowtimesFunctionalApi || {}")})

            items = parsers.showtimes_from_json([b["data"] for b in blobs])
            src = "json"
            if not items:
                items = page.evaluate(parsers.SHOWTIMES_DOM_JS)
                src = "dom"
            items = parsers.dedupe_showtimes(items)
            # a date with no shows yet redirects to another date: drop shows that are not on `d`
            ymd = d.strftime("%Y%m%d")
            items = [it for it in items if (it.get("attrs") or {}).get("ShowDateTime", ymd).startswith(ymd)]
            log.info("[%s] %s: %d showtimes via %s", theatre.name, d, len(items), src)
            if not items or dump_always:
                self._dump(f"showtimes-{theatre.name}-{d}", page, blobs, {"parsed": items})

            for it in items:
                href = it.get("href")
                if href and href.startswith("/"):
                    href = "https://in.bookmyshow.com" + href
                shows.append(Show(theatre=theatre.name, movie=it["movie"], date=d.isoformat(),
                                  time=it["time"], href=href, attrs=it.get("attrs") or {}))
        return shows

    # --- seat layout ----------------------------------------------------
    @staticmethod
    def _click_showtime(page: Page, show: Show) -> bool:
        """Find the showtime button for `show` on the venue page and click it."""
        # CALIBRATE: BMS renders <div role="button" aria-label="Book 07:30 PM"> under the movie row.
        js = r"""
        ([movie, time]) => {
          const timeRe = /^\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*$/i;
          const norm = s => s.replace(/\s+/g,' ').trim().toUpperCase().replace(/^0/, '');
          const target = norm(time);
          for (const el of document.querySelectorAll('a, button, [role="button"], div, span, li, p')) {
            if (el.children.length > 3) continue;
            const txt = (el.textContent || '').trim();
            if (!timeRe.test(txt) || norm(txt) !== target) continue;
            let node = el, ok = false;
            for (let i = 0; i < 10 && node; i++) {
              node = node.parentElement; if (!node) break;
              if ((node.textContent || '').toLowerCase().includes(movie.toLowerCase())) { ok = true; break; }
            }
            if (!ok) continue;
            const clickable = el.closest('a, button, [role="button"], [onclick]') || el;
            clickable.scrollIntoView({block: 'center'});
            clickable.click();
            return true;
          }
          return false;
        }
        """
        return bool(page.evaluate(js, [show.movie, show.time]))

    @staticmethod
    def _select_quantity(page: Page, qty: int):
        # CALIBRATE: "How many seats?" dialog -> pick a number -> "Select Seats".
        try:
            num = page.get_by_text(str(qty), exact=True).filter(visible=True).first
            if num.is_visible(timeout=4000):
                num.click(timeout=3000)
                page.wait_for_timeout(500)
        except Exception:  # noqa: BLE001
            pass
        try:
            btn = page.get_by_role("button", name=re.compile(r"select seats|proceed|continue", re.I)).first
            if btn.is_visible(timeout=3000):
                btn.click(timeout=3000)
        except Exception:  # noqa: BLE001
            pass

    def _back_to_venue(self, page: Page, theatre: Theatre, show: Show, blobs: List[Any]):
        """Return to the venue page for the show's date, preferring in-page history over a new load."""
        if self.venue_page_url and page.url == self.venue_page_url:
            return
        if self.venue_page_url:
            try:
                page.go_back(wait_until="domcontentloaded", timeout=30_000)
                self._settle(page, 1000)
            except Exception as e:  # noqa: BLE001
                log.debug("go_back failed: %s", e)
        if page.url != self.venue_page_url:
            url = f"{theatre.url}/{show.date.replace('-', '')}"
            log.info("history did not return to the venue page, loading %s", url)
            page.goto(url, wait_until="domcontentloaded", timeout=60_000, referer=theatre.url)
            self._settle(page)
            self._check_blocked(page, blobs)
            self.venue_page_url = page.url

    def get_seat_layout(self, theatre: Theatre, show: Show, dump_always: bool = False
                        ) -> Tuple[List[Seat], Optional[str]]:
        """Open the show's seat layout from the venue page. Returns (seats, layout url)."""
        page = self.page
        blobs: List[Any] = []
        with self._capture_json(page, blobs):
            # the seat page lists the same movie's other showtimes as pills (id = SessionId):
            # switching to another watched show is one click, no back-navigation
            sess = show.attrs.get("SessionId")
            pill = page.locator(f'[role="button"][id="{sess}"]') if sess and "seat-layout" in page.url else None
            if pill is not None and pill.count() and pill.first.get_attribute("aria-pressed") != "true":
                pill.first.click()
            else:
                self._back_to_venue(page, theatre, show, blobs)
                self._dismiss_popups(page)
                if not self._click_showtime(page, show):
                    log.warning("could not find showtime button for %s", show)
                    self._dump(f"noshow-{show.key}", page, blobs)
                    return [], None
            self._settle(page, 1500)
            self._check_blocked(page, blobs)
            self._dismiss_popups(page)
            self._select_quantity(page, theatre.ticket_quantity)
            try:  # CALIBRATE: BMS shows this loader until the seat API answers
                page.get_by_text("while we load the seats").wait_for(state="hidden", timeout=25_000)
            except PWTimeout:
                log.warning("seat loader still showing after 25s")
            self._settle(page, 2000)
            self._dismiss_popups(page)
            self._select_quantity(page, theatre.ticket_quantity)   # the quantity dialog may come after the loader
            self._settle(page, 1500)
            # CALIBRATE: the canvas clips wide layouts; zoom out so every seat is drawn
            for _ in range(2):
                try:
                    page.locator('use[href*="icon-zoom-out"]').first.locator("xpath=../..").click(timeout=2000)
                    page.wait_for_timeout(400)
                except Exception:  # noqa: BLE001
                    break
            log.debug("after click: %s", page.url)

        seats, src = self._parse_seats(page, blobs)
        log.info("seat layout for %s: %d seats via %s (%d bookable)", show, len(seats), src,
                 sum(s.available for s in seats))
        if not seats or dump_always:
            self._dump(f"seats-{show.key}", page, blobs, {"seats": [s.__dict__ for s in seats]})
        return seats, (page.url if seats else None)

    def screenshot(self) -> Optional[bytes]:
        try:
            return self.page.screenshot()
        except Exception as e:  # noqa: BLE001
            log.debug("screenshot failed: %s", e)
            return None

    @staticmethod
    def _parse_seats(page: Page, blobs: List[Any]) -> Tuple[List[Seat], str]:
        seats = parsers.seats_from_json([b["data"] for b in blobs])
        if seats:
            return seats, "json"
        seats = parsers.seats_from_dom_result(page.evaluate(parsers.SEATS_DOM_JS))
        if seats:
            return seats, "dom"
        return parsers.seats_from_canvas_result(page.evaluate(parsers.SEATS_CANVAS_JS)), "canvas"
