from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Show:
    theatre: str
    movie: str
    date: str          # ISO date the show was scanned for
    time: str          # e.g. "07:30 PM"
    href: Optional[str] = None
    attrs: Dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.theatre}|{self.movie}|{self.date}|{self.time}"

    def layout_url(self, theatre_url: str) -> Optional[str]:
        """Direct seat-map link, e.g. /movies/hyd/seat-layout/ET00493076/PRHN/258812/20261115."""
        m = re.search(r"/cinemas/([^/]+)/[^/]+/buytickets/([^/]+)", theatre_url)
        ev, sess = self.attrs.get("EventCode"), self.attrs.get("SessionId")
        if not (m and ev and sess):
            return None
        return (f"https://in.bookmyshow.com/movies/{m.group(1).lower()}/seat-layout/"
                f"{ev}/{m.group(2)}/{sess}/{self.date.replace('-', '')}")

    def __str__(self) -> str:
        return f"{self.movie} — {self.date} {self.time} @ {self.theatre}"


@dataclass
class Seat:
    row: str
    number: str
    status: str                     # "available" | "unavailable" | "selected" | "unknown"
    category: Optional[str] = None  # price category / section label if detected

    @property
    def available(self) -> bool:
        return self.status == "available"


def good_seat_filter(seats: List[Seat], rows: List[str], categories: List[str]) -> List[Seat]:
    rows_u = {r.upper() for r in rows}
    cats_l = [c.lower() for c in categories]
    out = []
    for s in seats:
        row_ok = (not rows_u) or s.row.upper() in rows_u
        cat_ok = (not cats_l) or any(c in (s.category or "").lower() for c in cats_l)
        if row_ok and cat_ok:
            out.append(s)
    return out
