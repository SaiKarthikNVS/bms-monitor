"""Offline check of parsing + alert logic with a stub browser.  Run: python tests/selfcheck.py"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bms_monitor import monitor, parsers  # noqa: E402
from bms_monitor.config import load_config  # noqa: E402
from bms_monitor.models import Seat, Show  # noqa: E402
from bms_monitor.state import State  # noqa: E402

HERE = os.path.dirname(__file__)

# --- parsers: real __INITIAL_STATE__ shape from a BMS venue page --------------------------
state_blob = {"queries": {"getShowtimesByVenue-PRHN-20261115": {"data": {"showDetailsTransformed": {"Event": [
    {"EventTitle": "Ramayana", "ChildEvents": [{"EventName": "Ramayana (U)", "EventCode": "ET00493076", "ShowTimes": [
        {"ShowDateTime": "202611151930", "ShowTime": "07:30 PM", "SessionId": "258813", "ScreenName": "SCREEN 6",
         "Categories": [{"PriceDesc": "GOLD", "AvailStatus": "1"}, {"PriceDesc": "RECLINER", "AvailStatus": "0"}]},
        {"ShowTime": "22:55", "SessionId": "258824", "Categories": []}]}]}],
    "TimeFilters": [{"name": "Morning", "time": "12:00 AM"}]}}}}}
st = parsers.showtimes_from_json([state_blob])
assert [(s["movie"], s["time"]) for s in st] == [("Ramayana", "07:30 PM"), ("Ramayana", "10:55 PM")], st
assert st[0]["attrs"]["SessionId"] == "258813"
assert Show("Prasads", "Ramayana", "2026-11-15", "07:30 PM", attrs=st[0]["attrs"]).layout_url(
    "https://in.bookmyshow.com/cinemas/HYD/prasads-multiplex-hyderabad/buytickets/PRHN") \
    == "https://in.bookmyshow.com/movies/hyd/seat-layout/ET00493076/PRHN/258813/20261115"
assert parsers.open_categories(st[0]["attrs"]) == {"GOLD"}
assert parsers.open_categories(st[1]["attrs"]) == set()

seats = parsers.seats_from_json([{"Areas": [{"AreaDesc": "Prime", "Rows": [{"RowName": "J", "Seats": [
    {"SeatNumber": "1", "Status": "1"}, {"SeatNumber": "2", "Status": "0"}]}]}]}])
assert [(s.row, s.available, s.category) for s in seats] == [("J", True, "Prime"), ("J", False, "Prime")]
cv = parsers.seats_from_canvas_result({"seatSize": 46, "seats": [
    {"band": 0, "col": 5, "status": "unavailable"}, {"band": 1, "col": 5, "status": "available"}]})
assert [(s.row, s.number, s.available) for s in cv] == [("band1", "5", False), ("band2", "5", True)]
assert parsers.seats_from_canvas_result(None) == []
# the real canvas detector is exercised by tests/canvas_check.py against a saved screenshot

# --- config -------------------------------------------------------------------------------
cfg = load_config(os.path.join(HERE, "..", "config.example.yaml"))
t = cfg.theatres[0]
assert t.url == "https://in.bookmyshow.com/cinemas/HYD/prasads-multiplex-hyderabad/buytickets/PRHN"

# --- two-speed polling --------------------------------------------------------------------
now = datetime(2026, 11, 16, 9, 0)
assert monitor.poll_interval(cfg, [now + timedelta(hours=6)], now) == (cfg.slow_interval_seconds, "slow")
assert monitor.poll_interval(cfg, [now + timedelta(hours=6), now + timedelta(hours=3)], now) == (cfg.unblock_interval_seconds, "fast")
assert monitor.poll_interval(cfg, [None], now)[1] == "fast"

# --- unblock diff -------------------------------------------------------------------------
blocked = [Seat("band1", str(i), "unavailable") for i in range(1, 11)] + [Seat("A", "1", "available")]
released = [Seat("band1", str(i), "available" if i <= 5 else "unavailable") for i in range(1, 11)] + [Seat("A", "1", "unavailable")]
now_s, new = monitor.newly_available(None, blocked)
assert now_s == {("A", "1")} and new == set()
now2, new2 = monitor.newly_available(now_s, released)
assert new2 == {("band1", str(i)) for i in range(1, 6)} and ("A", "1") not in now2

# --- watch loop with a stub browser --------------------------------------------------------
sent = []
class N:
    def send(self, title, msg, url=None, photo=None): sent.append((title, photo))
    def start_commands(self, fn): self.fn = fn; return None

class FakeBrowser:
    blocked = False
    def __init__(self, rounds): self.rounds = {k: list(v) for k, v in rounds.items()}; self.calls = []
    def get_seat_layout(self, th, show, dump_always=False):
        self.calls.append(show.time)
        if not self.rounds[show.key]: raise KeyboardInterrupt   # end of script
        return self.rounds[show.key].pop(0), "https://bms/seat"
    def screenshot(self): return b"png"

t2 = cfg.theatres[1]
s1 = Show(t.name, "Avatar 3", "2099-01-01", "07:30 PM")
s2 = Show(t2.name, "Avatar 3", "2099-01-01", "10:45 PM")     # second theatre, its own tab
cfg.unblock_min_seats = 4
# s1: blocked, blocked, released, released, taken again (-> "went fast"); s2: stays blocked
br1 = FakeBrowser({s1.key: [blocked, blocked, released, released, blocked]})
br2 = FakeBrowser({s2.key: [blocked] * 5})
n = N()
with mock.patch("bms_monitor.monitor.time.sleep"):
    try:
        monitor.watch_unblock([(t, s1), (t2, s2)], cfg, n, {(t.name, s1.date): br1, (t2.name, s2.date): br2})
    except KeyboardInterrupt:
        pass
assert [x[0] for x in sent] == ["👀 Watching Prasads Multiplex", "👀 Watching Allu Cinemas",
                                "🎟️ Seats unblocked at Prasads Multiplex",
                                "⚠️ Released seats went fast at Prasads Multiplex"], sent
assert sent[2][1] == b"png" and sent[3][1] is None          # photo on unblock, none on "went fast"
assert br1.calls == ["07:30 PM"] * 6 and br2.calls == ["10:45 PM"] * 5   # each tab only its own theatre (6th call ends the script)
assert "slow mode" in n.fn() and "Allu Cinemas 10:45 PM" in n.fn()

# --- new-shows scan -----------------------------------------------------------------------
class ShowBrowser:
    blocked = False
    def __init__(self): self.shows = []
    def get_showtimes(self, th, dump_always=False, dates=None): return list(self.shows)

sent.clear(); db = State(os.path.join(tempfile.mkdtemp(), "s.db")); sb = ShowBrowser()
cats = lambda **c: {"categories": json.dumps(c)}  # noqa: E731
x1 = Show(t.name, "Avatar 3", "2099-01-01", "07:30 PM", attrs=cats(EXECUTIVE="1", GOLD="0"))
sb.shows = [x1]; monitor.scan_theatre(t, db, N(), sb); assert sent == [], sent          # silent baseline
x1.attrs = cats(EXECUTIVE="1", GOLD="2"); sb.shows = [x1, Show(t.name, "Avatar 3", "2099-01-01", "10:45 PM")]
monitor.scan_theatre(t, db, N(), sb)
assert [x[0] for x in sent] == ["🎟️ Category opened at Prasads Multiplex", "🎬 New show at Prasads Multiplex"], sent
sent.clear(); monitor.scan_theatre(t, db, N(), sb); assert sent == []
print("SELFCHECK_OK")

# --- typed dates in the menu ----------------------------------------------------------------
from datetime import date  # noqa: E402
from bms_monitor.__main__ import parse_date  # noqa: E402
t = date(2026, 12, 5)
assert parse_date("18 Dec", t) == date(2026, 12, 18)
assert parse_date("18/12", t) == parse_date("18-12", t) == parse_date("2026-12-18", t) == date(2026, 12, 18)
assert parse_date("2 Jan", t) == date(2027, 1, 2)      # passed this year -> next year
assert parse_date("5 dec", t) == t and parse_date("tomorrow", t) is None
assert parse_date("29 Feb", date(2027, 3, 1)) == date(2028, 2, 29)
print("date parsing OK")

# --- a date with no shows redirects elsewhere: those shows must not be stamped with our date ----
from bms_monitor.scraper import BmsBrowser  # noqa: E402
fb = BmsBrowser.__new__(BmsBrowser); fb.dump_dir = None
pg = mock.MagicMock(); pg.url = "x"; pg.title.return_value = "BMS"
pg.evaluate.return_value = {"queries": {"q": {"data": {"showDetailsTransformed": {"Event": [
    {"EventTitle": "Dune", "ChildEvents": [{"EventCode": "E", "ShowTimes": [
        {"ShowDateTime": "202612061930", "ShowTime": "07:30 PM", "SessionId": "1"}]}]}]}}}}}
fb.page = pg
from bms_monitor.config import Theatre  # noqa: E402
assert fb.get_showtimes(Theatre("Allu", "u"), dates=[date(2026, 12, 16)]) == []
assert len(fb.get_showtimes(Theatre("Allu", "u"), dates=[date(2026, 12, 6)])) == 1
print("date guard OK")
assert parse_date("16", t) == date(2026, 12, 16) and parse_date("3", t) == date(2027, 1, 3)
assert parse_date("31", date(2026, 2, 5)) == date(2026, 3, 31) and parse_date("40", t) is None
print("bare day OK")
