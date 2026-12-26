#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

fail() {
  printf 'FAIL: %s\n' "$*" >&2
  exit 1
}

# Two functions of eleven mutants, so every part has a result and part 1 has four.
# As mutmut does, each part lists every mutant and leaves those of others unchecked.
# Mutant 7 of the method survives, and mutant 3 has no covering test.
write_parts() {
  local part i status name
  rm -rf "$tmp/parts"
  mkdir "$tmp/parts"
  for part in 0 1 2 3 4 5 6 7 8 9; do
    echo success >"$tmp/parts/mutation-part-$part.outcome"
    for i in $(seq 1 11); do
      for name in merge_carlo.engine.x__run "merge_carlo.runner.xǁRunǁstep"; do
        status=killed
        case "$name$i" in
          *step7) status=survived ;;
          *step3) status='no tests' ;;
        esac
        [ "$((i % 10))" -eq "$part" ] || status='not checked'
        printf '    %s__mutmut_%s: %s\n' "$name" "$i" "$status"
      done
    done >"$tmp/parts/mutation-part-$part.txt"
  done
}

combine() {
  status=0
  bash "$script_dir/combine-mutation-parts.sh" "$tmp/parts" >"$tmp/combined" 2>"$tmp/problems" || status=$?
}

assert_refused() {
  local name="$1" expected="$2"
  combine
  [ "$status" -eq 2 ] || fail "$name exited with $status instead of 2"
  grep -F -- "$expected" "$tmp/problems" >/dev/null || fail "$name did not report '$expected': $(cat "$tmp/problems")"
}

write_parts
combine
[ "$status" -eq 0 ] || fail "complete parts were refused: $(cat "$tmp/problems")"
[ "$(grep -c __mutmut_ "$tmp/combined")" -eq 22 ] || fail 'a mutant was lost or repeated'
[ "$(grep -c ': killed$' "$tmp/combined")" -eq 20 ] || fail 'a result was changed'
grep -Fx '    merge_carlo.runner.xǁRunǁstep__mutmut_7: survived' "$tmp/combined" >/dev/null || fail 'survivor lost'
grep -Fx '    merge_carlo.runner.xǁRunǁstep__mutmut_3: no tests' "$tmp/combined" >/dev/null || fail 'untested mutant lost'

rm "$tmp/parts/mutation-part-4.txt" "$tmp/parts/mutation-part-4.outcome"
assert_refused missing-part 'part 4 is missing'
grep -F '2 mutant(s) have no result' "$tmp/problems" >/dev/null || fail 'the gap of a missing part was not counted'
grep -Fx '    merge_carlo.engine.x__run__mutmut_4: not checked' "$tmp/combined" >/dev/null || fail 'the gap was hidden'
[ "$(grep -c ': killed$' "$tmp/combined")" -eq 18 ] || fail 'results of the other parts were lost'

write_parts
sed -i '/engine.*_11: /s/killed/not checked/' "$tmp/parts/mutation-part-1.txt"
echo failure >"$tmp/parts/mutation-part-1.outcome"
assert_refused stopped-part 'part 1 did not finish (failure)'
grep -F '1 mutant(s) have no result, such as merge_carlo.engine.x__run__mutmut_11' "$tmp/problems" >/dev/null ||
  fail 'the mutant a stopped part left out was not named'

# A tool failure is refused even when every mutant has a result.
write_parts
echo failure >"$tmp/parts/mutation-part-2.outcome"
assert_refused failed-part 'part 2 did not finish (failure)'
write_parts
rm "$tmp/parts/mutation-part-2.outcome"
assert_refused unknown-outcome 'part 2 did not finish (no outcome)'

# mutmut can exit normally without a result, for example after an interrupt.
write_parts
sed -i '/engine.*_5: /s/killed/not checked/' "$tmp/parts/mutation-part-5.txt"
assert_refused no-result '1 mutant(s) have no result, such as merge_carlo.engine.x__run__mutmut_5'

write_parts
sed -i '/engine.*_5: /s/not checked/survived/' "$tmp/parts/mutation-part-6.txt"
assert_refused duplicate '1 mutant(s) have a result from more than one part, such as merge_carlo.engine.x__run__mutmut_5'

write_parts
sed -i '/engine.*_5: /d' "$tmp/parts/mutation-part-6.txt"
assert_refused fewer-mutants '1 mutant(s) are not listed once by every part, such as merge_carlo.engine.x__run__mutmut_5'
write_parts
echo '    merge_carlo.engine.x__run__mutmut_12: not checked' >>"$tmp/parts/mutation-part-6.txt"
assert_refused more-mutants '1 mutant(s) are not listed once by every part, such as merge_carlo.engine.x__run__mutmut_12'

# A repeated line in one part must not make up for a missing line in another.
write_parts
sed -i '/engine.*_5: /d' "$tmp/parts/mutation-part-7.txt"
echo '    merge_carlo.engine.x__run__mutmut_5: not checked' >>"$tmp/parts/mutation-part-6.txt"
assert_refused repeated-line '1 mutant(s) are not listed once by every part, such as merge_carlo.engine.x__run__mutmut_5'

write_parts
: >"$tmp/parts/mutation-part-8.txt"
assert_refused empty-part 'part 8 has no results'
write_parts
sed -i 's/killed\|survived/not checked/' "$tmp/parts/mutation-part-8.txt"
assert_refused part-that-ran-nothing 'part 8 has no results'
[ "$(grep -c ': killed$' "$tmp/combined")" -eq 18 ] || fail 'an empty part hid the results of the others'

rm -r "$tmp/parts"
assert_refused no-parts 'part 0 is missing'

printf 'mutation part checks passed\n'
