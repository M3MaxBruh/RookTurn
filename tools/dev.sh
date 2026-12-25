#!/bin/zsh
# Runs the real server for trying the page: spare port, throwaway data and home folder, no Terminal windows. Ctrl-C ends it and clears up.
# Everything outside the server is a stand-in: Claude, Codex, Gemini and Grok look installed and signed in, and no local model is found.
# OpenRouter has a few hundred made-up models. Its keys here: sk-or-test, sk-or-open (no limit) and sk-or-empty (nothing left).
# Agents stay "starting", then "offline", because nothing really opens.
# With --agents, stand-ins for the agents connect from invisible windows, so closing them can be tried too.
cd "${0:A:h}/../src" || exit 1
T="$(mktemp -d "${${TMPDIR:-/tmp}%/}/rookturn-dev.XXXXXX")" && T="${T:A}" && [[ -n $T && -d $T ]] || { echo "No temporary folder could be made, so nothing was started."; exit 1 }
for name in ${(k)parameters[(I)BOARD_*]}; do [[ $name == BOARD_PORT ]] || unset $name; done      # nothing set for another copy counts here
export PYTHONDONTWRITEBYTECODE=1 BOARD_PORT=${BOARD_PORT:-47730} BOARD_DATA="$T/data" BOARD_HOME="$T/term/home" HOME="$T/term/home" ZDOTDIR="$T/term/home"
P=""; R=""
finish() {      # only what this script started, each by its own id
  trap - EXIT INT TERM
  for p in $P $R; do { kill $p; wait $p } 2>/dev/null; done
  python3 ../tests/fake_terminal.py stop "$T/term"
  for i in {1..50}; do [[ "$(ps -axww -o command=)" == *"$T"* ]] || break; sleep 0.1; done      # their shells still write to this folder as they close
  rm -rf "${T:?}"
}
trap finish EXIT; trap 'exit 0' INT TERM
mkdir -p "$T/Example One" "$T/Example Two" "$T/tmp"; export TMPDIR="$T/tmp"
python3 ../tests/fake_terminal.py setup "$T/term" "$BOARD_DATA" || exit 1
if [[ $1 == --agents ]]; then
  export BOARD_OPEN="$T/term/open" BOARD_OSASCRIPT="$T/term/osascript"
  echo "Create a file in $T/term to change what happens: deny, stubborn-codex (before it starts), quit-claude"
else
  export BOARD_NO_TERMINAL=1
fi
export BOARD_SECURITY="$T/security" BOARD_OPENROUTER="http://127.0.0.1:$((BOARD_PORT+1))/api/v1"
python3 -c 'import sys; sys.path.insert(0, "../tests"); from test_connections import SECURITY; from pathlib import Path; f = Path(sys.argv[1]); f.write_text(SECURITY); f.chmod(0o755)' "$BOARD_SECURITY"      # instead of the Mac's Keychain
python3 ../tests/fake_openrouter.py $((BOARD_PORT+1)) & R=$!
python3 server.py & P=$!
until [[ "$(curl -q --noproxy '*' -s -m 2 http://127.0.0.1:$BOARD_PORT/api/health)" == *"\"pid\": $P}"* ]]; do kill -0 $P 2>/dev/null || { echo "The board did not start."; exit 1 }; sleep 0.1; done
echo "http://127.0.0.1:$BOARD_PORT\nFolders to use for projects:\n  $T/Example One\n  $T/Example Two"
wait $P
