#!/bin/zsh
# Starts the board if it is not already running. Prints the reason and fails if it cannot.
# With --open it also shows the board in your browser, for a Mac without the built app.
RES="${0:A:h}"
about() { /usr/bin/plutil -extract "$1" raw "$RES/app.json" }
ID="$(about id)"; BUILD="$(about build)"
PORT="${BOARD_PORT:-$(about port)}"      # BOARD_PORT and BOARD_DATA are only set when testing
URL="http://127.0.0.1:$PORT"
DATA="${BOARD_DATA:-$HOME/Library/Application Support/$(about data_folder)}"
LOG="$DATA/log.txt"
mkdir -p "$DATA"
health() { /usr/bin/curl -q --noproxy '*' -s -m 2 "$URL/api/health" }
running() { health | grep -qF "\"app\": \"$ID\"" }
up() { health | grep -qF "\"app\": \"$ID\", \"build\": $BUILD," }
ready() { [[ $1 == --open ]] && /usr/bin/open "$URL"; exit 0 }

if [[ $1 == --try ]]; then      # only tries a new version on a copy of the board, see Updates.swift
  [[ -n $BOARD_DATA && -n $2 ]] || exit 1
elif up; then ready $1
elif running; then      # another build of this app is running: swap it for this one
  /usr/bin/curl -q --noproxy '*' -s -m 3 -X POST -H 'X-Board: 1' -H 'Content-Type: application/json' -d '{}' "$URL/api/quit" >/dev/null
  for i in {1..25}; do running || break; sleep 0.2; done
fi
PY=""
for p in /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  [[ -x $p ]] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null && PY=$p && break
done
if [[ -z $PY ]]; then
  /usr/bin/xcode-select -p >/dev/null 2>&1 || { echo "It needs Python 3.9 or later. Type xcode-select --install in Terminal to get it from Apple, then try again."; exit 1 }
  PY=/usr/bin/python3
fi
[[ $1 == --try ]] && { PYTHONDONTWRITEBYTECODE=1 exec "$PY" "$RES/server.py" --try "$2" }
PYTHONDONTWRITEBYTECODE=1 "$PY" "$RES/server.py" --background >"$LOG" 2>&1 </dev/null
for i in {1..50}; do up && ready $1; sleep 0.2; done
tail -c 400 "$LOG"
exit 1
