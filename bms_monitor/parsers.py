"""
Heuristic extraction of showtimes and seat layouts.

BookMyShow has no public API and changes its markup; nothing here depends on a
single CSS class. Two strategies run for each page:

  1. JSON blobs captured from the network (XHR/fetch responses) are walked
     generically looking for show-like / seat-like objects.
  2. The rendered DOM is scanned for time-like text / seat-like elements.

If both come back empty the scraper dumps the raw page + JSON so the heuristics
below can be tuned.  Everything marked CALIBRATE is the likely place to adjust.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional

from .models import Seat

TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*$", re.I)
ISO_TIME_RE = re.compile(r"T(\d{2}):(\d{2})")
HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")

# CALIBRATE: key names that identify show / seat objects inside JSON responses.
SHOW_TIME_KEYS = {"showtime", "show_time", "sessiontime", "session_time", "showdatetime",
                  "show_date_time", "starttime", "start_time", "time", "showtimedisplay"}
SHOW_NAME_KEYS = {"eventtitle", "event_title", "eventname", "event_name", "movietitle",
                  "movie_title", "title", "name", "movie"}
SEAT_NUM_KEYS = {"seatnumber", "seat_number", "seatno", "seat_no", "seatnum", "number"}
SEAT_ROW_KEYS = {"rowname", "row_name", "row", "rowlabel", "row_label"}
SEAT_STATUS_KEYS = {"status", "seatstatus", "seat_status", "availability", "isavailable",
                    "is_available", "available", "state"}
SEAT_CAT_KEYS = {"category", "categoryname", "category_name", "areaname", "area_name",
                 "section", "pricecategory", "areadesc"}
# CALIBRATE: how raw status values map onto available / unavailable.
AVAILABLE_VALUES = {"1", "a", "available", "true", "open", "vacant", "y"}
UNAVAILABLE_VALUES = {"0", "2", "3", "s", "b", "sold", "booked", "blocked", "false",
                      "unavailable", "occupied", "n", "x", "held"}
# values under these keys are inherited by nested objects (title -> showtimes, row -> seats)
CTX_KEYS = SHOW_NAME_KEYS | SEAT_ROW_KEYS | SEAT_CAT_KEYS | {"eventcode"}


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------
def _norm_time(v: Any) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    m = TIME_RE.match(s)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)} {m.group(3).upper()}"
    m = ISO_TIME_RE.search(s) or HHMM_RE.match(s)
    if m:
        h, mi = int(m.group(1)), m.group(2)
        if h > 23:
            return None
        ampm = "AM" if h < 12 else "PM"
        h12 = h % 12 or 12
        return f"{h12:02d}:{mi} {ampm}"
    return None


def _walk(obj: Any, inherited: Dict[str, Any]) -> Iterable[tuple]:
    """Yield (dict, inherited-context) for every dict in a JSON tree.

    `inherited` carries name-like values from ancestors so a showtime nested
    under a movie object can still be labelled with the movie title.
    """
    if isinstance(obj, dict):
        ctx = dict(inherited)
        for k, v in obj.items():
            if isinstance(v, (str, int)) and k.lower() in CTX_KEYS and str(v).strip():
                ctx[k.lower()] = str(v).strip()
            elif isinstance(v, dict):
                # e.g. {"Event": {"EventTitle": ...}, "Venues": [...]} — a title held in a
                # sibling object should still label showtimes nested under "Venues".
                for k2, v2 in v.items():
                    if isinstance(v2, (str, int)) and k2.lower() in CTX_KEYS and str(v2).strip():
                        ctx.setdefault(k2.lower(), str(v2).strip())
        yield obj, ctx
        for v in obj.values():
            yield from _walk(v, ctx)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, inherited)


def _first(d: Dict[str, Any], keys: set) -> Optional[Any]:
    for k, v in d.items():
        if k.lower() in keys and v not in (None, ""):
            return v
    return None


# ---------------------------------------------------------------------------
# showtimes
# ---------------------------------------------------------------------------
SESSION_KEYS = {"sessionid", "session_id", "showid", "show_id"}


def showtimes_from_json(blobs: List[Any]) -> List[Dict[str, Any]]:
    # objects with a session id are real shows; without that signal fall back to anything time-like
    # (the venue page also carries "Morning 12:00 AM"-style time *filters* that look like shows)
    return _showtimes(blobs, require_session=True) or _showtimes(blobs, require_session=False)


def _showtimes(blobs: List[Any], require_session: bool) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for blob in blobs:
        for d, ctx in _walk(blob, {}):
            if require_session and not any(k.lower() in SESSION_KEYS for k in d):
                continue
            # several keys may look like a time (BMS: ShowDateTime="202611151510", ShowTime="03:10 PM")
            t = next((nt for k, v in d.items() if k.lower() in SHOW_TIME_KEYS
                      for nt in [_norm_time(v)] if nt), None)
            if not t:
                continue
            name = _first(d, SHOW_NAME_KEYS)
            if not isinstance(name, str) or TIME_RE.match(name):
                name = next((ctx[k] for k in ("eventtitle", "event_title", "eventname",
                                              "event_name", "movietitle", "movie_title",
                                              "title", "name", "movie") if k in ctx), None)
            if not name:
                continue
            key = (name, t)
            if key in seen:
                continue
            seen.add(key)
            attrs = {k: str(v) for k, v in d.items() if isinstance(v, (str, int)) and len(str(v)) < 80}
            if "eventcode" in ctx:  # BMS: on the parent ChildEvent; needed for the seat-layout URL
                attrs.setdefault("EventCode", ctx["eventcode"])
            cats = d.get("Categories")
            if isinstance(cats, list):  # BMS: [{"PriceDesc": "GOLD", "AvailStatus": "1", ...}]
                attrs["categories"] = json.dumps(
                    {c.get("PriceDesc", "").strip(): str(c.get("AvailStatus", ""))
                     for c in cats if isinstance(c, dict)})
            out.append({"movie": name.strip(), "time": t, "href": None, "attrs": attrs})
    return out


# shortcut: codes seen so far are 1/2/3 (green/yellow buttons); anything else or a missing
# category is treated as not bookable. Revisit once a sold-out/blocked category has been observed.
OPEN_STATUS = {"1", "2", "3"}


def open_categories(attrs: Dict[str, str]) -> set:
    cats = json.loads(attrs.get("categories", "{}"))
    return {name for name, status in cats.items() if status in OPEN_STATUS}


SHOWTIMES_DOM_JS = r"""
() => {
  const timeRe = /^\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*$/i;
  const out = [];
  const seen = new Set();
  for (const el of document.querySelectorAll('a, button, div, span, li, p')) {
    if (el.children.length > 3) continue;
    const txt = (el.textContent || '').trim();
    if (!timeRe.test(txt)) continue;
    const clickable = el.closest('a, button, [role="button"], [onclick]') || el;
    if (seen.has(clickable)) continue;
    seen.add(clickable);

    // CALIBRATE: locate the movie title for this showtime by walking up the tree.
    let movie = null, node = clickable;
    for (let i = 0; i < 10 && node; i++) {
      node = node.parentElement;
      if (!node) break;
      const a = node.querySelector('a[href*="/movies/"], a[href*="/events/"], a[href*="/plays/"]');
      if (a && a.textContent.trim()) { movie = a.textContent.trim(); break; }
      const h = node.querySelector('h1, h2, h3, h4');
      if (h && h.textContent.trim() && !timeRe.test(h.textContent)) { movie = h.textContent.trim(); break; }
    }
    const attrs = {};
    for (const a of clickable.attributes) if (a.name.startsWith('data-')) attrs[a.name] = a.value;
    out.push({ movie, time: txt.replace(/\s+/g, ' ').toUpperCase(),
               href: clickable.getAttribute('href'), attrs });
  }
  return out;
}
"""


def dedupe_showtimes(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen, out = set(), []
    for it in items:
        if not it.get("movie"):
            continue
        t = _norm_time(it["time"])
        if not t:
            continue
        it["time"] = t
        k = (it["movie"].lower(), t)
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


# ---------------------------------------------------------------------------
# seats
# ---------------------------------------------------------------------------
def _map_status(v: Any) -> str:
    if isinstance(v, bool):
        return "available" if v else "unavailable"
    s = str(v).strip().lower()
    if s in AVAILABLE_VALUES:
        return "available"
    if s in UNAVAILABLE_VALUES:
        return "unavailable"
    return "unknown"


def seats_from_json(blobs: List[Any]) -> List[Seat]:
    out = []
    for blob in blobs:
        for d, ctx in _walk(blob, {}):
            num = _first(d, SEAT_NUM_KEYS)
            status = _first(d, SEAT_STATUS_KEYS)
            if num is None or status is None:
                continue
            row = _first(d, SEAT_ROW_KEYS) or next(
                (ctx[k] for k in ctx if k in SEAT_ROW_KEYS), None)
            if row is None:
                m = re.match(r"^([A-Za-z]{1,2})\s*-?\s*(\d{1,3})$", str(num))
                if not m:
                    continue
                row, num = m.group(1), m.group(2)
            cat = _first(d, SEAT_CAT_KEYS) or next(
                (ctx[k] for k in ctx if k in SEAT_CAT_KEYS), None)
            out.append(Seat(row=str(row).upper(), number=str(num),
                            status=_map_status(status),
                            category=str(cat) if cat else None))
    return out


SEATS_DOM_JS = r"""
() => {
  const out = [];
  const seatRe = /\b([A-Z]{1,2})\s*[-–: ]?\s*(\d{1,3})\b/;
  // CALIBRATE: candidate seat elements.
  const cands = document.querySelectorAll(
    '[data-seat], [data-seat-id], [data-row], [aria-label*="seat" i], [class*="seat" i]');
  for (const el of cands) {
    if (el.children.length > 2) continue;
    const label = el.getAttribute('aria-label') || el.getAttribute('data-seat') ||
                  el.getAttribute('data-seat-id') || el.getAttribute('title') || '';
    let row = el.getAttribute('data-row');
    let num = el.getAttribute('data-seat-number') || el.getAttribute('data-number');
    const m = label.toUpperCase().match(seatRe);
    if ((!row || !num) && m) { row = row || m[1]; num = num || m[2]; }
    if (!num) {
      const t = (el.textContent || '').trim();
      if (/^\d{1,3}$/.test(t)) num = t;
    }
    if (!row) {
      const rowEl = el.closest('[data-row]');
      if (rowEl) row = rowEl.getAttribute('data-row');
    }
    if (!row || !num) continue;

    const cls = (typeof el.className === 'string' ? el.className : '').toLowerCase();
    const aria = (el.getAttribute('aria-disabled') || '').toLowerCase();
    let status = 'unknown';
    if (/sold|booked|occupied|unavailable|blocked|disabled|taken/.test(cls) || aria === 'true' || el.disabled)
      status = 'unavailable';
    else if (/selected/.test(cls)) status = 'selected';
    else if (/available|vacant|free|open/.test(cls)) status = 'available';

    // CALIBRATE: category = nearest preceding heading that mentions a price.
    let category = null, anc = el;
    for (let i = 0; i < 10 && anc && !category; i++) {
      anc = anc.parentElement; if (!anc) break;
      let prev = anc.previousElementSibling, hops = 0;
      while (prev && hops < 3) {
        const t = (prev.textContent || '').trim();
        if (/₹|Rs\.?\s*\d/.test(t) && t.length < 120) { category = t.replace(/\s+/g, ' '); break; }
        prev = prev.previousElementSibling; hops++;
      }
    }
    out.push({ row: row.toUpperCase(), number: String(num), status, category });
  }
  return out;
}
"""


# BMS draws the seat map on a <canvas> (seat data arrives encrypted), so count seats by colour:
# grey filled square = sold/blocked, green-bordered square = available, yellow border = bestseller.
# Runs on the largest canvas in the page (or on the canvas passed in, for tests).
SEATS_CANVAS_JS = r"""
(canvas) => {
  const c = canvas || [...document.querySelectorAll('canvas')].sort((a, b) => b.width * b.height - a.width * a.height)[0];
  if (!c) return null;
  const W = c.width, H = c.height, img = c.getContext('2d').getImageData(0, 0, W, H).data;
  const cls = new Uint8Array(W * H);          // 1 grey fill, 2 green, 3 yellow
  for (let i = 0; i < W * H; i++) {
    const r = img[4*i], g = img[4*i+1], b = img[4*i+2];
    if (img[4*i+3] < 200) continue;
    if (Math.abs(r - g) < 8 && Math.abs(g - b) < 8 && r >= 200 && r <= 245) cls[i] = 1;
    else if (g > 110 && g - r > 50 && g - b > 50) cls[i] = 2;
    else if (r > 200 && g > 140 && b < 110) cls[i] = 3;
  }
  const seen = new Uint8Array(W * H), stack = new Int32Array(W * H), comps = [];
  for (let i = 0; i < W * H; i++) {
    if (!cls[i] || seen[i]) continue;
    const k = cls[i]; let sp = 0, n = 0, minx = W, maxx = 0, miny = H, maxy = 0;
    stack[sp++] = i; seen[i] = 1;
    while (sp) {
      const p = stack[--sp], x = p % W, y = (p / W) | 0; n++;
      if (x < minx) minx = x; if (x > maxx) maxx = x; if (y < miny) miny = y; if (y > maxy) maxy = y;
      if (x > 0     && cls[p-1] === k && !seen[p-1]) { seen[p-1] = 1; stack[sp++] = p-1; }
      if (x < W-1   && cls[p+1] === k && !seen[p+1]) { seen[p+1] = 1; stack[sp++] = p+1; }
      if (y > 0     && cls[p-W] === k && !seen[p-W]) { seen[p-W] = 1; stack[sp++] = p-W; }
      if (y < H-1   && cls[p+W] === k && !seen[p+W]) { seen[p+W] = 1; stack[sp++] = p+W; }
    }
    comps.push({ k, n, w: maxx - minx + 1, h: maxy - miny + 1, cx: (minx + maxx) / 2, cy: (miny + maxy) / 2 });
  }
  // seat candidates: near-square; grey ones solid, green/yellow ones hollow rings (digits inside are separate blobs)
  const cand = comps.filter(c => c.w >= 10 && Math.abs(c.w - c.h) <= 0.25 * c.w &&
                                 (c.k === 1 ? c.n > 0.5 * c.w * c.h : c.n < 0.6 * c.w * c.h));
  if (cand.length < 4) return { seatSize: 0, seats: [] };
  const ws = cand.map(c => c.w).sort((a, b) => a - b), S = ws[ws.length >> 1];
  const seats = cand.filter(c => c.w > 0.7 * S && c.w < 1.3 * S && c.h > 0.7 * S && c.h < 1.3 * S)
                    .sort((a, b) => a.cy - b.cy || a.cx - b.cx);
  let band = 0;
  for (let i = 0; i < seats.length; i++) {
    if (i && seats[i].cy - seats[i-1].cy > 0.5 * S) band++;
    seats[i].band = band;
  }
  return { seatSize: S, seats: seats.map(s => ({ band: s.band, col: Math.round(s.cx / S),
                                                 status: s.k === 1 ? 'unavailable' : 'available' })) };
}
"""


def seats_from_canvas_result(res: Optional[Dict[str, Any]]) -> List[Seat]:
    if not res or not res.get("seats"):
        return []
    # rows are bands counted from the top of the drawing; BMS draws the back row at the top
    return [Seat(row=f"band{s['band'] + 1}", number=str(s["col"]), status=s["status"]) for s in res["seats"]]


def seats_from_dom_result(items: List[Dict[str, Any]]) -> List[Seat]:
    seen, out = set(), []
    for it in items:
        k = (it["row"], it["number"], it.get("category"))
        if k in seen:
            continue
        seen.add(k)
        out.append(Seat(row=it["row"], number=it["number"],
                        status=it["status"], category=it.get("category")))
    return out
