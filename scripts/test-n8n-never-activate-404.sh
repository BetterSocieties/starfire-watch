#!/usr/bin/env bash
# Offline check: the never-activate guard treats 404 as absent (no failure) and any other non-200 as failed.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
t="$(mktemp -d "${TMPDIR:-/tmp}/n8n-404-test.XXXXXXXX")"
trap 'rm -rf -- "$t"' EXIT
mkdir -p "$t/bin" "$t/project/scripts" "$t/project/config" "$t/project/data" "$t/project/core/STATE"
cp "$repo/scripts/n8n-activate.sh" "$t/project/scripts/"
printf 'gone123 removed workflow\n' > "$t/project/config/never-activate.txt"
cat > "$t/bin/curl" <<'STUB'
#!/usr/bin/env bash
out=/dev/null
while [ "$#" -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; -X|-H|-w|--data-urlencode|--data-binary) shift 2 ;; *) url="$1"; shift ;; esac; done
case "$url" in
  */workflows/gone123) printf '{"message":"x"}' > "$out"; printf '%s' "$GUARD_CODE" ;;
  */workflows*) printf '{"data":[],"nextCursor":null}' > "$out"; printf 200 ;;
  *) printf '{}' > "$out"; printf 599 ;;
esac
STUB
chmod +x "$t/bin/curl"
run() {
  local code="$1" want_rc="$2" want_line="$3" rc=0
  (cd "$t/project" && GUARD_CODE="$code" PATH="$t/bin:$PATH" N8N_URL=https://invalid.example N8N_API_KEY=fake \
    GITHUB_RUN_ID=t1 GITHUB_RUN_ATTEMPT=1 N8N_PUBLIC_REPORT="$t/project/data/s.json" \
    N8N_PRIVATE_REPORT="$t/project/core/STATE/r.json" bash scripts/n8n-activate.sh) > "$t/log" 2>&1 || rc=$?
  [ "$rc" -eq "$want_rc" ] || { echo "FAIL code=$code rc=$rc want $want_rc"; cat "$t/log"; exit 1; }
  grep -qF "$want_line" "$t/log" || { echo "FAIL code=$code missing: $want_line"; cat "$t/log"; exit 1; }
  python3 - "$t/project/data/s.json" "$2" <<'PY'
import json, sys
g = json.load(open(sys.argv[1]))['never_activate_guard']
absent, failed = (1, 0) if sys.argv[2] == '0' else (0, 1)
assert g['absent'] == absent and g['failed'] == failed, g
PY
  echo "PASS http=$code: $want_line"
}
run 404 0 'NEVER-ACTIVATE GUARD: checked=1 corrected=0 failed=0 absent=1'
run 500 1 'NEVER-ACTIVATE GUARD: checked=1 corrected=0 failed=1 absent=0'
run 401 1 'NEVER-ACTIVATE GUARD: checked=1 corrected=0 failed=1 absent=0'
run 403 1 'NEVER-ACTIVATE GUARD: checked=1 corrected=0 failed=1 absent=0'

# Regression: qvpWsiLdpnb55vtt (OJ ReplyJudge, held 2026-10-15) must be skipped when inactive and
# be switched off and have its automatic triggers forced disabled when active. The guard must never activate it.
t2="$(mktemp -d "${TMPDIR:-/tmp}/n8n-qvp-test.XXXXXXXX")"
trap 'rm -rf -- "$t" "$t2"' EXIT
mkdir -p "$t2/bin" "$t2/project/scripts" "$t2/project/config" "$t2/project/data" "$t2/project/core/STATE"
cp "$repo/scripts/n8n-activate.sh" "$t2/project/scripts/"
grep -E '^qvpWsiLdpnb55vtt  ' "$repo/config/never-activate.txt" > "$t2/project/config/never-activate.txt" \
  || { echo "FAIL qvpWsiLdpnb55vtt missing from config/never-activate.txt"; exit 1; }
