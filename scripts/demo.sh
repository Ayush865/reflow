#!/usr/bin/env bash
# The guided scenarios, driven through the same public API as the UI.
# Usage: scripts/demo.sh a|b|c|stale|fault        AUTO_PUBLISH=1 skips the publish question.
set -euo pipefail
cd "$(dirname "$0")/.."

cli() { docker compose exec -T api reflow "$@"; }
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
field() { python3 -c 'import json,sys; d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d[k]
print(d if isinstance(d,str) else json.dumps(d))' "$1"; }

# submit <change json> → sets PLAN
submit() {
  local change
  change=$(printf '%s' "$1" | cli change - | field change_id)
  cli plan "$change" | tee /dev/stderr | awk '/^Plan / && !n++ {print $2}' > "$TMP/plan"
  PLAN=$(cat "$TMP/plan")
}

# execute [cli run options] → sets RUN, returns the CLI's exit code
execute() {
  local code=0
  cli run "$PLAN" "$@" | tee "$TMP/run" || code=$?
  RUN=$(awk '/^Run / {id=$2} END {print id}' "$TMP/run")
  return "$code"
}

confirm_publish() {
  if [[ "${AUTO_PUBLISH:-}" != 1 ]]; then
    read -r -p "Publish $RUN to production? [y/N] " answer
    [[ "$answer" == y ]] || { echo "Left unpublished on its own branch."; return; }
  fi
  cli publish "$RUN" "$@"
}

correction() { # moves C101 to another region, prints the matching change request
  cli demo correct-customer | field change_request
}

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

case "${1:-}" in
  a)
    say "Upstream corrects customer C101's region"
    CHANGE=$(correction); echo "$CHANGE"
    say "Plan: only the dates C101 ordered on are affected"
    submit "$CHANGE"
    say "Why 2026-10-25 in the 30-day table?"
    cli explain "$PLAN" gold.customer_revenue_30d 2026-10-25
    say "Execute on a branch and certify"
    execute; cli checks "$RUN"; confirm_publish
    ;;
  b)
    say "Refunds were ignored on 2026-10-10. Rebuild that day of silver.orders"
    submit '{"change_type":"SOURCE_PARTITION_CORRECTION","source_model":"silver.orders","reason":"Refunds were ignored on 2026-10-10.","changed_partitions":[{"start":"2026-10-10","end":"2026-10-10"}]}'
    execute; confirm_publish
    ;;
  c)
    say "Version 2 of the revenue formula subtracts a 2% processing fee"
    submit '{"change_type":"TRANSFORMATION_LOGIC_CHANGE","source_model":"gold.daily_customer_revenue","reason":"Net revenue must subtract the processing fee.","target_logic_version":2}'
    execute; confirm_publish
    ;;
  stale)
    say "Late orders arrive. The key index is not updated"
    cli demo append-orders >/dev/null; cli index list
    say "A key correction now falls back to all history"
    CHANGE=$(correction); submit "$CHANGE"; WIDE=$PLAN
    say "Rebuild the index and plan again: narrow"
    cli index rebuild silver.orders customer_id; submit "$CHANGE"
    say "Run the wide plan: it repairs the late orders as well, which the narrow one would not"
    PLAN=$WIDE; execute; confirm_publish --acknowledge-warnings
    ;;
  fault)
    CHANGE=$(correction); submit "$CHANGE"
    for fault in omit_partition drop_row; do
      say "Injected fault: $fault. Certification must fail"
      if execute --fault "$fault"; then echo "ERROR: a sabotaged run passed"; exit 1; fi
      say "Publishing must be refused"
      if cli publish "$RUN"; then echo "ERROR: a sabotaged run was published"; exit 1; fi
    done
    say "The same plan without a fault"
    execute; confirm_publish
    ;;
  *) echo "Usage: $0 a|b|c|stale|fault"; exit 2 ;;
esac
