#!/bin/sh
# Starts your own Google Chrome with a debugging port so bms_monitor can drive it.
# Uses a separate profile folder (Chrome refuses remote debugging on the default profile).
# Leave this window open while the monitor runs; use it like any normal Chrome.
PORT=9222
PROFILE="$HOME/.bms-chrome"
exec "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=$PORT \
  --user-data-dir="$PROFILE" \
  --no-first-run --no-default-browser-check \
  "https://in.bookmyshow.com/" >/dev/null 2>&1 &