cat > "$t2/bin/curl" <<'STUB'
#!/usr/bin/env bash
out=/dev/null; method=GET; body=""
while [ "$#" -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; -X) method="$2"; shift 2 ;; --data-binary) body="$2"; shift 2 ;; -H|-w|--data-urlencode) shift 2 ;; *) url="$1"; shift ;; esac; done
echo "$method $url" >> "$QVP_CALLS"
case "$method $url" in
  "GET "*/workflows/qvpWsiLdpnb55vtt) cat "$QVP_STATE" > "$out"; printf 200 ;;
  "PUT "*/workflows/qvpWsiLdpnb55vtt) python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); d["id"]="qvpWsiLdpnb55vtt"; d["active"]=False; json.dump(d,open(sys.argv[2],"w"))' "${body#@}" "$QVP_STATE"; cat "$QVP_STATE" > "$out"; printf 200 ;;
  "POST "*/workflows/qvpWsiLdpnb55vtt/deactivate) sed -i 's/"active": *true/"active":false/' "$QVP_STATE"; cat "$QVP_STATE" > "$out"; printf 200 ;;
  *"/activate"*) echo "ACTIVATED $url" >> "$QVP_CALLS"; printf '{}' > "$out"; printf 200 ;;
  "GET "*/workflows*) printf '{"data":[{"id":"qvpWsiLdpnb55vtt","name":"PROD-OJ-ReplyJudge-WriteVerdict-v1.1","active":%s}],"nextCursor":null}' "$QVP_ACTIVE" > "$out"; printf 200 ;;
  *) printf '{}' > "$out"; printf 599 ;;
esac
STUB
chmod +x "$t2/bin/curl"
qvp_run() {
  : > "$t2/calls"; printf '%s' "$1" > "$t2/state.json"
  (cd "$t2/project" && QVP_CALLS="$t2/calls" QVP_STATE="$t2/state.json" QVP_ACTIVE="${2:-false}" PATH="$t2/bin:$PATH" N8N_URL=https://invalid.example N8N_API_KEY=fake \
    GITHUB_RUN_ID=t2 GITHUB_RUN_ATTEMPT=1 N8N_PUBLIC_REPORT="$t2/project/data/s.json" \
    N8N_PRIVATE_REPORT="$t2/project/core/STATE/r.json" bash scripts/n8n-activate.sh) > "$t2/log" 2>&1 || true
  ! grep -q ACTIVATED "$t2/calls" || { echo "FAIL qvpWsiLdpnb55vtt was activated"; cat "$t2/calls"; exit 1; }
}
INACTIVE='{"id":"qvpWsiLdpnb55vtt","name":"PROD-OJ-ReplyJudge-WriteVerdict-v1.1","active":false,"nodes":[{"id":"n1","name":"Every 5 minutes","type":"n8n-nodes-base.scheduleTrigger","disabled":false},{"id":"n2","name":"Manual fire (webhook)","type":"n8n-nodes-base.webhook","disabled":false}],"connections":{},"settings":{}}'
qvp_run "$INACTIVE"
grep -qF 'NEVER-ACTIVATE GUARD: checked=1 corrected=1 failed=0 absent=0' "$t2/log" || { echo "FAIL qvp inactive: guard did not check it"; cat "$t2/log"; exit 1; }
grep -q '^PUT .*qvpWsiLdpnb55vtt' "$t2/calls" || { echo "FAIL qvp inactive: triggers not forced disabled (no PUT)"; cat "$t2/log" "$t2/calls"; exit 1; }
grep -qF 'never_activate_policy=1' "$t2/log" || { echo "FAIL qvp not skipped by policy"; cat "$t2/log"; exit 1; }
python3 -c 'import json,sys; n=json.load(open(sys.argv[1]))["nodes"]; assert all(x["disabled"] is True for x in n), n' "$t2/state.json" || { echo "FAIL qvp triggers not disabled"; exit 1; }
echo "PASS qvpWsiLdpnb55vtt: guard checks it, forces triggers disabled, never activates it"
ACTIVE="${INACTIVE/\"active\":false/\"active\":true}"
qvp_run "$ACTIVE" true
grep -qF 'NEVER-ACTIVATE GUARD: checked=1 corrected=1 failed=0 absent=0' "$t2/log" || { echo "FAIL qvp active: guard did not correct it"; cat "$t2/log"; exit 1; }
grep -q '^POST .*qvpWsiLdpnb55vtt/deactivate$' "$t2/calls" || { echo "FAIL qvp active: never switched off"; cat "$t2/calls"; exit 1; }
grep -qF 'never_activate_policy=1' "$t2/log" || { echo "FAIL qvp active: not skipped by policy"; cat "$t2/log"; exit 1; }
python3 -c 'import json,sys; n=json.load(open(sys.argv[1]))["nodes"]; assert all(x["disabled"] is True for x in n), n' "$t2/state.json" || { echo "FAIL qvp active: triggers not disabled"; exit 1; }
echo "PASS qvpWsiLdpnb55vtt active=true: no activate call, switched off, triggers forced disabled"

# The five OpsJuice workflows held on 2026-12-23 and 2026-12-24 stay on the list until their fixed text is judged.
for held in hmPe3xreM9DrSWNA 3pcsKsjQIGSwlpJo J3IloUaJgbH6wodE GqGjwgxsgket8IHy ltdVduSwMS5ECS1B; do
  grep -qE "^$held  " "$repo/config/never-activate.txt" || { echo "FAIL $held missing from config/never-activate.txt"; exit 1; }
