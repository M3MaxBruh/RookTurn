#!/bin/zsh
# Runs the tests side by side, each on its own port and data folder. Usage: tools/test.sh [name filter]
# As many run at once as this Mac has processor cores. TEST_JOBS changes that.
# With TEST_TIMES=1 it also shows how long each test took.
# To repeat the whole set side by side, give each run its own TEST_BASE, such as 48200 and 48300.
cd "${0:A:h}/../tests" || exit 1
setopt extended_glob; zmodload zsh/parameter
export PYTHONDONTWRITEBYTECODE=1
OUT="$(mktemp -d)" && [[ -n $OUT && -d $OUT ]] || { echo "No temporary folder could be made, so no test was run."; exit 1 }
mkdir "$OUT/t" && export TMPDIR="$OUT/t"      # what a test leaves goes with it, also when its server was ended by force
port=${TEST_BASE:-48200}; jobs=${TEST_JOBS:-$(getconf _NPROCESSORS_ONLN)}
for f in test_{window,approvals,hidden,local}.py test_^(window|approvals|hidden|local).py; do      # the long ones first
  class="$(grep -o '^class [A-Za-z]*(\(unittest.TestCase\|B.Flow\))' $f | head -1 | sed 's/class //; s/(.*//')"
  for t in $(grep -o 'def test_[a-z_0-9]*' $f | cut -c5- | grep -- "${1:-.}"); do
    port=$((port+1)); while (( ${#jobstates} >= jobs )); do sleep 0.05; done
    ( BOARD_TEST_PORT=$port python3 -W ignore $f $class.$t >"$OUT/$t" 2>&1 && touch "$OUT/$t.ok" ) &
  done
done
wait
bad=0; n=0
for f in "$OUT"/test_*(N); do [[ $f == *.ok ]] && continue; n=$((n+1)); [[ -n $TEST_TIMES ]] && echo "$(grep -o "in [0-9.]*s" "$f") ${f:t}"; [[ -e $f.ok ]] || { bad=$((bad+1)); echo "--- FAILED ${f:t}"; tail -12 "$f" | cut -c1-400; }; done
echo "$((n-bad)) of $n tests passed"; rm -rf "${OUT:?}"; exit $((bad > 0))
