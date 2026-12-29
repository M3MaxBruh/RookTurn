#!/bin/zsh
# Runs the tests side by side, each on its own port and data folder. Usage: tools/test.sh [name filter]
# As many run at once as this Mac has processor cores. TEST_JOBS changes that.
# A test that fails is shown at once. With TEST_TIMES=1 so is every other one as it ends, with how long it took.
# A test that takes longer than TEST_LIMIT seconds (180) is stopped and fails.
# To repeat the whole set side by side, give each run its own TEST_BASE, such as 48200 and 48300.
cd "${0:A:h}/../tests" || exit 1
setopt extended_glob; zmodload zsh/parameter zsh/zselect
export PYTHONDONTWRITEBYTECODE=1
OUT="$(mktemp -d)" && [[ -n $OUT && -d $OUT ]] || { echo "No temporary folder could be made, so no test was run."; exit 1 }
mkdir "$OUT/t" && export TMPDIR="$OUT/t" BOARD_TEST_SHARED="$OUT/t"      # what a test leaves goes with it, also when its server was ended by force
port=${TEST_BASE:-48200}; jobs=${TEST_JOBS:-$(getconf _NPROCESSORS_ONLN)}; began=$SECONDS
one() {      # file, class and test: runs it and says how it went, in one piece, since others do the same at this moment
  local name="${1:r}.$3"      # the file belongs to it: two files can have a test of the same name
  python3 -W ignore limit.py "${TEST_LIMIT:-180}" $1 $2.$3 >"$OUT/$name" 2>&1 && touch "$OUT/$name.ok"
  if [[ ! -e "$OUT/$name.ok" ]]; then print -r -- "--- FAILED $name, $((SECONDS-began)) s after the start"$'\n'"$(tail -40 "$OUT/$name" | awk '{ print /Error|^[-+?] / ? $0 : substr($0, 1, 400) }')"      # the reason is never cut
  elif [[ -n $TEST_TIMES ]]; then print -r -- "$(grep -o "in [0-9.]*s" "$OUT/$name") $name"; fi
}
for f in test_{window,approvals,hidden,local}.py test_^(window|approvals|hidden|local).py; do      # the long ones first
  [[ -e $f ]] || continue
  class="$(grep -o '^class [A-Za-z]*(\(unittest.TestCase\|B.Flow\))' $f | head -1 | sed 's/class //; s/(.*//')"
  for t in $(grep -o 'def test_[a-z_0-9]*' $f | cut -c5- | grep -- "${1:-.}"); do
    port=$((port+1)); while (( ${#jobstates} >= jobs )); do zselect -t 5; done      # hundredths of a second, without starting a program each time
    ( BOARD_TEST_PORT=$port one $f $class $t ) &
  done
done
wait
bad=(); n=0
for f in "$OUT"/test_*(N); do [[ $f == *.ok ]] && continue; n=$((n+1)); [[ -e $f.ok ]] || bad+=(${f:t}); done
(( $#bad )) && print -r -- "Failed: $bad"
echo "$((n-$#bad)) of $n tests passed"; rm -rf "${OUT:?}"; exit $(( $#bad > 0 ))