done
echo "PASS the five held OpsJuice workflows are listed"

# All five start on. Each must be unpublished, read back off and named in the private report; one that refuses
# (403) or that still reads on must fail the run and be named, while the other four still go off.
FIVE="hmPe3xreM9DrSWNA 3pcsKsjQIGSwlpJo J3IloUaJgbH6wodE GqGjwgxsgket8IHy ltdVduSwMS5ECS1B"
t3="$(mktemp -d "${TMPDIR:-/tmp}/n8n-five-test.XXXXXXXX")"
trap 'rm -rf -- "$t" "$t2" "$t3"' EXIT
mkdir -p "$t3/bin" "$t3/project/scripts" "$t3/project/config" "$t3/project/data" "$t3/project/core/STATE"
cp "$repo/scripts/n8n-activate.sh" "$t3/project/scripts/"
grep -E "^(${FIVE// /|})  " "$repo/config/never-activate.txt" > "$t3/project/config/never-activate.txt"
cat > "$t3/bin/curl" <<'STUB'
#!/usr/bin/env bash
out=/dev/null; method=GET
while [ "$#" -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; -X) method="$2"; shift 2 ;; -H|-w|--data-urlencode|--data-binary) shift 2 ;; *) url="$1"; shift ;; esac; done
echo "$method $url" >> "$FIVE_DIR/calls"
id="${url%/deactivate}"; id="${id##*/}"; code=200
case "$method $url" in
  "POST "*/deactivate)
    if [ "$id" = "$REFUSES" ]; then code=403; elif [ "$id" != "$STAYS_ON" ]; then touch "$FIVE_DIR/off-$id"; fi
    printf '{}' > "$out" ;;
  "GET "*/workflows/*)
    on=true; [ ! -e "$FIVE_DIR/off-$id" ] || on=false
    printf '{"id":"%s","name":"name of %s","active":%s,"nodes":[],"connections":{},"settings":{}}' "$id" "$id" "$on" > "$out" ;;
  "GET "*/workflows*) printf '{"data":[],"nextCursor":null}' > "$out" ;;
  *) printf '{}' > "$out"; code=599 ;;
esac
printf '%s' "$code"
STUB
chmod +x "$t3/bin/curl"
five_run() {
  local label="$1" refuses="$2" stays_on="$3" want_rc="$4" rc=0
  rm -f "$t3"/off-* "$t3/calls"
  (cd "$t3/project" && FIVE_DIR="$t3" REFUSES="$refuses" STAYS_ON="$stays_on" PATH="$t3/bin:$PATH" N8N_URL=https://invalid.example N8N_API_KEY=fake \
    GITHUB_RUN_ID=t3 GITHUB_RUN_ATTEMPT=1 N8N_PUBLIC_REPORT="$t3/project/data/s.json" \
    N8N_PRIVATE_REPORT="$t3/project/core/STATE/r.json" bash scripts/n8n-activate.sh) > "$t3/log" 2>&1 || rc=$?
  [ "$rc" -eq "$want_rc" ] || { echo "FAIL five, $label: rc=$rc want $want_rc"; cat "$t3/log"; exit 1; }
  ! grep -q '/activate$' "$t3/calls" || { echo "FAIL five, $label: one was activated"; exit 1; }
  python3 - "$t3/project/core/STATE/r.json" "$refuses$stays_on" "$FIVE" <<'PY'
import json, sys
report, bad, five = json.load(open(sys.argv[1])), sys.argv[2], sys.argv[3].split()
off = {(x['id'], x['name']) for x in report['deactivated_detail']}
assert off == {(i, 'name of ' + i) for i in five if i != bad}, off
assert report['status'] == ('failure' if bad else 'success')
assert {x['id']: x['state'] for x in report['never_activate_guard']['final_state']} == {i: 'on' if i == bad else 'off' for i in five}
assert [(e['id'], e['name']) for e in report['never_activate_guard']['errors']] == ([(bad, 'name of ' + bad)] if bad else [])
PY
  echo "PASS five, $label"
}
five_run "all on, all go off and are named" "" "" 0
five_run "one unpublish refused (403): run fails and names it" J3IloUaJgbH6wodE "" 1
five_run "one still on after unpublish: run fails and names it" "" GqGjwgxsgket8IHy 1

