#!/usr/bin/env bash
# Combine the ten parts of the weekly mutation run into one list of results.
#
# Part N runs the mutants whose number ends in N, with `mutmut run "*__mutmut_*N"`.
# Every number has exactly one last digit, so the parts cover any set of mutants
# once. mutmut still lists the mutants of the other parts, as `not checked`. This
# check relies on those lists, not on the digit: every part must list the same
# mutants, and exactly one part must have a result for each.
#
# Reads <dir>/mutation-part-N.txt, from `mutmut results --all true`, and
# <dir>/mutation-part-N.outcome, which is `success` if mutmut finished. Prints the
# combined results even if they are incomplete, so the scores that exist can be
# reported. Exits with 2 if they are not a complete run.
set -euo pipefail

dir="${1:?usage: combine-mutation-parts.sh <dir>}"
failed=0
inputs=()

for part in 0 1 2 3 4 5 6 7 8 9; do
  results="$dir/mutation-part-$part.txt"
  if [ ! -f "$results" ]; then
    echo "combine-mutation-parts: part $part is missing" >&2
    failed=2
    continue
  fi
  outcome="$(cat "$dir/mutation-part-$part.outcome" 2>/dev/null || true)"
  if [ "$outcome" != success ]; then
    echo "combine-mutation-parts: part $part did not finish (${outcome:-no outcome})" >&2
    failed=2
  fi
  # awk sets `part` before it reads the file that follows.
  inputs+=("part=$part" "$results")
done

[ "${#inputs[@]}" -gt 0 ] || exit 2

awk '
  function problem(text) {
    print "combine-mutation-parts: " text > "/dev/stderr"
    failed = 2
  }
  /__mutmut_[0-9]+: / {
    name = $1
    sub(/:$/, "", name)
    status = $0
    sub(/^[^:]*: /, "", status)
    if (!(name in listed)) {
      names[++count] = name
      result[name] = "not checked"
    }
    if (++seen[part, name] == 1) {
      listed[name]++
    } else {
      twice[name] = 1
    }
    lines[part]++
    if (status != "not checked") {
      checked[part]++
      if (++results[name] == 1) {
        result[name] = status
      }
    }
  }
  END {
    for (i = 1; i < ARGC; i += 2) {
      part = substr(ARGV[i], 6)
      if (lines[part]) {
        listing++
      }
      if (!checked[part]) {
        problem("part " part " has no results")
      }
    }
    for (i = 1; i <= count; i++) {
      name = names[i]
      printf "    %s: %s\n", name, result[name]
      if ((listed[name] != listing || name in twice) && ++unequal == 1) {
        first_unequal = name
      }
      if (!results[name] && ++missing == 1) {
        first_missing = name
      }
      if (results[name] > 1 && ++repeated == 1) {
        first_repeated = name
      }
    }
    if (unequal) {
      problem(unequal " mutant(s) are not listed once by every part, such as " first_unequal)
    }
    if (missing) {
      problem(missing " mutant(s) have no result, such as " first_missing)
    }
    if (repeated) {
      problem(repeated " mutant(s) have a result from more than one part, such as " first_repeated)
    }
    exit failed
  }
' "${inputs[@]}" || failed=2

exit "$failed"
