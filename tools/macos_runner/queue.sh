#!/bin/bash
# Queue, list and cancel requests for the launchd runner (runner.sh shim -> tools/macos_runner/runner.py).
#   queue.sh probe|setup|scan [options] [--wait SECONDS]   queue one request; prints its id
#   queue.sh list                                          runner heartbeat, pending and scheduled, running, recent results
#   queue.sh cancel ID|SERIES|all                          cancel pending requests; stop a running one (superscans stop
#                                                          gracefully and keep their data and report)
# Request: [--seconds N] [--gain DB] [--antenna RX2|TX/RX] [--input antenna|terminated] [--procedure suite|baseline|fullrange]
#   [--device b200|bladerf] [--bladerf-job dense-dc|survey|survey-anchor|dense-dc+survey] [--plan-args "--no-telemetry"]
#   [--overflow-probe 1] [--hopscan 1 [--hopscan-range LO-HI] [--hopscan-rate 2|4|8]]
#   [--superscan 1] [--superscan-plan sat|sat-137|sat-435|sat-137-435|sat-full|sat-s|sat-wx|sat-l|sat-amateur|sat-gnss|sat-all|custom]
#   [--superscan-bands "137-138,435-438"] (MHz, with --superscan-plan custom) [--superscan-gain auto|DB]
#   [--superscan-rate 8|4|2] [--superscan-dither KHZ] [--dwell 0.25|0.5|1|2] (seconds per hop, superscan and hopscan)
#   [--satdb-refresh 1] [--reanalyze hopscan-…|superscan-…|fullrange-…]
#   --seconds: 5-3600, up to 14400 for --superscan and --hopscan
#   [--gui start|stop [--gui-port N]]   (--gui: local browser workspace on 127.0.0.1, no SDR access)
# Schedule (runner v2): [--at TIME | --in DURATION] [--repeat N --every DURATION] [--max-late DURATION] [--timeout DURATION]
#   TIME: YYYY-MM-DD[T| ]HH:MM[:SS][Z|±HH:MM], HH:MM (next time it occurs) or @EPOCH. Without an offset it is local time
#   of the runner Mac (its time zone is read from sessions/runner.json). DURATION: N, Ns, Nm, Nh or Nd.
#   --repeat N runs N occurrences on the --every grid (missed slots are skipped and count); --max-late (default: --every
#   for a series, unlimited otherwise) skips an occurrence that cannot start in time; --timeout limits a run.
# --wait: prints the status JSON and the run log tail; exit 0 = finished OK, 1 = failed, rejected, cancelled, expired or
#   interrupted, 3 = still pending or running.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$SRC/../.." && pwd)"
SESSIONS="${SPR_SESSIONS:-$REPO/sessions}"
Q="$SESSIONS/queue"; ST="$SESSIONS/status"
usage() { sed -n '2,24p' "$0" >&2; exit 2; }
die() { echo "$*" >&2; exit 2; }
MODE="${1:-}"; [ $# -gt 0 ] && shift
case "$MODE" in probe|setup|scan|list|cancel) ;; *) usage;; esac

# Local time means the runner Mac's zone, also when queuing from another machine sharing the sessions folder.
# Never fatal: the runner replaces runner.json atomically, but a network/VM mount can briefly show it missing.
heartbeat_field() { { sed -n "s/.*\"$1\":\"\{0,1\}\([^\",}]*\).*/\1/p" "$SESSIONS/runner.json" 2>/dev/null || true; } | head -1; }
if [ -z "${TZ:-}" ]; then
  RTZ="$(heartbeat_field tz)"
  if [[ "$RTZ" =~ ^[A-Za-z0-9_+/-]{1,64}$ ]] && [ -e "/usr/share/zoneinfo/$RTZ" ]; then export TZ="$RTZ"; fi
fi
if date -d @0 +%s >/dev/null 2>&1; then
  epoch_local() { date -d "$1" +%s 2>/dev/null; }
  fmt_local() { date -d "@$1" "$2"; }