# The two lists. A workflow that only starfire-core lists as paused is never switched on, and any difference
# between the lists, or a paused list that can't be read, fails the run. Public output carries counts only.
t4="$(mktemp -d "${TMPDIR:-/tmp}/n8n-lists-test.XXXXXXXX")"
trap 'rm -rf -- "$t" "$t2" "$t3" "$t4"' EXIT
mkdir -p "$t4/bin" "$t4/project/scripts" "$t4/project/config" "$t4/project/data" "$t4/project/core/STATE"
cp "$repo/scripts/n8n-activate.sh" "$t4/project/scripts/"
printf '# a comment\nboth111  held here and there\n' > "$t4/project/config/never-activate.txt"
cat > "$t4/bin/curl" <<'STUB'
#!/usr/bin/env bash
out=/dev/null; method=GET
while [ "$#" -gt 0 ]; do case "$1" in -o) out="$2"; shift 2 ;; -X) method="$2"; shift 2 ;; -H|-w|--data-urlencode|--data-binary) shift 2 ;; *) url="$1"; shift ;; esac; done
echo "$method $url" >> "$LISTS_DIR/calls"
case "$method $url" in
  "POST "*/activate) printf '{}' > "$out" ;;
  "GET "*/workflows/*) printf '{"id":"%s","name":"n","active":false,"nodes":[],"connections":{},"settings":{}}' "${url##*/}" > "$out" ;;
  "GET "*/workflows*) printf '{"data":[{"id":"both111","active":false,"name":"a"},{"id":"core222","active":false,"name":"b"}],"nextCursor":null}' > "$out" ;;
esac
printf 200
STUB
chmod +x "$t4/bin/curl"
lists_run() {
  local label="$1" want_rc="$2" core_only="$3" here_only="$4" activated="$5" rc=0
  rm -f "$t4/calls"
  (cd "$t4/project" && LISTS_DIR="$t4" PATH="$t4/bin:$PATH" N8N_URL=https://invalid.example N8N_API_KEY=fake \
    GITHUB_RUN_ID=t4 GITHUB_RUN_ATTEMPT=1 N8N_PUBLIC_REPORT="$t4/project/data/s.json" \
    N8N_PRIVATE_REPORT="$t4/project/core/STATE/r.json" N8N_PAUSED_LIST="$t4/paused.txt" bash scripts/n8n-activate.sh) > "$t4/log" 2>&1 || rc=$?
  [ "$rc" -eq "$want_rc" ] || { echo "FAIL lists, $label: rc=$rc want $want_rc"; cat "$t4/log"; exit 1; }
  [ "$(grep -o 'workflows/[^/]*/activate$' "$t4/calls" | cut -d/ -f2 | tr '\n' ' ')" = "$activated" ] || { echo "FAIL lists, $label: switched on the wrong ones"; cat "$t4/calls"; exit 1; }
  python3 - "$t4/project/core/STATE/r.json" "$t4/project/data/s.json" "$t4/log" "$want_rc" "$core_only" "$here_only" "$6" <<'PY'
import json, sys
private, public, log = json.load(open(sys.argv[1])), open(sys.argv[2]).read(), open(sys.argv[3]).read()
assert private['paused_lists'] == {'match': sys.argv[4] == '0', 'only_in_starfire_core': sys.argv[5].split(),
                                   'only_in_never_activate': sys.argv[6].split()}, private['paused_lists']
assert private['failure_summary'] == sys.argv[7] and 'SUMMARY: ' + sys.argv[7] in log, private['failure_summary']
assert 'core222' not in public + log and 'both111' not in public + log and 'paused_lists' not in public
PY
  echo "PASS lists, $label"
}
printf '# note\nboth111  same\n' > "$t4/paused.txt"
lists_run "same ids: run is clean, the unlisted one is switched on" 0 "" "" "core222 " "Nothing failed."
printf 'both111  same\n\ncore222  paused there only\n' > "$t4/paused.txt"
lists_run "one only in starfire-core: not switched on, run fails" 1 "core222" "" "" "Only the two paused lists differ. One named only in starfire-core was not switched on, but if it was already on it still is: add it to never-activate.txt."
printf 'core222  paused there only\n' > "$t4/paused.txt"
lists_run "different both ways: run fails and names both" 1 "core222" "both111" "" "Only the two paused lists differ. One named only in starfire-core was not switched on, but if it was already on it still is: add it to never-activate.txt."
rm -f "$t4/paused.txt"
lists_run "paused list missing: nothing is switched on, run fails" 1 "" "both111" "" "Failed: the paused list in starfire-core couldn't be read, so nothing was switched on;"
grep -q 'config/deliberately-paused-workflows.txt$' "$repo/.github/workflows/n8n-activate.yml" \
  && grep -q 'N8N_PAUSED_LIST: core/config/deliberately-paused-workflows.txt' "$repo/.github/workflows/n8n-activate.yml" \
  || { echo "FAIL the job does not load starfire-core's paused list"; exit 1; }
echo "PASS the job loads starfire-core's paused list"
