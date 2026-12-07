"""Run the canvas seat detector against a saved seat-layout screenshot (dumps/*/page.png).

    python tests/canvas_check.py dumps/<seats dump>/page.png

Uses the bundled Chromium on a local page only; no network.
"""
import base64
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from playwright.sync_api import sync_playwright  # noqa: E402

from bms_monitor import parsers  # noqa: E402

png = sys.argv[1]
data = base64.b64encode(open(png, "rb").read()).decode()
with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True)
    p = b.new_page()
    p.set_content("<canvas id=c></canvas>")
    # crop the bottom 14% (legend swatches + offer bar are DOM in the real page, not canvas)
    p.evaluate("""async (src) => {
        const im = new Image(); im.src = src; await im.decode();
        const c = document.getElementById('c'); c.width = im.width; c.height = Math.round(im.height * 0.86);
        c.getContext('2d').drawImage(im, 0, 0);
    }""", "data:image/png;base64," + data)
    res = p.evaluate(parsers.SEATS_CANVAS_JS, p.query_selector("#c"))
    b.close()

seats = parsers.seats_from_canvas_result(res)
rows = {}
for s in seats:
    rows.setdefault(s.row, []).append(s)
print(f"seat size {res['seatSize']}px, {len(seats)} seats, {sum(s.available for s in seats)} available")
for r in sorted(rows, key=lambda r: int(r[4:])):
    print(f"  {r:<7} {sum(s.available for s in rows[r]):>3}/{len(rows[r]):<3} available")