else
  epoch_local() { date -j -f '%Y-%m-%d %H:%M:%S' "$1" +%s 2>/dev/null; }
  fmt_local() { date -r "$1" "$2"; }
fi
NOW=$(date +%s)
duration() {  # N | Ns | Nm | Nh | Nd -> seconds
  local re='^([0-9]{1,7})([smhd]?)$'
  [[ "$1" =~ $re ]] || return 1
  case "${BASH_REMATCH[2]}" in m) echo $(( BASH_REMATCH[1] * 60 ));; h) echo $(( BASH_REMATCH[1] * 3600 ));;
    d) echo $(( BASH_REMATCH[1] * 86400 ));; *) echo $(( BASH_REMATCH[1] ));; esac
}
checked_local() {  # "YYYY-MM-DD HH:MM:SS" -> epoch; refuses dates that do not exist (2026-02-30) or fall in a DST gap
  local e; e="$(epoch_local "$1")" && [ -n "$e" ] && [ "$(fmt_local "$e" '+%Y-%m-%d %H:%M:%S')" = "$1" ] && echo "$e"
}
when() {  # TIME -> epoch seconds
  local s="$1" e d hm sec off sign re_at='^@([0-9]{9,11})$' re_hm='^([0-9]{1,2}):([0-9]{2})$'
  local re_full='^([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2})(:[0-9]{2})?(Z|[+-][0-9]{2}:?[0-9]{2})?$'
  if [[ "$s" =~ $re_at ]]; then echo "${BASH_REMATCH[1]}"; return 0; fi
  if [[ "$s" =~ $re_hm ]]; then
    hm="$(printf '%02d:%s:00' $(( 10#${BASH_REMATCH[1]} )) "${BASH_REMATCH[2]}")"
    d="$(fmt_local "$NOW" +%Y-%m-%d)"; e="$(checked_local "$d $hm")" || return 1
    if [ "$e" -le "$NOW" ]; then   # tomorrow: noon + 24 h is the next calendar day across DST changes
      e="$(checked_local "$d 12:00:00")" || return 1
      e="$(checked_local "$(fmt_local $(( e + 86400 )) +%Y-%m-%d) $hm")" || return 1
    fi
    echo "$e"; return 0
  fi
  [[ "$s" =~ $re_full ]] || return 1
  d="${BASH_REMATCH[1]}"; hm="${BASH_REMATCH[2]}"; sec="${BASH_REMATCH[3]:-:00}"; off="${BASH_REMATCH[4]}"
  case "$off" in
    '') checked_local "$d $hm$sec";;
    Z) e="$(TZ=UTC0 checked_local "$d $hm$sec")" && echo "$e";;
    *) e="$(TZ=UTC0 checked_local "$d $hm$sec")" || return 1
       off="${off/:/}"; sign=1; [ "${off:0:1}" = + ] || sign=-1
       echo $(( e - sign * ( 10#${off:1:2} * 3600 + 10#${off:3:2} * 60 ) ));;
  esac
}
# plist value from the runner's or queue.sh's XML (one line or Apple's indented layout)
pget() { { tr -d '\n\r\t' < "$2" | sed -n "s:.*<key>$1</key><\([a-z]*\)>\([^<]*\)</\1>.*:\2:p"; } 2>/dev/null || true; }
state_of() { sed -n 's/.*"state":"\([a-z]*\)".*/\1/p' "$1" 2>/dev/null || true; }
describe() {  # one-line summary of a request plist
  local f="$1" s
  if [ -n "$(pget gui "$f")" ]; then echo "gui $(pget gui "$f")"; return; fi
  if [ -n "$(pget reanalyze "$f")" ]; then echo "reanalyze $(pget reanalyze "$f")"; return; fi
  if [ "$(pget satdb_refresh "$f")" = 1 ]; then echo "satellite database refresh"; return; fi
  s="$(pget scan_seconds "$f")s"
  if [ "$(pget superscan "$f")" = 1 ]; then echo "superscan $(pget superscan_plan "$f")$( b="$(pget superscan_bands "$f")"; [ -z "$b" ] || echo " $b") ${s} gain $(pget superscan_gain "$f") $(pget superscan_rate "$f")MS/s"
  elif [ "$(pget hopscan "$f")" = 1 ]; then r="$(pget hopscan_range "$f")"; echo "hopscan ${r:-140-150} MHz ${s}"
  elif [ "$(pget overflow_probe "$f")" = 1 ]; then echo "overflow probe ${s}"
  elif [ "$(pget mode "$f")" = scan ]; then echo "$(pget device "$f") $(pget procedure "$f") ${s}"
  else pget mode "$f"; fi
}
local_time() { fmt_local "$1" '+%Y-%m-%d %H:%M:%S %Z'; }

if [ "$MODE" = list ]; then
  [ $# -eq 0 ] || usage
  if [ -f "$SESSIONS/runner.json" ]; then
    echo "runner: v$(heartbeat_field version) pid $(heartbeat_field pid) $(heartbeat_field state)$( n="$(heartbeat_field next_start_utc)"; [ -z "$n" ] || echo " (next start $n)") · heartbeat $(heartbeat_field utc)"
  else
    echo "runner: no heartbeat (runner v1, or v2 not started yet)"
  fi
  echo "PENDING"
  found=0
  for f in "$Q"/*.json; do
    [ -f "$f" ] || continue; found=1
    nb="$(pget not_before "$f")"; ser="$(pget series "$f")"
    printf '  %-34s %-44s %s%s\n' "$(basename "$f" .json)" "$(describe "$f")" \
      "$( [ -n "$nb" ] && echo "at $(local_time "$nb")" || echo "next")" \
      "$( [ -z "$ser" ] || echo "  [series $ser $(pget occurrence "$f")/$(pget repeat_count "$f")]")"
  done
  [ "$found" = 1 ] || echo "  (none)"
  echo "RUNNING"
  found=0
  for f in "$ST"/*.json; do
    [ -f "$f" ] && [ "$(state_of "$f")" = running ] || continue; found=1
    echo "  $(basename "$f" .json) since $(sed -n 's/.*"started_utc":"\([^"]*\)".*/\1/p' "$f")"
  done
  [ "$found" = 1 ] || echo "  (none)"
  echo "RECENT"
  # shellcheck disable=SC2012
  { ls -t "$ST"/*.json 2>/dev/null || true; } | head -12 | while IFS= read -r f; do
    s="$(state_of "$f")"; [ "$s" != running ] || continue
    r="$(sed -n 's/.*"result":"\([^"]*\)".*/\1/p' "$f" | tr ';' '\n' | grep -E '^(RESULT|SESSION)=' | sed 's#^SESSION=.*/#SESSION=#' | tr '\n' ' ')"
    why="$(sed -n 's/.*"reason":"\([^"]*\)".*/\1/p' "$f")"
    echo "  $(basename "$f" .json) $s$(sed -n 's/.*"exit":\(-\{0,1\}[0-9][0-9]*\).*/ exit=\1/p' "$f") ${r}${why}"
  done || true
  exit 0
fi

if [ "$MODE" = cancel ]; then
  [ $# -eq 1 ] || usage
  T="$1"
  [ "$T" = all ] || [[ "$T" =~ ^[A-Za-z0-9_-]{1,64}$ ]] || die "cancel: an id, a series id or all"
  mkdir -p "$Q/cancelled" "$Q/cancel" "$ST"
  n=0
  for f in "$Q"/*.json; do
    [ -f "$f" ] || continue
    id="$(basename "$f" .json)"
    if [ "$T" = all ] || [ "$id" = "$T" ] || [ "$(pget series "$f")" = "$T" ]; then
      if mv "$f" "$Q/cancelled/$id.json" 2>/dev/null; then   # atomic against the runner taking it
        printf '{"id":"%s","state":"cancelled","utc":"%s","reason":"cancelled before it started"}\n' "$id" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$ST/.$id.tmp"
        mv -f "$ST/.$id.tmp" "$ST/$id.json"; n=$(( n + 1 )); echo "cancelled $id"
      fi
    fi
  done
  running=""
  for f in "$ST"/*.json; do
    [ -f "$f" ] && [ "$(state_of "$f")" = running ] || continue
    id="$(basename "$f" .json)"
    if [ "$T" = all ] || [ "$id" = "$T" ] || grep -q "\"series\":\"$T\"" "$f"; then running="$running $id"; fi
  done
  if [ "$T" = all ]; then for id in $running; do : > "$Q/cancel/$id"; done
  else : > "$Q/cancel/$T"; fi                  # also stops later occurrences of a series
  [ -z "$running" ] || echo "stop requested:$running"
  [ "$n" -gt 0 ] || [ -n "$running" ] || { echo "nothing pending or running matches $T" >&2; exit 1; }
  exit 0
fi

SECS=30; GAIN=20; ANT=RX2; IN=antenna; PROC=suite; DEV=b200; JOB=dense-dc+survey; WAIT=0; PLANARGS=; OVP=; HOP=; SUP=; REAN=; SPLAN=; SATDB=; SGAIN=; SRATE=; SDITH=; SBANDS=; HRANGE=; HRATE=; DWELL=; GUI=; GUIPORT=
AT=; IN_S=; REPEAT=; EVERY=; MAXLATE=; TIMEOUT=
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || usage
  case "$1" in
    --seconds) SECS="$2";; --gain) GAIN="$2";; --antenna) ANT="$2";; --input) IN="$2";; --procedure) PROC="$2";;
    --device) DEV="$2";; --bladerf-job) JOB="$2";; --plan-args) PLANARGS="$2";; --overflow-probe) OVP="$2";; --hopscan) HOP="$2";;
    --superscan) SUP="$2";; --superscan-plan) SPLAN="$2";; --superscan-gain) SGAIN="$2";; --superscan-rate) SRATE="$2";;
    --superscan-dither) SDITH="$2";; --superscan-bands) SBANDS="$2";; --hopscan-range) HRANGE="$2";; --hopscan-rate) HRATE="$2";;
    --dwell) DWELL="$2";; --satdb-refresh) SATDB="$2";; --reanalyze) REAN="$2";; --gui) GUI="$2";; --gui-port) GUIPORT="$2";;
    --at) AT="$2";; --in) IN_S="$2";; --repeat) REPEAT="$2";; --every) EVERY="$2";; --max-late) MAXLATE="$2";; --timeout) TIMEOUT="$2";;
    --wait) WAIT="$2";;
    *) usage;;
  esac
  shift 2
done
LONGEST=3600; { [ "$SUP" = 1 ] || [ "$HOP" = 1 ]; } && LONGEST=14400
[[ "$SECS" =~ ^[0-9]+$ ]] && [ "$SECS" -ge 5 ] && [ "$SECS" -le "$LONGEST" ] || die "--seconds: 5-$LONGEST for this workflow"
[[ "$GAIN" =~ ^[0-9]+(\.[0-9]+)?$ ]] && awk -v g="$GAIN" 'BEGIN{exit !(g>=0 && g<=70)}' || die "--gain: 0-70"
case "$ANT" in RX2|TX/RX) ;; *) die "--antenna: RX2 or TX/RX";; esac
case "$IN" in antenna|terminated) ;; *) die "--input: antenna or terminated";; esac
case "$PROC" in suite|baseline|fullrange) ;; *) die "--procedure: suite, baseline or fullrange";; esac
case "$DEV" in b200|bladerf) ;; *) die "--device: b200 or bladerf";; esac
case "$JOB" in dense-dc|survey|survey-anchor|dense-dc+survey) ;; *) die "--bladerf-job: dense-dc, survey, survey-anchor or dense-dc+survey";; esac
[[ "$WAIT" =~ ^[0-9]+$ ]] || die "--wait: seconds"
[ -z "$GUI" ] || [[ "$GUI" =~ ^(start|stop)$ ]] || die "--gui: start or stop"
[ -z "$GUIPORT" ] || { [[ "$GUIPORT" =~ ^[0-9]{4,5}$ ]] && [ "$GUIPORT" -ge 1024 ] && [ "$GUIPORT" -le 65535 ]; } || die "--gui-port: 1024-65535"
case "$PLANARGS" in *[!A-Za-z0-9\ .=_-]*) die "--plan-args: letters, digits, space and . = _ - only";; esac
[ -z "$SGAIN" ] || [ "$SGAIN" = auto ] || { [[ "$SGAIN" =~ ^[0-9]{1,2}(\.[0-9])?$ ]] && awk -v g="$SGAIN" 'BEGIN{exit !(g<=76)}'; } || die "--superscan-gain: auto or 0-76 dB"
[ -z "$SDITH" ] || [[ "$SDITH" =~ ^[0-9]{1,4}$ ]] || die "--superscan-dither: kHz"
[ -z "$SRATE" ] || [[ "$SRATE" =~ ^(2|4|8)$ ]] || die "--superscan-rate: 2 | 4 | 8"
[ -z "$SPLAN" ] || [[ "$SPLAN" =~ ^(sat|sat-137|sat-435|sat-137-435|sat-full|sat-s|sat-wx|sat-l|sat-amateur|sat-gnss|sat-all|custom)$ ]] || die "--superscan-plan: sat | sat-137 | sat-435 | sat-137-435 | sat-full | sat-s | sat-wx | sat-l | sat-amateur | sat-gnss | sat-all | custom"
[ -z "$SBANDS" ] || { [ "${#SBANDS}" -le 400 ] && [[ "$SBANDS" =~ ^[0-9.,\;\ -]+$ ]]; } || die "--superscan-bands: MHz ranges such as 137-138,435-438"
{ [ -n "$SBANDS" ] && [ "$SPLAN" = custom ] && [ "$SUP" = 1 ]; } || { [ -z "$SBANDS" ] && [ "$SPLAN" != custom ]; } || die "--superscan-plan custom and --superscan-bands go together (with --superscan 1)"
if [ -n "$HRANGE" ]; then
  [[ "$HRANGE" =~ ^[0-9]{2,4}(\.[0-9]{1,3})?-[0-9]{2,4}(\.[0-9]{1,3})?$ ]] && awk -v r="$HRANGE" 'BEGIN{split(r,a,"-"); exit !(a[1]+0>=70 && a[1]+0<a[2]+0 && a[2]+0<=6000)}' || die "--hopscan-range: LO-HI MHz within 70-6000"
fi
[ -z "$HRATE" ] || [[ "$HRATE" =~ ^(2|4|8)$ ]] || die "--hopscan-rate: 2 | 4 | 8"
{ [ -z "$HRANGE" ] && [ -z "$HRATE" ]; } || [ "$HOP" = 1 ] || die "--hopscan-range/--hopscan-rate need --hopscan 1"
[ -z "$DWELL" ] || [[ "$DWELL" =~ ^(0\.25|0\.5|1|2)$ ]] || die "--dwell: 0.25 | 0.5 | 1 | 2 seconds"
[ -z "$DWELL" ] || [ "$SUP" = 1 ] || [ "$HOP" = 1 ] || die "--dwell needs --superscan 1 or --hopscan 1"
[ -z "$REAN" ] || [[ "$REAN" =~ ^(hopscan|superscan|fullrange)-[0-9]{8}-[0-9]{6}$ ]] || die "--reanalyze: hopscan/superscan/fullrange-YYYYMMDD-HHMMSS"
for flag in "$OVP" "$HOP" "$SUP" "$SATDB"; do [ -z "$flag" ] || [ "$flag" = 1 ] || die "boolean flags must be 1"; done
[ -z "$GUIPORT" ] || [ -n "$GUI" ] || die "--gui-port requires --gui"
OPERATIONS=0
for operation in "$GUI" "$REAN" "$OVP" "$HOP" "$SUP"; do [ -z "$operation" ] || OPERATIONS=$(( OPERATIONS + 1 )); done
[ "$OPERATIONS" -le 1 ] && { [ "$OPERATIONS" = 0 ] || [ "$MODE" = scan ]; } || die "conflicting operations"
if [ "$DEV" = bladerf ] && { [ -n "$OVP" ] || [ -n "$HOP" ] || [ -n "$SUP" ]; }; then die "unsupported device workflow"; fi

# ---- schedule
NB=; ML=; TO=; EV=
[ -z "$AT" ] || [ -z "$IN_S" ] || die "--at and --in exclude each other"
if [ -n "$AT" ]; then NB="$(when "$AT")" || die "--at: YYYY-MM-DD[T| ]HH:MM[:SS][Z|±HH:MM], HH:MM or @EPOCH (a time that exists)"; fi
if [ -n "$IN_S" ]; then d="$(duration "$IN_S")" || die "--in: N, Ns, Nm, Nh or Nd"; NB=$(( NOW + d )); fi
if [ -n "$NB" ]; then
  [ "$NB" -ge $(( NOW - 60 )) ] || die "--at: $(local_time "$NB") is in the past"
  [ "$NB" -le $(( NOW + 31 * 86400 )) ] || die "--at/--in: at most 31 days ahead"
fi
if [ -n "$REPEAT" ] || [ -n "$EVERY" ]; then
  [[ "$REPEAT" =~ ^[0-9]{1,4}$ ]] && [ "$REPEAT" -ge 2 ] && [ "$REPEAT" -le 1000 ] || die "--repeat: 2-1000 occurrences (with --every)"
  EV="$(duration "$EVERY")" && [ "$EV" -ge 60 ] && [ "$EV" -le $(( 31 * 86400 )) ] || die "--every: 1m-31d (with --repeat)"
  [ -n "$NB" ] || NB=$NOW
fi
if [ -n "$MAXLATE" ]; then ML="$(duration "$MAXLATE")" || die "--max-late: N, Ns, Nm, Nh or Nd"; [ -n "$NB" ] || die "--max-late needs --at, --in or --repeat"
elif [ -n "$EV" ]; then ML="$EV"; fi
if [ -n "$TIMEOUT" ]; then TO="$(duration "$TIMEOUT")" && [ "$TO" -ge 60 ] && [ "$TO" -le 172800 ] || die "--timeout: 1m-48h"; fi
if [ -n "$NB$TO" ] && [ "${SPR_RUNNER_CHECK:-1}" != 0 ]; then
  V="$(heartbeat_field version)"
  [[ "$V" =~ ^[0-9]+$ ]] && [ "$V" -ge 2 ] || die "scheduling and --timeout need runner v2: no v2 heartbeat in $SESSIONS/runner.json.
The launchd shim runs the checkout's runner.py; update the checkout and wait for the next start (at most 15 s)."
fi

mkdir -p "$Q" "$ST"
ID="$MODE-$(date +%Y%m%d-%H%M%S)-$$"
TMP=$(mktemp "$Q/.$ID.XXXXXX")   # random suffix: unique even for one PID per second (fresh VM shells reuse PIDs)
trap 'rm -f "$TMP"' EXIT
ID="$ID-${TMP##*.}"
TYPE=integer; case "$GAIN" in *.*) TYPE=real;; esac
{
  echo '<?xml version="1.0" encoding="UTF-8"?>'
  echo '<plist version="1.0"><dict>'
  printf '<key>mode</key><string>%s</string><key>scan_seconds</key><integer>%s</integer>\n' "$MODE" "$SECS"
  printf '<key>gain_db</key><%s>%s</%s><key>antenna</key><string>%s</string>\n' "$TYPE" "$GAIN" "$TYPE" "$ANT"
  printf '<key>input</key><string>%s</string><key>procedure</key><string>%s</string>\n' "$IN" "$PROC"
  printf '<key>device</key><string>%s</string><key>bladerf_job</key><string>%s</string>\n' "$DEV" "$JOB"
  printf '<key>queued_utc</key><integer>%s</integer>\n' "$NOW"
  [ "$OVP" != 1 ] || printf '<key>overflow_probe</key><integer>1</integer>\n'
  [ "$HOP" != 1 ] || printf '<key>hopscan</key><integer>1</integer>\n'
  [ "$SUP" != 1 ] || printf '<key>superscan</key><integer>1</integer>\n'
  [ -z "$SPLAN" ] || printf '<key>superscan_plan</key><string>%s</string>\n' "$SPLAN"
  [ -z "$SGAIN" ] || printf '<key>superscan_gain</key><string>%s</string>\n' "$SGAIN"
  [ -z "$SRATE" ] || printf '<key>superscan_rate</key><string>%s</string>\n' "$SRATE"
  [ -z "$SDITH" ] || printf '<key>superscan_dither</key><string>%s</string>\n' "$SDITH"
  [ -z "$SBANDS" ] || printf '<key>superscan_bands</key><string>%s</string>\n' "$SBANDS"
  [ -z "$HRANGE" ] || printf '<key>hopscan_range</key><string>%s</string>\n' "$HRANGE"
  [ -z "$HRATE" ] || printf '<key>hopscan_rate</key><string>%s</string>\n' "$HRATE"
  [ -z "$DWELL" ] || printf '<key>dwell</key><string>%s</string>\n' "$DWELL"
  [ "$SATDB" != 1 ] || printf '<key>satdb_refresh</key><integer>1</integer>\n'
  [ -z "$REAN" ] || printf '<key>reanalyze</key><string>%s</string>\n' "$REAN"
  [ -z "$GUI" ] || printf '<key>gui</key><string>%s</string>\n' "$GUI"
  [ -z "$GUIPORT" ] || printf '<key>gui_port</key><string>%s</string>\n' "$GUIPORT"
  [ -z "$PLANARGS" ] || printf '<key>plan_args</key><string>%s</string>\n' "$PLANARGS"
  [ -z "$NB" ] || printf '<key>not_before</key><integer>%s</integer>\n' "$NB"
  [ -z "$ML" ] || printf '<key>max_late_s</key><integer>%s</integer>\n' "$ML"
  [ -z "$TO" ] || printf '<key>timeout_s</key><integer>%s</integer>\n' "$TO"
  [ -z "$EV" ] || printf '<key>series</key><string>%s</string><key>occurrence</key><integer>1</integer><key>repeat_count</key><integer>%s</integer><key>repeat_every_s</key><integer>%s</integer>\n' "$ID" "$REPEAT" "$EV"
  echo '</dict></plist>'
} > "$TMP"
mv "$TMP" "$Q/$ID.json"   # atomic: the runner never sees a partial file
echo "$ID"
if [ -n "$NB" ] && [ "$NB" -gt $(( NOW + 1 )) ]; then
  echo "scheduled $(local_time "$NB") ($(TZ=UTC0 fmt_local "$NB" +%Y-%m-%dT%H:%M:%SZ))${EV:+; $REPEAT occurrences every $EV s}${ML:+; skipped if more than $ML s late}" >&2
fi
[ "$WAIT" -gt 0 ] || exit 0
STATUS="$ST/$ID.json"
TERMINAL='"state":"(finished|rejected|cancelled|expired|interrupted)"'
for _ in $(seq 1 "$WAIT"); do
  grep -Eq "$TERMINAL" "$STATUS" 2>/dev/null && break
  sleep 1
done
if ! grep -Eq "$TERMINAL" "$STATUS" 2>/dev/null; then echo "still pending or running: $STATUS" >&2; exit 3; fi
cat "$STATUS"
LOGF="$(sed -n 's/.*LOG=\([^;]*\);.*/\1/p' "$STATUS")"
[ -z "$LOGF" ] || [ -f "$LOGF" ] || LOGF="$SESSIONS/$(basename "$LOGF")"   # path as seen from another machine
if [ -n "$LOGF" ] && [ -f "$LOGF" ]; then grep -v '^  nei ' "$LOGF" | tail -25 || true; fi
grep -q '"exit":0[,}]' "$STATUS"
