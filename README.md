# bms-monitor

A small tool that watches BookMyShow for you and sends alerts to your phone on
Telegram. You start it, answer a few questions in the terminal, and leave it
running.

It can watch for two things:

- **Seats unblocking.** Theatres often hold back rows and release them a few
  hours before the show. Pick one or more shows and the tool checks their seat
  maps. When a batch of seats becomes bookable you get a Telegram message with a
  **screenshot of the seat map** and the booking link.
- **New shows.** Get an alert when a theatre adds new showtimes for a date,
  even a date that has no shows yet. This is useful when a film's advance
  booking opens theatre by theatre. You also get an alert when a held-back price
  category (e.g. GOLD) opens.

You can run both at once.

> For personal use. This reads a third-party website. It is not affiliated
> with BookMyShow and may stop working when their site changes.

---

## Contents

1. [Prerequisites](#1-prerequisites)
2. [Install](#2-install)
3. [Create your Telegram bot](#3-create-your-telegram-bot)
4. [Theatres](#4-theatres)
5. [Run](#5-run)
6. [Walkthrough: what the menus mean](#6-walkthrough-what-the-menus-mean)
7. [Controlling it from Telegram](#7-controlling-it-from-telegram)
8. [Settings reference](#8-settings-reference)
9. [Troubleshooting](#9-troubleshooting)
10. [Sharing this repo safely](#10-sharing-this-repo-safely)

---

## 1. Prerequisites

| You need | Why | How to check |
|----------|-----|--------------|
| **macOS**, Linux or Windows | Built and used on macOS. `start-chrome.sh` and `caffeinate` are macOS only; see [other systems](#other-systems). | |
| **Python 3.9 or newer**, with `pip` and `venv` | Runs the tool | `python3 --version` |
| **Git** | To download the code | `git --version` |
| **Google Chrome** | The tool drives a real Chrome window | Installed in `/Applications` on a Mac |
| A **Telegram** account | Alerts arrive there | |
| A computer that **stays on and awake** | The tool only checks while it is running | |

Notes:

- On Debian or Ubuntu, `venv` is a separate package: `sudo apt install python3-venv`.
- You do **not** need a BookMyShow account, and you do **not** need to run
  `playwright install`. The tool attaches to the Chrome you already have.
- BookMyShow India (`in.bookmyshow.com`) only.

## 2. Install

**a) Get the code:**

```bash
git clone https://github.com/SaiKarthikNVS/bms-monitor.git
cd bms-monitor
```

To keep your own copy, press **Fork** on the
[GitHub page](https://github.com/SaiKarthikNVS/bms-monitor) first and clone
your fork instead (replace `SaiKarthikNVS` with your username).

**b) Create a virtual environment and install the two dependencies**
(Playwright and PyYAML):

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

**c) Create your config file:**

```bash
cp config.example.yaml config.yaml  # Windows: copy config.example.yaml config.yaml
```

`config.yaml` is yours and is never committed. You fill it in during
[section 3](#3-create-your-telegram-bot) and [section 4](#4-theatres).

**d) Check the install:**

```bash
python tests/selfcheck.py
```

It should print `SELFCHECK_OK`. This does not open the website.

Each time you open a new terminal, run `source .venv/bin/activate` inside the
folder again before using the tool.

## 3. Create your Telegram bot

The tool sends its alerts through a Telegram bot that you own. It takes about
two minutes.

**a) Create the bot and get its token**

1. In Telegram, search for **@BotFather** (the official one, with a blue tick)
   and open a chat with it.
2. Send `/newbot`.
3. Give it a display name, e.g. `My BMS Alerts`.
4. Give it a username that ends in `bot`, e.g. `my_bms_alerts_bot`.
5. BotFather replies with a **token** that looks like
   `1234567890:AAH...`. Copy it. **Anyone with this token controls your bot**,
   so don't post it anywhere.

**b) Get your chat id**

1. Open your new bot in Telegram (BotFather sends a link) and press **Start**,
   or send it any message, e.g. `hi`.
2. In a browser, open this, with your token in place of `<TOKEN>`:
   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```
3. Find `"chat":{"id":123456789, ...}`. That number is your **chat id**.
   If you see `"result":[]`, send the bot another message and reload the page.

**c) Put both into `config.yaml`**

```yaml
notifiers:
  console: true
  telegram:
    enabled: true
    bot_token: "1234567890:AAH..."
    chat_id: "123456789"
    extra_chat_ids: []
```

**d) Test it**

```bash
python -m bms_monitor test-notify
```

You should get "Notifications are working ✅" on your phone.

**Alerting more people (optional)**

- *Separate people:* each person opens your bot and presses **Start** (a bot
  can't message someone who hasn't started it). Get their chat id from
  `getUpdates` as above and add it to `extra_chat_ids: ["111", "222"]`.
  They get the alerts, but only `chat_id` can send `/stop` and `/status`.
- *A group:* add the bot to a Telegram group, send a message in the group, and
  use the group's id from `getUpdates` (it starts with `-`).

## 4. Theatres

### Theatres already in the config

`config.example.yaml` comes with these two, both in Hyderabad:

| Name | BookMyShow page |
|------|-----------------|
| Prasads Multiplex | `https://in.bookmyshow.com/cinemas/HYD/prasads-multiplex-hyderabad/buytickets/PRHN` |
| Allu Cinemas | `https://in.bookmyshow.com/cinemas/HYD/allu-cinemas-kokapet/buytickets/ALUC` |

These are the only theatres the tool knows about until you add more. Nothing
in the code is tied to them: delete the ones you don't want and add your own,
in any city.

### Add a theatre

1. Open `https://in.bookmyshow.com/<your-city>/cinemas` in a browser
   (e.g. `https://in.bookmyshow.com/hyderabad/cinemas`).
2. Click the theatre you want.
3. Copy the address from the address bar. It looks like
   `https://in.bookmyshow.com/cinemas/<CITY>/<theatre-name>/buytickets/<CODE>`.
   If it ends in a date like `/20261216`, that's fine; the date is removed.
4. Open `config.yaml` and add a block under `theatres:`. Keep the indentation
   the same as the blocks above it (two spaces before the `-`):

   ```yaml
   theatres:
     - name: "Prasads Multiplex"
       url: "https://in.bookmyshow.com/cinemas/HYD/prasads-multiplex-hyderabad/buytickets/PRHN"
       days_ahead: 2
       movies: []
       ticket_quantity: 2

     - name: "My Theatre"                 # the new one
       url: "https://in.bookmyshow.com/cinemas/<CITY>/<theatre-name>/buytickets/<CODE>"
       days_ahead: 2
       movies: []
       ticket_quantity: 2
   ```

5. Check that the tool can read it. Start Chrome ([section 5](#5-run)), then:

   ```bash
   python -m bms_monitor discover "My Theatre" --seats
   ```

   Use the same name as in `config.yaml`. It should list today's showtimes and
   then the seat rows of the first show. If the list is empty, see
   [Troubleshooting](#9-troubleshooting).

The new theatre appears in the menu the next time you start the tool. There is
no limit on how many you add, but each one is another page to check.

### What each line means

- **name**: any label you like; it appears in the menus and the alerts.
- **url**: the theatre's BookMyShow page, from step 3 above.
- **days_ahead**: how many days after today appear in the date menu
  (2 = today plus the next 2 days). For any other date, pick **Other date…**
  in the menu and type it.
- **movies**: for the new-shows watch, only alert for titles containing one of
  these words, e.g. `["Dune"]`. `[]` means every movie. You can also type a
  filter when the tool starts.
- **ticket_quantity**: the number picked in BookMyShow's "How many seats?"
  popup.

The other settings are explained in [section 8](#8-settings-reference); the
defaults are fine.

## 5. Run

```bash
./start-chrome.sh                          # 1. opens a separate Chrome window
caffeinate -i python -m bms_monitor        # 2. starts the tool; answer the questions
```

**Why a separate Chrome?** BookMyShow uses Cloudflare bot protection, which
blocks browsers that automation tools launch. So you start a normal Chrome
yourself, and the tool opens its own tabs in it. This Chrome uses its own
profile (`~/.bms-chrome`), separate from your everyday one. Keep the window
open; minimised is fine.

**`caffeinate -i`** keeps the Mac awake while the tool runs. Keep the lid open.

**Stop it** with Ctrl+C in the terminal, or send `/stop` to your bot.

### Other systems

`start-chrome.sh` only starts Chrome with a debugging port. On other systems,
start Chrome yourself with the same flags, then run
`python -m bms_monitor` (without `caffeinate`, and keep the machine from
sleeping):

```bash
# Linux
google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.bms-chrome" &
# Windows (PowerShell)
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="$env:USERPROFILE\.bms-chrome"
```

## 6. Walkthrough: what the menus mean

```
What do you want to watch?
  1) Seat unblocking
  2) New shows at a theatre
  3) Both
```

**Seat unblocking** (also the first part of **Both**)

1. *Theatres*: one or more, e.g. `1,2`, or `all`.
2. *Date*, for each theatre: pick from the list, or **Other date…** and type
   `16`, `16 Dec`, `16/12` or `2026-12-16`.
3. *Movie* and *Showtimes*: pick the shows to watch (e.g. `1,3` or `all`).
   If the theatre has no shows on that date yet, it is skipped for the seat
   watch. **Both** mode still watches it for new shows.
4. *"Watch seats for more shows?"*: answer `y` to add another date or movie,
   including another date at the same theatre.

The tool checks each seat map every 5 minutes, then every 30 seconds from
4 hours before the show, until the show starts. It sends you:

- 👀 **Watching**: one message per show at the start, with the current seat map
- 🎟️ **Seats unblocked**: 4 or more seats became bookable, with which rows
  and a screenshot
- ⚠️ **Released seats went fast**: the released seats were booked again within
  30 minutes

**New shows** (also the second part of **Both**)

- *Dates to scan*: e.g. `16 Dec, 17 Dec`. In **Both** mode, press Enter to use
  the dates and theatres you picked for the seat watch.
- *Only movies whose title contains*: e.g. `Dune`. Use a word from the title
  as BookMyShow shows it (`Dune: Part Three`, not `Dune 3`).

Each theatre's page is checked every 15 minutes. **The first check only records
what is already listed; you don't get alerts for those.** After that you get:

- 🎬 **New show**: a show was added (e.g. a theatre opened bookings for the 16th)
- 🎟️ **Category opened**: a held-back price category became bookable

In **Both** mode the new-shows watch runs in its own tab and stops when the
seat watch ends.

**Example**: watch Dune: Part Two seats tomorrow at Prasads, Dune: Part Three
seats on 16 Dec at Prasads, and get told when Allu Cinemas opens Dune: Part
Three on 16 Dec:

```
Mode: 3 (Both)
Theatres: Prasads, Allu   → Prasads: tomorrow, Dune: Part Two, showtimes
                            Allu: Other date… 16   (no shows yet: skipped)
More shows? y
Theatres: Prasads         → Other date… 16, Dune: Part Three, all
More shows? n
Dates to scan: (Enter)    → Prasads + Allu, tomorrow + 16 Dec
Title contains: Dune
```

## 7. Controlling it from Telegram

While a seat watch runs, send your bot:

| Command   | What it does                                  |
|-----------|-----------------------------------------------|
| `/status` | Replies with each show's bookable seat count  |
| `/stop`   | Stops the watch                               |

Only the `chat_id` in your config can use these.

## 8. Settings reference

Top of `config.yaml`:

| Setting                    | Default | Meaning |
|----------------------------|---------|---------|
| `unblock_interval_seconds` | 30      | Seat watch: seconds between checks in the last hours before a show |
| `slow_interval_seconds`    | 300     | Seat watch: seconds between checks before that |
| `fast_window_hours`        | 4       | When to switch to fast checks (theatres usually release rows about 4 h before) |
| `unblock_min_seats`        | 4       | Alert only when at least this many seats open at once |
| `poll_interval_minutes`    | 15      | New-shows watch: minutes between page checks |
| `cdp_url`                  | `http://localhost:9222` | The Chrome started by `start-chrome.sh` |
| `dump_dir`                 | `dumps` | Raw pages saved when something can't be read (for debugging) |

Faster checks catch short releases, but BookMyShow is more likely to block you.
The defaults are a reasonable balance.

## 9. Troubleshooting

| Problem | Fix |
|---------|-----|
| `could not attach to Chrome at http://localhost:9222` | Run `./start-chrome.sh`. If that Chrome is already open from an earlier run, quit it (Cmd+Q) and start it again. |
| No Telegram message | Run `python -m bms_monitor test-notify`. Check that `enabled: true`, the token and chat id are set (in quotes), and that you pressed **Start** in the bot. |
| "Site blocked the browser; retrying…" | Cloudflare is refusing requests. The tool waits longer between tries by itself. If it keeps happening, increase the intervals. |
| "seat layout not parsed this round" | Often the show is sold out: its button is greyed and no seat map opens. The tool keeps trying. To check, open the newest folder in `dumps/` and look at `page.png`. |
| "no showtimes … skipping its seat watch" | That date has no shows at that theatre yet. Use **Both** or **New shows** to get an alert when they open. |
| Wrong or missing showtimes | Run `python -m bms_monitor discover "Theatre Name" --seats` and look in `dumps/`. The places to adjust are marked `CALIBRATE` in `bms_monitor/parsers.py` and `bms_monitor/scraper.py`. |

To check the logic without opening the website: `python tests/selfcheck.py`.

### How seats are read

BookMyShow sends seat data encrypted and draws the seat map on a canvas, so the
tool reads the drawing: grey squares are sold or blocked, green-bordered ones
are available. Rows in alerts are named `band1`, `band2`, … counted from the
top of the map (the back row). To test the detector on a saved screenshot:
`python tests/canvas_check.py dumps/<folder>/page.png`.

**Known limit:** if seats are released and sold again between two checks
(30 s near showtime), there is no alert.

## 10. Sharing this repo safely

Your personal data stays in files that `.gitignore` keeps out of git:

| File | Holds |
|------|-------|
| `config.yaml` | Your bot token, chat ids, theatres |
| `state.sqlite3*` | Shows the tool has seen |
| `dumps/` | Saved pages and screenshots from your browser |

Only `config.example.yaml` (empty placeholders) is shared. Before you push,
run `git status` and make sure none of the files above are listed. If a token
ever gets committed, revoke it in @BotFather (`/revoke`) and create a new one,
because removing it from git history is not enough.
