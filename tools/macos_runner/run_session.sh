#!/bin/bash
# B200 (UHD via SoapySDR) 100-300 MHz experiment session on macOS, receive only.
#   bash tools/macos_runner/run_session.sh            (or through runner.sh / launchd)
# Environment: MODE=probe|setup|scan (default scan), SCAN_SECONDS (5-3600, up to 14400 for superscan/hopscan; default 30),
# GAIN_DB (0-70, default 20), ANTENNA (RX2 | TX/RX, default RX2),
# INPUT (antenna | terminated, default antenna; what the operator connected to the port),
# PROCEDURE (suite | baseline | fullrange, default suite):
#   fullrange: B200 70 MHz-6 GHz, SCAN_SECONDS per variant, features-on (rf-state, headroom, coverage, telemetry policy)
#             then features-off, compared by tools/fullrange_compare.py
#   suite:    the 100-300 MHz experiment suite (plan, run, analyze)
#   baseline: fixed-tune captures (110/150/190/230/270 MHz, 200 x 5 ms each, stream reopened
#             per run like the survey: continuous 100 ms blocks overflowed at 56 MS/s) for
#             soapy_power_calibration baseline/compare, plus a SHA-256 manifest
# Under the runner, REQUEST_FILE (or the newest queue/taken request) supplies INPUT/PROCEDURE,
# and the optional keys device (b200 | bladerf) and bladerf_job:
#   device=bladerf (bladeRF1 x40/x115 + XB-200, tools/bladerf/; stack and profile copied to
#   sessions/bladerf-stack/{modules,lib} and sessions/bladerf-profile/, see tools/bladerf/README.md):
#     probe: enumerate, report FPGA/firmware/LMS state against the profile
#     scan with bladerf_job dense-dc | survey | survey-anchor | dense-dc+survey (default):
#       dense-dc: per-center DC Jacobian + verification; survey: SCAN_SECONDS timed survey using the
#       session's dense DC table; survey-anchor: the same survey with anchor DC only (control)
#   probe: report every Python candidate (SoapySDR import result) and the B200 serial
#   setup: create sessions/.venv (system site-packages) with numpy scipy simplesoapy simplespectral
set -u -o pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${SPR_REPO:-$(cd "$HERE/../.." && pwd)}"
OUTDIR="${SPR_SESSIONS:-$REPO/sessions}"
mkdir -p "$OUTDIR"
REQ="${REQUEST_FILE:-}"
# Preserve typed acquisition settings so Repeat scan creates a fresh session.
# active-session names the capture the runner asks to stop gracefully on cancel or at its time limit.
save_request() {
  printf '%s\n' "$SESSION" > "$OUTDIR/active-session"
  [ ! -f "${REQ:-}" ] || cp "$REQ" "$SESSION/request.plist"
  local model_python="${PY:-}"
  [ -n "$model_python" ] || model_python="$(command -v python3)"
  PYTHONPATH="$REPO" "$model_python" -m soapypower.antenna freeze --sessions "$OUTDIR" --session "$SESSION" --input-kind "${INPUT:-unknown}" > "$SESSION/antenna-reference.log" 2>&1 || { echo "Could not freeze antenna context; inspect antenna-reference.log"; exit 1; }
}

if [ -z "$REQ" ] && [ -n "${SPR_SESSIONS:-}" ]; then REQ="$(ls -t "$OUTDIR"/queue/taken/*.json 2>/dev/null | head -1)"; fi
# One request value. plutil prints its "No value at that key path" error on stdout on some macOS releases, so only
# a successful extraction counts. Without plutil (tests, Linux) the same property list is read with plistlib.
req_field() {
  [ -n "$REQ" ] && [ -f "$REQ" ] || return 0
  local v
  if command -v plutil >/dev/null 2>&1; then
    v="$(plutil -extract "$1" raw -o - "$REQ" 2>/dev/null)" && printf '%s' "$v"
  else
    python3 -c 'import plistlib,sys
v = plistlib.load(open(sys.argv[2], "rb")).get(sys.argv[1])
if isinstance(v, bool): v = int(v)
if isinstance(v, (str, int, float)): sys.stdout.write(str(v))' "$1" "$REQ" 2>/dev/null
  fi
  return 0
}
INPUT="${INPUT:-$(req_field input)}"; INPUT="${INPUT:-antenna}"
PROCEDURE="${PROCEDURE:-$(req_field procedure)}"; PROCEDURE="${PROCEDURE:-suite}"
MODE="${MODE:-scan}"; [ "${PROBE_ONLY:-0}" = 1 ] && MODE=probe
SCAN_SECONDS="${SCAN_SECONDS:-30}"; GAIN_DB="${GAIN_DB:-20}"; ANTENNA="${ANTENNA:-RX2}"
case "$MODE" in probe|setup|scan) ;; *) echo "FEIL: MODE må være probe, setup eller scan"; exit 2;; esac
LONGEST=3600; { [ "${SUPERSCAN:-$(req_field superscan)}" = 1 ] || [ "${HOPSCAN:-$(req_field hopscan)}" = 1 ]; } && LONGEST=14400
if ! [[ "$SCAN_SECONDS" =~ ^[0-9]+$ ]] || [ "$SCAN_SECONDS" -lt 5 ] || [ "$SCAN_SECONDS" -gt "$LONGEST" ]; then echo "FEIL: SCAN_SECONDS må være 5-$LONGEST"; exit 2; fi
DWELL="${DWELL:-$(req_field dwell)}"; DWELL="${DWELL:-0.5}"
case "$DWELL" in 0.25|0.5|1|2) ;; *) echo "FEIL: dwell must be 0.25, 0.5, 1 or 2 s"; exit 2;; esac
if ! [[ "$GAIN_DB" =~ ^[0-9]+(\.[0-9]+)?$ ]] || ! awk -v g="$GAIN_DB" 'BEGIN{exit !(g>=0 && g<=70)}'; then echo "FEIL: GAIN_DB må være 0-70"; exit 2; fi
case "$ANTENNA" in RX2|TX/RX) ;; *) echo "FEIL: ANTENNA må være RX2 eller TX/RX"; exit 2;; esac
case "$INPUT" in antenna|terminated) ;; *) echo "FEIL: INPUT må være antenna eller terminated"; exit 2;; esac
case "$PROCEDURE" in suite|baseline|fullrange) ;; *) echo "FEIL: PROCEDURE må være suite, baseline eller fullrange"; exit 2;; esac
PLAN_ARGS="${PLAN_ARGS:-$(req_field plan_args)}"   # extra `experiments plan` flags, e.g. --no-telemetry
case "$PLAN_ARGS" in *[!A-Za-z0-9\ .=_-]*) echo "ERROR: plan_args contains characters outside [A-Za-z0-9 .=_-]"; exit 2;; esac
DEVICE_KIND="${DEVICE_KIND:-$(req_field device)}"; DEVICE_KIND="${DEVICE_KIND:-b200}"
BLADERF_JOB="${BLADERF_JOB:-$(req_field bladerf_job)}"; BLADERF_JOB="${BLADERF_JOB:-dense-dc+survey}"
case "$DEVICE_KIND" in b200|bladerf) ;; *) echo "FEIL: device må være b200 eller bladerf"; exit 2;; esac
case "$BLADERF_JOB" in dense-dc|survey|survey-anchor|dense-dc+survey) ;; *) echo "FEIL: bladerf_job ukjent"; exit 2;; esac
for v in DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH; do s="SPR_$v"; if [ -n "${!s:-}" ]; then export "$v=${!s}"; fi; done
STAMP="$(date +%Y%m%d-%H%M%S)"
LOG="$OUTDIR/run-$STAMP.log"
LAST="$OUTDIR/last-run.env"
# The logger ignores the runner's TERM/INT/HUP: it must outlive this shell, or the shell's next write after a group
# signal kills it with SIGPIPE before on_signal records the result (seen as exit -13 with an empty result).
exec > >(trap '' TERM INT HUP; exec tee "$LOG") 2>&1
finish() { { echo "STAMP=$STAMP"; echo "LOG=$LOG"; echo "INPUT=$INPUT"; echo "PROCEDURE=$PROCEDURE"; echo "$1"; } > "$LAST"; }
# The runner stops a request by signalling its process group (cancel, time limit, logout). Record that and exit; the
# supervisor finalizes its own manifest. PHASE says whether acquisition or the report was interrupted.
PHASE=setup
on_signal() { trap '' TERM INT HUP PIPE; finish "${SESSION:+SESSION=$SESSION
}RESULT=terminated;PHASE=$PHASE"; echo "== stopped by a signal during $PHASE${SESSION:+ ($SESSION)}"; exit 143; }
SESSION=""
trap on_signal TERM INT HUP
# Acquisitions refuse to start without room for raw data (SPR_MIN_FREE_MB, default 2048).
disk_check() {  # disk_check [MB the acquisition will write]: refuse below that plus the SPR_MIN_FREE_MB reserve
  local free need=$(( ${1:-0} + ${SPR_MIN_FREE_MB:-2048} )); free="$(df -Pk "$OUTDIR" 2>/dev/null | awk 'NR==2{print int($4/1024)}')"
  if [ -n "$free" ] && [ "$free" -lt "$need" ]; then
    echo "FEIL: only $free MB free in $OUTDIR (need $need MB: ${1:-0} MB raw data + ${SPR_MIN_FREE_MB:-2048} MB reserve)"
    [ -z "$SESSION" ] || echo "not started: $free MB free, $need MB needed (${1:-0} MB estimated raw data)" >> "$SESSION/result.txt"
    finish "${SESSION:+SESSION=$SESSION
}RESULT=low_disk;FREE_MB=$free;NEED_MB=$need"; exit 1
  fi
}
echo "== soapy_power $MODE $STAMP  repo=$REPO  $(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null) $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null)"
echo "   scan_seconds=$SCAN_SECONDS gain_db=$GAIN_DB antenna=$ANTENNA input=$INPUT procedure=$PROCEDURE device=$DEVICE_KIND  PATH=$PATH"

# Hold the whole session awake, including setup, calibration, recovery and report generation.
if [ "$MODE" = scan ] && [ "$(uname -s)" = Darwin ]; then
  /usr/bin/caffeinate -i -s -w "$$" &
  AWAKE_PID=$!
  trap 'kill "$AWAKE_PID" 2>/dev/null || true' EXIT
fi

# ---- report helper: analysis of a hop-scan / superscan session (never changes a scan result; needs numpy+scipy+matplotlib)
report() {  # report <analyzer.py> <scan.jsonl> <session dir> <tag> [extra args...]
  local an="$1" src="$2" ses="$3" tag="$4"; shift 4; PHASE=report
  RPY=""; for cand in "$PY" /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    MPLBACKEND=Agg "$cand" -c 'import numpy, scipy.ndimage, matplotlib.pyplot' >/dev/null 2>&1 && { RPY="$cand"; break; }; done
  ARC=skipped; local t1; t1=$(date +%s)
  if [ -n "$RPY" ] && [ -s "$src" ]; then
    MPLBACKEND=Agg "$RPY" "$REPO/tools/$an" "$src" "$ses/analysis" --tag "$tag" "$@" > "$ses/analysis.log" 2>&1; ARC=$?
  fi
  echo "${tag}_report exit=$ARC via=${RPY:-none} files=$(ls "$ses/analysis" 2>/dev/null | wc -l | tr -d ' ') seconds=$(( $(date +%s) - t1 ))" | tee -a "$ses/result.txt"
}

report_set() {
  local ses="$1"; PHASE=report
  MPLBACKEND=Agg "$PY" "$REPO/tools/analyze_scan_set.py" "$ses/analysis" "$ses" > "$ses/analysis.log" 2>&1; ARC=$?
  echo "superscan_report exit=$ARC" | tee -a "$ses/result.txt"
}

# ---- Local browser workspace (request key gui = start | stop, optional gui_port, default 8765). File-only:
# no SDR bindings, discovery or device opens. The server runs in its own session so it outlives this launchd job
# (launchd ends the job's process group), binds 127.0.0.1 only and is recorded in $OUTDIR/gui.pid / gui.log.
GUI_ACTION="$(req_field gui)"
if [ -n "$GUI_ACTION" ]; then
  GUI_PORT="$(req_field gui_port)"; GUI_PORT="${GUI_PORT:-8765}"
  if ! [[ "$GUI_PORT" =~ ^[0-9]{4,5}$ ]] || [ "$GUI_PORT" -lt 1024 ] || [ "$GUI_PORT" -gt 65535 ]; then
    finish "RESULT=gui_bad_port"; exit 2
  fi
  GPY=""
  for candidate in "$OUTDIR/.venv/bin/python" "$OUTDIR"/.venv-*/bin/python /opt/homebrew/bin/python3 python3; do
    if "$candidate" -c 'import sys;sys.exit(sys.version_info < (3,9))' >/dev/null 2>&1; then GPY="$candidate";break;fi
  done
  [ -n "$GPY" ] || { finish "RESULT=gui_needs_python_3_9";exit 1; }
  GUI_RESULT=$(PYTHONPATH="$REPO" "$GPY" -m soapypower.gui_service "$GUI_ACTION" --repo "$REPO" --sessions "$OUTDIR" --port "$GUI_PORT")
  GUI_RC=$?
  if [ "$GUI_RC" != 0 ]; then finish "RESULT=gui_failed";exit "$GUI_RC";fi
  GUI_STATE=$(printf '%s' "$GUI_RESULT" | "$GPY" -c 'import json,sys;print(json.load(sys.stdin)["state"])')
  echo "$GUI_RESULT"
  finish "RESULT=$GUI_STATE;URL=http://127.0.0.1:$GUI_PORT"
  exit 0
fi

# Reanalysis is CPU/file-only. Dispatch before SDR bindings, discovery or device opens.
REAN="$(req_field reanalyze)"
if [ -n "$REAN" ]; then
  if ! [[ "$REAN" =~ ^(hopscan|superscan|fullrange)-[0-9]{8}-[0-9]{6}$ ]]; then
    finish "RESULT=reanalyze_bad_name"; exit 2
  fi
  SESSION="$OUTDIR/$REAN"
  unset PYTHONPATH SOAPY_SDR_PLUGIN_PATH
  PY=""; IMPORTS='import numpy, scipy.ndimage, matplotlib.pyplot'
  [ ! -f "$SESSION/captures.json" ] || IMPORTS="$IMPORTS, reportlab, pypdf"
  case "$REAN" in fullrange-*) IMPORTS="$IMPORTS, pypdf";; esac
  for candidate in "$OUTDIR/.venv/bin/python" "$OUTDIR"/.venv*/bin/python /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3 python3; do
    if MPLBACKEND=Agg "$candidate" -c "$IMPORTS" >/dev/null 2>&1; then PY="$candidate"; break; fi
  done
  if [ -z "$PY" ]; then
    finish "SESSION=$SESSION
RESULT=reanalyze_missing_analysis_dependencies"; exit 1
  fi
  export PYTHONPATH="$REPO"
  case "$REAN" in
    superscan-*) if [ -f "$SESSION/captures.json" ]; then report_set "$SESSION"
                 else report analyze_superscan.py "$SESSION/superscan.jsonl" "$SESSION" superscan --bands "$SESSION/bands.json"; fi;;
    fullrange-*) MPLBACKEND=Agg "$PY" "$REPO/tools/report_auto.py" "$SESSION" > "$SESSION/report.log" 2>&1; ARC=$?;;
    hopscan-*) RAW="$(find "$SESSION" -maxdepth 1 -name 'scan_*.jsonl' | sort | head -1)"; report analyze_hopscan.py "${RAW:-$SESSION/scan_140_150.jsonl}" "$SESSION" hopscan;;
  esac
  finish "SESSION=$SESSION
RESULT=reanalyze_$ARC"
  [ "$ARC" = 0 ] && exit 0 || exit 1
fi

fresh_within() {  # fresh_within FILE HOURS: true when FILE exists and is younger than HOURS (0 = never fresh)
  [ "$2" -gt 0 ] && [ -f "$1" ] && [ $(( $(date +%s) - $(stat -f %m "$1" 2>/dev/null || stat -c %Y "$1" 2>/dev/null || echo 0) )) -lt $(( $2 * 3600 )) ]
}
catalog_refresh() {  # the locator's wide catalogue (CelesTrak active + last 30 days); optional, never fails a refresh
  if fresh_within "$OUTDIR/catalog/meta.json" "${1:-0}"; then echo "catalogue fresh (< ${1} h)"; return 0; fi
  "$PY" "$REPO/tools/satdb.py" catalog "$OUTDIR/catalog" > "$OUTDIR/catalog-refresh.log" 2>&1
  echo "catalogue refresh exit=$? objects=$(grep -o '"catalog_count": [0-9]*' "$OUTDIR/catalog/meta.json" 2>/dev/null | grep -o '[0-9]*$')"
  return 0
}
satdb_refresh() {  # satdb_refresh [max_age_hours]: refresh $OUTDIR/satdb when missing or older than max_age_hours
  local age=${1:-0} meta="$OUTDIR/satdb/meta.json"
  catalog_refresh "$age"
  if fresh_within "$meta" "$age"; then
    echo "satdb fresh (< ${age} h)"; return 0; fi
  "$PY" -c 'import sgp4' >/dev/null 2>&1 || "$PY" -m pip install --quiet sgp4 >/dev/null 2>&1
  "$PY" "$REPO/tools/satdb.py" refresh "$OUTDIR/satdb" > "$OUTDIR/satdb-refresh.log" 2>&1; local rc=$?
  echo "satdb refresh exit=$rc sgp4=$("$PY" -c 'import sgp4; print(sgp4.__version__)' 2>/dev/null || echo missing) tle=$(grep -o '"tle_count": [0-9]*' "$OUTDIR/satdb/meta.json" 2>/dev/null | grep -o '[0-9]*$')"
  return $rc
}
# The satellite database refresh is network/file-only: no SDR bindings, discovery or receiver (works without the B200).
if [ "$(req_field satdb_refresh)" = 1 ]; then
  unset PYTHONPATH SOAPY_SDR_PLUGIN_PATH
  PY=""
  for candidate in "$OUTDIR/.venv/bin/python" "$OUTDIR"/.venv-*/bin/python /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3 python3; do
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then PY="$candidate"; break; fi
  done
  [ -n "$PY" ] || { finish "RESULT=satdb_refresh_needs_python_3_9"; exit 1; }
  satdb_refresh 0 | tee -a "$LOG"; SRC=${PIPESTATUS[0]}
  finish "SESSION=$OUTDIR/satdb
RESULT=satdb_refresh_$SRC"
  exit "$SRC"
fi

# Typed expert jobs reuse the selected native stack. Offline work bypasses
# all device discovery; generic drivers retain the explicitly configured stack.
EXPERT="$(req_field expert)"
expert_run() {
  PYTHONPATH="$REPO${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m soapypower.gui_jobs --repo "$REPO" --sessions "$OUTDIR" --request "$REQ"
  exit $?
}
if [ -n "$EXPERT" ]; then
  PY=""
  for candidate in "$OUTDIR/.venv/bin/python" "$OUTDIR"/.venv-*/bin/python /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3 python3; do
    if "$candidate" -c 'import numpy, scipy, matplotlib' >/dev/null 2>&1; then PY="$candidate"; break; fi
  done
  [ -n "$PY" ] || { finish "RESULT=expert_missing_dependencies"; exit 1; }
  EXPERT_KIND=$(PYTHONPATH="$REPO" "$PY" -c 'import json,sys; from soapypower.gui_jobs import plan; p=plan(json.loads(sys.argv[1]),sys.argv[2]);print(p["runtime"] if p["hardware"] else "offline")' "$EXPERT" "$OUTDIR") || exit 2
  case "$EXPERT_KIND" in
    offline) expert_run;;
    generic) :;;
    b200|bladerf) DEVICE_KIND="$EXPERT_KIND";;
    *) finish "RESULT=expert_invalid_runtime";exit 2;;
  esac
fi

# ---- Homebrew 0.8-ABI stack. `brew upgrade` moves /opt/homebrew/opt/soapysdr to 0.9 (Python 3.15 bindings,
# modules0.9) but keeps the superseded 0.8 keg until `brew cleanup`. Modules built for 0.8 (SoapyUHD,
# SoapyBladeRF) name libSoapySDR.0.8 by its opt path; dyld resolves it by leaf name through
# DYLD_LIBRARY_PATH, and the keg's own site-packages supply matching Python bindings. DYLD_* is only ever
# exported from bash, never passed through env(1) or /bin/sh arguments: SIP strips it there.
KEG08=()
for k in $(ls -d /opt/homebrew/Cellar/soapysdr/0.8* "$HOME"/.homebrew/Cellar/soapysdr/0.8* 2>/dev/null | sort -r); do
  [ -f "$k/lib/libSoapySDR.0.8.dylib" ] && KEG08+=("$k")
done
UHDLIBS=""
for d in $(ls -d /opt/homebrew/Cellar/uhd/*/lib "$HOME"/.homebrew/Cellar/uhd/*/lib 2>/dev/null | sort -r); do UHDLIBS="$UHDLIBS${UHDLIBS:+:}$d"; done
echo "   soapysdr 0.8 keg: ${KEG08[*]+${KEG08[*]}}  uhd keg libs: ${UHDLIBS:-none}"
keg_site() { [ -f "$1/lib/python$2/site-packages/SoapySDR.py" ] && echo "$1/lib/python$2/site-packages"; }
# in_env SITE DYLD PLUGIN IMAGES -- command...: run with exactly that SoapySDR environment (subshell)
in_env() {
  ( site="$1"; dyl="$2"; plug="$3"; img="$4"; shift 5
    unset PYTHONPATH SOAPY_SDR_PLUGIN_PATH
    if [ -n "$site" ]; then export PYTHONPATH="$site"; fi
    if [ -n "$dyl" ]; then export DYLD_LIBRARY_PATH="$dyl${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"; fi
    if [ -n "$plug" ]; then export SOAPY_SDR_PLUGIN_PATH="$plug"; fi
    if [ -n "$img" ]; then export UHD_IMAGES_DIR="$img"; fi
    "$@" )
}

# A generic expert receiver selects bindings by import, without requiring a
# B200 or probing an unrelated receiver. Explicitly configured stacks win.
if [ "${EXPERT_KIND:-}" = generic ]; then
  GPY=""; GSITE=""; GDYLD=""; GPLUGIN=""
  for candidate in "$OUTDIR"/.venv*/bin/python /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3 python3; do
    [ -x "$candidate" ] || continue
    ver="$("$candidate" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)" || continue
    for k in "" ${KEG08[@]+"${KEG08[@]}"}; do
      site=""; dyl=""; plug="${SOAPY_SDR_PLUGIN_PATH:-}"
      if [ -n "$k" ]; then site="$(keg_site "$k" "$ver")"; [ -n "$site" ] || continue; dyl="$k/lib"; plug="$k/lib/SoapySDR/modules0.8"; fi
      if in_env "$site" "$dyl" "$plug" "" -- "$candidate" -c 'import SoapySDR, numpy, simplesoapy, simplespectral' >/dev/null 2>&1; then
        GPY="$candidate"; GSITE="$site"; GDYLD="$dyl"; GPLUGIN="$plug"; break 2
      fi
    done
  done
  [ -n "$GPY" ] || { finish "RESULT=expert_no_configured_soapy_stack"; exit 1; }
  PY="$GPY"
  export PYTHONPATH="$REPO${GSITE:+:$GSITE}"
  [ -z "$GDYLD" ] || export DYLD_LIBRARY_PATH="$GDYLD${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
  [ -z "$GPLUGIN" ] || export SOAPY_SDR_PLUGIN_PATH="$GPLUGIN"
  expert_run
fi

if [ "$DEVICE_KIND" = bladerf ]; then
  # ---- bladeRF1 + XB-200 (receive only): patched SoapyBladeRF module + its libbladeRF from sessions/
  STACK="$OUTDIR/bladerf-stack"; PROF="$OUTDIR/bladerf-profile"
  for f in "$STACK/modules/libbladeRFSupport.so" "$STACK/lib/libbladeRF.2.dylib" "$PROF/receiver-profile-final.json" \
           "$PROF/validated-full-grid-profile.json" "$PROF/schedule-selection.json"; do
    [ -f "$f" ] || { echo "FEIL: mangler $f (se tools/bladerf/README.md)"; finish "RESULT=bladerf_stack_missing"; exit 1; }
  done
  unset PYTHONPATH
  PY=""; BSITE=""; BDYLD=""
  BTEST='import SoapySDR, numpy, simplesoapy, simplespectral
print("RESULT", SoapySDR.getAPIVersion(), len(SoapySDR.Device.enumerate("driver=bladerf")))'
  for v in "$OUTDIR"/.venv*/bin/python /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3; do
    [ -x "$v" ] || continue
    ver="$("$v" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)" || continue
    for k in "" ${KEG08[@]+"${KEG08[@]}"}; do
      site=""; dyl="$STACK/lib"
      if [ -n "$k" ]; then site="$(keg_site "$k" "$ver")"; [ -n "$site" ] || continue; dyl="$STACK/lib:$k/lib"; fi
      diag="$(in_env "$site" "$dyl" "$STACK/modules" "" -- "$v" -c "$BTEST" 2>&1)"
      out="$(printf '%s\n' "$diag" | grep '^RESULT' | tail -1)"
      read -r tag api nfound <<< "${out:-RESULT - 0}"
      echo "  $([ "${nfound:-0}" -gt 0 ] 2>/dev/null && echo 'OK  ' || echo 'nei ') $v py$ver ${site:+[+$site]} api=$api bladerf=$nfound"
      [ "${nfound:-0}" -gt 0 ] 2>/dev/null || printf '%s\n' "$diag" | grep -iE 'error|not loaded|dlopen|no module|reason' | head -3 | cut -c1-240 | sed 's/^/        /'
      if [ "${nfound:-0}" -gt 0 ] 2>/dev/null; then PY="$v"; BSITE="$site"; BDYLD="$dyl"; break 2; fi
    done
  done
  [ -n "$PY" ] || { echo "FEIL: ingen Python/SoapySDR 0.8-kombinasjon laster bladeRF-modulen og ser enheten"; finish "RESULT=no_python"; exit 1; }
  export SOAPY_SDR_PLUGIN_PATH="$STACK/modules"
  export DYLD_LIBRARY_PATH="$BDYLD${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
  export PYTHONPATH="$REPO:$REPO/tools/bladerf${BSITE:+:$BSITE}"
  [ -z "$EXPERT" ] || { disk_check; expert_run; }
  SERIAL="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["serial"])' "$PROF/receiver-profile-final.json")"
  BDEV="driver=bladerf,serial=$SERIAL,xb200=custom"
  echo "python: $PY ($("$PY" --version 2>&1))  SOAPY_SDR_PLUGIN_PATH=$SOAPY_SDR_PLUGIN_PATH  DYLD_LIBRARY_PATH=$DYLD_LIBRARY_PATH"
  echo "device: $BDEV  job: $BLADERF_JOB"
  "$PY" - "$BDEV" "$PROF/receiver-profile-final.json" <<'PYEOF'
import json, sys, SoapySDR
args, profile = sys.argv[1], json.load(open(sys.argv[2]))
found = [dict(d) for d in SoapySDR.Device.enumerate('driver=bladerf')]
print('modules:', list(SoapySDR.listModules()))
print('enumerated:', found)
if not any(d.get('serial') == profile['serial'] for d in found):
    sys.exit('FEIL: fant ikke bladeRF ' + profile['serial'])
dev = SoapySDR.Device(args)
info = dict(dev.getHardwareInfo())
print('hardware_info:', json.dumps(info))
state = info.get('lms_dc_state_at_open')
print('lms_state:', state, 'profile:', profile['lms_state_at_fit'], 'MATCH' if state == profile['lms_state_at_fit'] else 'DIFFERS')
del dev
sys.exit(0 if state == profile['lms_state_at_fit'] else 3)
PYEOF
  PROBE=$?
  if [ "$MODE" != scan ] || [ $PROBE -ne 0 ]; then
    finish "RESULT=$([ $PROBE -eq 0 ] && echo bladerf_probe_ok || echo bladerf_probe_exit_$PROBE);SERIAL=$SERIAL"
    echo "== bladerf probe exit $PROBE"; exit $PROBE
  fi
  disk_check
  SESSION="$OUTDIR/bladerf-$STAMP"; mkdir -p "$SESSION"; save_request
  TABLE=""; RC=0
  if [ "$BLADERF_JOB" = dense-dc ] || [ "$BLADERF_JOB" = dense-dc+survey ]; then
    "$PY" "$REPO/tools/bladerf/bladerf_dense_dc.py" --device "$BDEV" --profile-dir "$PROF" --output "$SESSION/dense-dc"; RC=$?
    echo "== dense-dc exit $RC"
    TABLE="$SESSION/dense-dc/dc-table-dense.json"
  fi
  if [ $RC -eq 0 ] && [ "$BLADERF_JOB" != dense-dc ]; then
    if [ "$BLADERF_JOB" = survey ]; then TABLE="$(ls -t "$OUTDIR"/bladerf-*/dense-dc/dc-table-dense.json 2>/dev/null | head -1)"; fi
    if [ "$BLADERF_JOB" != survey-anchor ] && [ -n "$TABLE" ]; then
      "$PY" "$REPO/tools/bladerf/bladerf_scan.py" --device "$BDEV" --profile-dir "$PROF" --duration "$SCAN_SECONDS" \
        --output "$SESSION/survey" --dc-table "$TABLE"; RC=$?
      echo "== survey exit $RC (dense DC: $TABLE)"
    else
      "$PY" "$REPO/tools/bladerf/bladerf_scan.py" --device "$BDEV" --profile-dir "$PROF" --duration "$SCAN_SECONDS" \
        --output "$SESSION/survey"; RC=$?
      echo "== survey exit $RC (anchor DC only)"
    fi
  fi
  finish "SESSION=$SESSION
RESULT=$([ $RC -eq 0 ] && echo "done" || echo failed_$RC)"
  echo "== ferdig: $SESSION"
  exit $RC
fi

# ---- 1+2. find a Python + site-packages + SoapySDR module dir that enumerates the B200
# Inherited PYTHONPATH is dropped: a site-packages of another Python version breaks imports.
echo "   inherited PYTHONPATH=${PYTHONPATH:-<unset>} SOAPY_SDR_PLUGIN_PATH=${SOAPY_SDR_PLUGIN_PATH:-<unset>} (ignored)"
unset PYTHONPATH SOAPY_SDR_PLUGIN_PATH
# SoapySDR searches $SOAPY_SDR_ROOT/lib/SoapySDR/modules<ABI> before SOAPY_SDR_PLUGIN_PATH. Point the root at
# an empty directory so the installed stock SoapyUHD cannot shadow the patched module in sessions/b200-stack/modules
# (duplicate "uhd" registrations are rejected by the stock module loading first).
SOAPY_SDR_ROOT="$OUTDIR/.soapy-sdr-root"; mkdir -p "$SOAPY_SDR_ROOT"; export SOAPY_SDR_ROOT
CANDIDATES=()
for v in "$OUTDIR"/.venv*/bin/python; do [ -x "$v" ] && CANDIDATES+=("$v"); done
for exe in "${SOAPY_POWER:-}" "$(command -v soapy_power 2>/dev/null || true)"; do
  if [ -n "$exe" ] && [ -f "$exe" ]; then CANDIDATES+=("$(head -1 "$exe" | sed -n 's/^#! *//p' | awk '{print ($1 ~ /env$/) ? $2 : $1}')"); fi
done
for dir in /opt/local/bin /usr/local/bin /opt/homebrew/bin "$HOME/.homebrew/bin" "$HOME/.venv/bin"; do
  for minor in 9 10 11 12 13 14; do [ -x "$dir/python3.$minor" ] && CANDIDATES+=("$dir/python3.$minor"); done
  [ -x "$dir/python3" ] && CANDIDATES+=("$dir/python3")
done
for p in /opt/local/Library/Frameworks/Python.framework/Versions/*/bin/python3 /Library/Frameworks/Python.framework/Versions/*/bin/python3 "$HOME"/.pyenv/versions/*/bin/python3 /usr/bin/python3; do [ -x "$p" ] && CANDIDATES+=("$p"); done
# sessions/b200-stack: a SoapyUHD module (e.g. patches/soapyuhd-native-telemetry.patch built against the
# installed Homebrew UHD 4.x + SoapySDR ABI) and the FPGA/firmware images of that UHD version (UHD_IMAGES_DIR).
B200STACK="$OUTDIR/b200-stack"
MODDIRS=()
for d in "$B200STACK/modules" \
         /usr/local/lib/SoapySDR/modules0.9 /opt/local/lib/SoapySDR/modules0.9 /opt/homebrew/lib/SoapySDR/modules0.9 "$HOME/.homebrew/lib/SoapySDR/modules0.9" \
         /usr/local/lib/SoapySDR/modules0.8 /opt/local/lib/SoapySDR/modules0.8 /opt/homebrew/lib/SoapySDR/modules0.8 "$HOME/.homebrew/lib/SoapySDR/modules0.8"; do
  [ -d "$d" ] && MODDIRS+=("$d")
done
images_for() { if [ "$1" = "$B200STACK/modules" ] && [ -d "$B200STACK/images" ]; then echo "$B200STACK/images"; fi; }
UHD_TEST='import SoapySDR
mods = list(SoapySDR.listModules())
native = False
for path in mods:
    try:
        with open(path, "rb") as stream:
            native = native or b"SOAPY_POWER_RX_CHAIN_V1" in stream.read()
    except OSError:
        pass
found = [dict(d) for d in SoapySDR.Device.enumerate("driver=uhd")]
b2 = [d for d in found if "b200" in " ".join(map(str, d.values())).lower()]
print("RESULT", SoapySDR.getAPIVersion(), len(mods), len(found), b2[0].get("serial", "-") if len(b2) == 1 else "-", int(native))'
PY=""; SDRPATH=""; PLUGIN=""; SDRDYLD=""; IMAGES=""; SERIAL=""; NATIVE=0; SEEN=" "
# USB view of the receiver (macOS IORegistry): Ettus 0x2500, NI 0x3923, Cypress FX3 bootloader 0x04b4:0x00f3.
usb_b200() {
  [ "$(uname -s)" = Darwin ] || return 0
  ioreg -p IOUSB -l -w 0 2>/dev/null | awk '
    function flush() { if (name == "" || name == "Unknown") name = (v == 9472 && p == 32) ? "B200/B210" : (v == 9472 && p == 33) ? "B200mini" : (v == 9472 && p == 34) ? "B205mini" : (v == 1204 && p == 243) ? "FX3 bootloader (no firmware)" : name
                       if (v == 9472 || v == 14627 || (v == 1204 && p == 243))
                         printf "%s%04x:%04x %s%s%s", (n++ ? ", " : ""), v, p, name, (sn != "" ? " serial " sn : ""), (sp != "" ? " " sp : "");
                       v = p = -1; name = sn = sp = "" }
    BEGIN { v = p = -1 }
    /\+-o / { flush(); name = $0; sub(/.*\+-o /, "", name); sub(/@.*/, "", name) }
    /"idVendor" = / { v = $NF + 0 }
    /"idProduct" = / { p = $NF + 0 }
    /"(USB Serial Number|kUSBSerialNumberString)" = / { sn = $NF; gsub(/"/, "", sn) }
    /"(USB Product Name|kUSBProductString)" = / { name = $0; sub(/.*" = "/, "", name); sub(/".*/, "", name) }
    /"Device Speed" = / { split("low full high super super+", s, " "); sp = "speed " s[$NF + 1] }
    END { flush() }' | tr ';=' ',:'
}
# Programs that could hold the B200 (UHD opens it exclusively); this GUI never opens an SDR.
sdr_holders() {
  ps -axww -o pid=,command= 2>/dev/null | grep -E '[s]oapypower|[s]oapy_power|[u]hd_(fft|usrp_probe|rx_|find)|[g]qrx|[g]nuradio|[S]DRangel|[s]drpp|[C]ubicSDR|[S]oapySDRUtil' |
    grep -v 'soapypower[.]gui' | grep -v "^ *$$ " | head -5 | cut -c1-120 | tr ';=\n' ',: ' | sed 's/ *$//'
}
try_stack() {  # try_stack PY SITE DYLD PLUGINS IMAGES LABEL: set PY..SERIAL when this exact combination sees one B200
  local out tag api nmods nfound serial native
  out="$(in_env "$2" "$3" "$4" "$5" -- "$1" -c "$UHD_TEST" 2>&1 | grep '^RESULT' | tail -1)"
  read -r tag api nmods nfound serial native <<< "${out:-RESULT ? ? ? - 0}"
  echo "  $([ "$serial" != - ] && echo 'OK  ' || echo 'nei ') $6 $1 ${2:+[+$2]} ${3:+[dyld keg]} ${4:+[plugins $4]} api=$api moduler=$nmods uhd-enheter=$nfound b200=$serial native=${native:-0}"
  [ "$serial" != - ] && [ -n "$serial" ] || return 1
  PY="$1"; SDRPATH="$2"; SDRDYLD="$3"; PLUGIN="$4"; IMAGES="$5"; SERIAL="$serial"; NATIVE="${native:-0}"
}
USB="$(usb_b200)"
echo "   usb: ${USB:-no Ettus/NI device listed by macOS}"
# Last working combination first (seconds instead of a full search). A B200 that is on USB but not yet enumerable
# (re-enumerating after a firmware load or a previous session) gets two more tries.
STACKCACHE="$OUTDIR/.b200-stack.env"
if [ "$DEVICE_KIND" = b200 ] && [ -f "$STACKCACHE" ]; then
  C_PY=""; C_SITE=""; C_DYLD=""; C_PLUG=""; C_IMG=""
  while IFS='=' read -r k v; do
    case "$k" in PY) C_PY="$v";; SITE) C_SITE="$v";; DYLD) C_DYLD="$v";; PLUGINS) C_PLUG="$v";; IMAGES) C_IMG="$v";; esac
  done < "$STACKCACHE"
  if [ -x "$C_PY" ] && { [ -z "$C_SITE" ] || [ -d "$C_SITE" ]; } && { [ -z "$C_PLUG" ] || [ -d "$C_PLUG" ]; } && { [ -z "$C_IMG" ] || [ -d "$C_IMG" ]; }; then
    for TRY in 1 2 3; do
      try_stack "$C_PY" "$C_SITE" "$C_DYLD" "$C_PLUG" "$C_IMG" "cached(try $TRY)" && break
      [ -n "$USB" ] && [ "$TRY" -lt 3 ] || break
      sleep 4
    done
  fi
  # A cache written before the telemetry adapter existed must not keep hiding sessions/b200-stack/modules.
  if [ -n "$PY" ] && [ "${NATIVE:-0}" != 1 ] && [ -d "$B200STACK/modules" ] && [ "$PLUGIN" != "$B200STACK/modules" ]; then
    echo "  cached stack has no native telemetry extension; trying $B200STACK/modules first"
    PY=""; SDRPATH=""; SDRDYLD=""; PLUGIN=""; IMAGES=""; SERIAL=""; NATIVE=0
  fi
fi
[ -n "$PY" ] || for c in ${CANDIDATES[@]+"${CANDIDATES[@]}"}; do
  [ -n "$c" ] || continue
  real="$(command -v "$c" 2>/dev/null || true)"; [ -n "$real" ] || continue
  case "$SEEN" in *" $real "*) continue;; esac; SEEN="$SEEN$real "
  ver="$("$real" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)" || { echo "  $real: starter ikke"; continue; }
  SITES=("|")
  for d in /usr/local/lib/python$ver/site-packages /opt/homebrew/lib/python$ver/site-packages "$HOME/.homebrew/lib/python$ver/site-packages" /opt/local/lib/python$ver/site-packages; do [ -d "$d" ] && SITES+=("$d|"); done
  for k in ${KEG08[@]+"${KEG08[@]}"}; do ks="$(keg_site "$k" "$ver")"; [ -n "$ks" ] && SITES+=("$ks|$k/lib${UHDLIBS:+:$UHDLIBS}"); done
  for pair in "${SITES[@]}"; do
    extra="${pair%%|*}"; dyl="${pair#*|}"
    imp="$(in_env "$extra" "$dyl" "" "" -- "$real" -c 'import SoapySDR;print("ok", SoapySDR.getAPIVersion(), SoapySDR.__file__)' 2>&1 | tail -1)"
    case "$imp" in ok*) ;; *) echo "  nei  $real py$ver ${extra:+[+$extra]} $imp"; continue;; esac
    for plug in ${MODDIRS[@]+"${MODDIRS[@]}"}; do
      img="$(images_for "$plug")"
      out="$(in_env "$extra" "$dyl" "$plug" "$img" -- "$real" -c "$UHD_TEST" 2>&1 | grep '^RESULT' | tail -1)"
      read -r tag api nmods nfound serial native <<< "${out:-RESULT ? ? ? - 0}"
      echo "  $([ "$serial" != - ] && echo 'OK  ' || echo 'nei ') $real py$ver ${extra:+[+$extra]} ${dyl:+[dyld keg]} ${plug:+[plugins $plug]} api=$api moduler=$nmods uhd-enheter=$nfound b200=$serial native=${native:-0}  (${imp#ok })"
      if [ "$serial" != - ] && [ -n "$serial" ]; then PY="$real"; SDRPATH="$extra"; SDRDYLD="$dyl"; PLUGIN="$plug"; IMAGES="$img"; SERIAL="$serial"; NATIVE="${native:-0}"; break 3; fi
    done
  done
done
if [ -z "$PY" ]; then
  HOLD="$(sdr_holders)"
  echo "FEIL: ingen kombinasjon av Python/SoapySDR/modul ser en B200"
  if [ "$(uname -s)" = Darwin ] && [ -z "$USB" ]; then
    echo "      macOS lists no Ettus/NI USB device: check the USB cable, hub and power, then probe again"
  elif [ -n "$USB" ]; then
    echo "      on USB ($USB) but UHD cannot open it: another program holds it, or a firmware/USB fault (replug)"
  fi
  [ -z "$HOLD" ] || echo "      possible holders: $HOLD"
  finish "RESULT=no_b200_stack;USB=${USB:-absent};HOLDERS=${HOLD:-none}"; exit 1
fi
{ echo "PY=$PY"; echo "SITE=$SDRPATH"; echo "DYLD=$SDRDYLD"; echo "PLUGINS=$PLUGIN"; echo "IMAGES=$IMAGES"; echo "NATIVE=$NATIVE"; } > "$STACKCACHE.tmp" &&
  mv -f "$STACKCACHE.tmp" "$STACKCACHE"
[ -n "$SDRPATH" ] && export PYTHONPATH="$SDRPATH"
[ -n "$PLUGIN" ] && export SOAPY_SDR_PLUGIN_PATH="$PLUGIN"
[ -n "$SDRDYLD" ] && export DYLD_LIBRARY_PATH="$SDRDYLD${DYLD_LIBRARY_PATH:+:$DYLD_LIBRARY_PATH}"
[ -n "$IMAGES" ] && export UHD_IMAGES_DIR="$IMAGES"
export SOAPY_SDR_ROOT
deps() { "$1" -c 'import importlib.util as u;print(" ".join(m for m in ("numpy","simplesoapy","simplespectral") if u.find_spec(m) is None))'; }
MISSING="$(deps "$PY")"
if [ -n "$MISSING" ]; then
  VENV="$OUTDIR/.venv-$(printf '%s' "$PY" | tr -c 'A-Za-z0-9' '_')"
  if [ ! -x "$VENV/bin/python" ] && [ "$MODE" = setup ]; then
    echo "== setup: lager $VENV fra $PY (--system-site-packages), installerer numpy scipy simplesoapy simplespectral"
    "$PY" -m venv --system-site-packages "$VENV" || { finish "RESULT=venv_failed"; exit 1; }
    "$VENV/bin/python" -m pip install -q --disable-pip-version-check numpy scipy simplesoapy simplespectral matplotlib sgp4 pypdf reportlab || { finish "RESULT=pip_failed"; exit 1; }
  fi
  if [ -x "$VENV/bin/python" ]; then PY="$VENV/bin/python"; MISSING="$(deps "$PY")"; fi
fi
if [ -n "$MISSING" ]; then echo "FEIL: $PY mangler: $MISSING (send en setup-forespørsel)"; finish "RESULT=missing_packages:$MISSING;PY=$PY;SERIAL=$SERIAL"; exit 1; fi
echo "python: $PY ($("$PY" --version 2>&1)) PYTHONPATH=${PYTHONPATH:-} SOAPY_SDR_PLUGIN_PATH=${SOAPY_SDR_PLUGIN_PATH:-} SOAPY_SDR_ROOT=${SOAPY_SDR_ROOT:-} DYLD_LIBRARY_PATH=${DYLD_LIBRARY_PATH:-}"
export PYTHONPATH="$REPO${PYTHONPATH:+:$PYTHONPATH}"
[ "$MODE" != scan ] || disk_check
[ -z "$EXPERT" ] || expert_run
DEV="driver=uhd,type=b200,serial=$SERIAL,recv_frame_size=16360,num_recv_frames=1024"
echo "device: $DEV   UHD_IMAGES_DIR=${UHD_IMAGES_DIR:-<unset>}"
if [ "$MODE" != scan ]; then echo "== $MODE ok"; finish "RESULT=${MODE}_ok;PY=$PY;SERIAL=$SERIAL;USB=${USB:-unknown}"; exit 0; fi

# ---- 3. scan: soapy_power from this checkout (/bin/sh drops DYLD_*, so the wrapper sets them)
WRAP="$OUTDIR/.soapy_power-$STAMP"
{
  echo '#!/bin/sh'
  for v in DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH; do if [ -n "${!v:-}" ]; then printf 'export %s=%q\n' "$v" "${!v}"; fi; done
  printf 'export PYTHONPATH=%q\n' "$PYTHONPATH"
  if [ -n "${SOAPY_SDR_PLUGIN_PATH:-}" ]; then printf 'export SOAPY_SDR_PLUGIN_PATH=%q\n' "$SOAPY_SDR_PLUGIN_PATH"; fi
  if [ -n "${SOAPY_SDR_ROOT:-}" ]; then printf 'export SOAPY_SDR_ROOT=%q\n' "$SOAPY_SDR_ROOT"; fi
  if [ -n "${UHD_IMAGES_DIR:-}" ]; then printf 'export UHD_IMAGES_DIR=%q\n' "$UHD_IMAGES_DIR"; fi
  printf 'exec %q -m soapypower "$@"\n' "$PY"
} > "$WRAP"
chmod +x "$WRAP"
# ---- 3b. overflow_probe (request key, integer 1): A/B of the 140-150 MHz hop scan that overflowed with the
# default UHD USB ring (no frame args) against the same scan with num_recv_frames set in the device string.
if [ "${OVERFLOW_PROBE:-$(req_field overflow_probe)}" = 1 ] && [ "$DEVICE_KIND" = b200 ]; then
  SESSION="$OUTDIR/overflow-$STAMP"; mkdir -p "$SESSION"; save_request; : > "$SESSION/result.txt"
  for FR in default 64 512; do
    case "$FR" in default) DEVP="driver=uhd,type=b200,serial=$SERIAL";; *) DEVP="driver=uhd,type=b200,serial=$SERIAL,num_recv_frames=$FR";; esac
    OUT="$SESSION/scan-$FR.jsonl"; ERR="$SESSION/scan-$FR.log"; T0=$(date +%s)
    "$WRAP" -d "$DEVP" -A "$ANTENNA" -C 0 -f 140M:150M -r 2M -b 8192 -g "$GAIN_DB" -o 25 -t 0.5 -e "$SCAN_SECONDS" \
      --fft-window blackman --dc-mask-width 5000 --tune-delay 0.05 --partial-policy reject -F json -O "$OUT" > "$ERR" 2>&1
    RC=$?; REC=$(wc -l < "$OUT" 2>/dev/null | tr -d ' '); OVF=$(grep -c 'SDR overflow' "$ERR")
    echo "frames=$FR exit=$RC records=${REC:-0} overflow_errors=$OVF seconds=$(( $(date +%s) - T0 )) of=$SCAN_SECONDS" | tee -a "$SESSION/result.txt"
    sleep 3
  done
  finish "SESSION=$SESSION
RESULT=overflow_probe_done"
  exit 0
fi

# ---- satellite database (SatNOGS transmitters + TLEs) for superscan identification; no SDR use.

# ---- 3d. superscan (request key, integer 1): interleaved satellite-band scan, all bands revisited every sweep.
# Full description: docs/SUPERSCAN.md.
#   superscan_plan   sat | sat-137 | sat-435 | sat-137-435 | sat-full | sat-s | sat-wx | sat-l | sat-amateur | sat-gnss | sat-all | custom (default sat-full)
#                    tools/satplan.py: DC >= 100 kHz outside every band; custom takes superscan_bands "137-138,435-438" (MHz)
#   dwell            0.25 | 0.5 | 1 | 2 s per hop (default 0.5); the sweep period is about hops x (dwell + 0.16 s)
#   superscan_rate   8 | 4 | 2 MS/s (default 8)                   sat-full: 5 / 11 / 20 hops (14 / 26 / 44 with a 300 kHz
#                                                                 dither), bins 4096 x rate (244 Hz)
#   superscan_gain   auto (default) | dB (0-76)
#   superscan_dither kHz (default 0): second hop grid shifted by kHz so every band frequency is seen from two LOs
#                    (doubles the hop count; separates RF lines from LO-relative spurs)
# 1. Plan + reference: satplan.py writes bands.json; the SatNOGS/TLE cache is refreshed when older than 24 h and frozen
#    with the observer position into $SESSION/reference (immutable snapshot used by every later analysis).
# 2. Rate pilot: 30 s at 50 dB; a failed measurement or > 3 settle overflows halves the rate (8 -> 4 -> 2) and re-plans.
#    Analog bandwidth -w = 1.25 x rate; UHD ring num_recv_frames = 256 x rate capped at 1024 (2048 fails on macOS with
#    "usb rx6 submit failed: LIBUSB_ERROR_OTHER"); at 8 MS/s recv_frame_size=16360 keeps 0.5 s of ring.
# 3. Gain auto: one guarded sweep per gain 30..76 dB with the raw-IQ headroom guard. A USB overflow/timeout is measured
#    again (3 tries); the first real headroom rejection ends the sweep. gaincal.py picks the smallest gain within 1 dB of
#    the best input-referred noise whose max |I|,|Q| and p99.9 stay below 0.5 / 0.2 of full scale with a 12 dB burst reserve.
# 4. Acquisition: superscan_run.py supervises attempts until SCAN_SECONDS are credited (setup, outages and gaps > 5 s are
#    not credited): transport faults retry with backoff (at most 4 consecutive retries without new records, 20 automatic
#    attempts), a file-growth watchdog kills a stalled child after 60 s, and a hash-verified headroom rejection lowers
#    the gain by 6 dB (not below 20 dB) in a new partition. Pause/resume/retry/abort come from the GUI (docs/GUI.md).
# 5. Report: analyze_scan_set.py analyses every capture partition separately into $SESSION/analysis (atomic bundle).
if [ "${SUPERSCAN:-$(req_field superscan)}" = 1 ] && [ "$DEVICE_KIND" = b200 ]; then
  SESSION="$OUTDIR/superscan-$STAMP"; mkdir -p "$SESSION"; save_request
  OUT="$SESSION/superscan.jsonl"; ERR="$SESSION/scan.log"; : > "$SESSION/result.txt"
  PLAN="$(req_field superscan_plan)"; [ -n "$PLAN" ] || PLAN=sat-full
  RATE="$(req_field superscan_rate)"; case "$RATE" in 2|4|8) ;; *) RATE=8;; esac
  DITH="$(req_field superscan_dither)"; case "$DITH" in ''|*[!0-9]*) DITH=0;; esac
  SBANDS="$(req_field superscan_bands)"
  ss_plan() {
    local extra=(--rate "$RATE"); [ "$DITH" -gt 0 ] && extra+=(--dither "$DITH"); [ -z "$SBANDS" ] || extra+=(--bands "$SBANDS")
    CENTERS=$("$PY" "$REPO/tools/satplan.py" "$PLAN" "$SESSION/bands.json" "${extra[@]}" 2>>"$ERR") || return 1
    printf '%s\n' '{"version":1,"temperature_interval_s":1,"temperature_max_age_s":3,"require_temperature":true,"require_native_chain":true,"reference_lock":"selected"}' > "$SESSION/telemetry-policy.json"
    BINS=$(( 4096 * RATE )); NRF=$(( 256 * RATE )); [ "$NRF" -le 1024 ] || NRF=1024   # macOS libusb refuses 2048 transfers
    BWHZ=$(( 1250000 * RATE )); WS=$(( RATE * 40000000 + 33554432 ))
    DEVSTR="driver=uhd,type=b200,serial=$SERIAL,num_recv_frames=$NRF"
    [ "$RATE" -lt 8 ] || DEVSTR="$DEVSTR,recv_frame_size=16360"   # 1024 x 16360 B = 0.5 s of ring at 8 MS/s (full-range stack setting)
    echo "superscan plan=$PLAN${SBANDS:+ bands=$SBANDS} rate=${RATE}M dither=${DITH}k dwell=${DWELL}s bins=$BINS bw=$BWHZ hops=$(printf '%s' "$CENTERS" | tr ',' '\n' | wc -l | tr -d ' ') centers=$CENTERS" | tee -a "$LOG" "$SESSION/result.txt"
  }
  ss_args() {
    SS_ARGS=( "$WRAP" -d "$DEVSTR" -A "$ANTENNA" -C 0 -r "${RATE}M" -b "$BINS" -w "$BWHZ" -t "$DWELL" --centers "$CENTERS"
      --fft-window blackman --dc-mask-width 5000 --tune-delay 0.05 --fft-threads 1 --max-threads 1 --partial-policy reject
      --reopen-stream --require-timestamps --lock-sensor lo_locked --rf-state --telemetry-policy "$SESSION/telemetry-policy.json" )
  }
  ss_run() {
    local g="$1" o="$2"; shift 2
    ss_args
    "${SS_ARGS[@]}" -g "$g" -F json -O "$o" "$@"
  }
  ss_plan || { echo "superscan plan '$PLAN' failed: $(tail -1 "$ERR" 2>/dev/null)" | tee -a "$SESSION/result.txt"; finish "SESSION=$SESSION
RESULT=superscan_plan_failed"; exit 2; }
  SGAIN="$(req_field superscan_gain)"; [ -n "$SGAIN" ] || SGAIN=auto
  NEED_MB=$("$PY" "$REPO/tools/satplan.py" --need-mb "$SESSION/bands.json" "$SCAN_SECONDS" --dwell "$DWELL" --gain "$SGAIN" 2>>"$ERR") || NEED_MB=0
  echo "superscan estimated raw data ${NEED_MB} MB" | tee -a "$LOG" "$SESSION/result.txt"
  disk_check "$NEED_MB"
  satdb_refresh 24 >> "$SESSION/reference-refresh.log" 2>&1 || echo 'reference refresh failed; retaining previous cache' >> "$SESSION/result.txt"
  "$PY" "$REPO/tools/satdb.py" snapshot "$OUTDIR/satdb" "$SESSION/reference" --qth "$OUTDIR/qth.json" > "$SESSION/reference-snapshot.log" 2>&1 || {
    echo 'reference snapshot failed; scan may proceed without satellite attribution' >> "$SESSION/result.txt"
    mkdir -p "$SESSION/reference"; printf '%s\n' '{"status":"unavailable"}' > "$SESSION/reference/unavailable.json"
  }
  while [ "$RATE" -gt 2 ]; do                       # rate pilot
    ss_run 50 "$SESSION/pilot-${RATE}M.jsonl" -e 30 --deadline-policy finish-hop > "$SESSION/pilot-${RATE}M.log" 2>&1; PRC=$?
    POV=$(grep -c 'Measurement failed' "$SESSION/pilot-${RATE}M.log"); PSET=$(grep -c 'overflow during settling' "$SESSION/pilot-${RATE}M.log")
    echo "superscan pilot rate=${RATE}M exit=$PRC measurement_failures=$POV settle_overflows=$PSET records=$(wc -l < "$SESSION/pilot-${RATE}M.jsonl" 2>/dev/null | tr -d ' ')" | tee -a "$LOG" "$SESSION/result.txt"
    [ "$PRC" = 0 ] && [ "$POV" = 0 ] && [ "$PSET" -le 3 ] && break   # a settle overflow is re-settled, not lost data
    RATE=$(( RATE / 2 )); ss_plan || break
  done
  if [ "$SGAIN" = auto ]; then
    CAL="$SESSION/gaincal"; mkdir -p "$CAL"; TC=$(date +%s); GAIN_ERROR=""
    for G in 30 40 50 60 70 76; do
      for TRY in 1 2 3; do                            # a USB overflow says nothing about the gain: measure again
        rm -rf "$CAL/rejected-$G"
        ss_run "$G" "$CAL/gain_$G.jsonl" -u 1 --headroom --headroom-max 1.0 --headroom-p999 1.0 --headroom-workspace "$WS" \
          --rejection-evidence "$CAL/rejected-$G" > "$CAL/gain_$G.log" 2>&1
        GRC=$?; [ "$GRC" != 0 ] && grep -q 'SDR overflow\|SDR read failed or timed out' "$CAL/gain_$G.log" || break
        echo "gaincal gain=$G overflow (try $TRY)" | tee -a "$LOG"
      done
      echo "$GRC" > "$CAL/gain_$G.rc"; echo "gaincal gain=$G exit=$GRC" | tee -a "$LOG"
      if [ "$GRC" != 0 ] && [ -z "$GAIN_ERROR" ]; then
        GAIN_ERROR="$(grep -m1 '^soapy_power: error:' "$CAL/gain_$G.log" 2>/dev/null | sed 's/^soapy_power: error: *//' | tr ';=\n' ',: ' | cut -c1-200)"
      fi
      [ "$GRC" = 0 ] || grep -q 'SDR overflow\|SDR read failed or timed out' "$CAL/gain_$G.log" || break   # stop at the first real (headroom) rejection
    done
    GSEL=$("$PY" "$REPO/tools/gaincal.py" "$SESSION/gaincal.json" "$CAL" --bands "$SESSION/bands.json" --burst-margin-db 12 --png "$SESSION/gaincal.png" 2>>"$ERR")
    if [ -z "$GSEL" ]; then
      if [ -n "$GAIN_ERROR" ]; then
        echo "No reserve-qualified gain; scan not started: $GAIN_ERROR" >> "$SESSION/result.txt"
        finish "SESSION=$SESSION
RESULT=superscan_gain_unqualified;REASON=$GAIN_ERROR"; exit 2
      fi
      echo 'No reserve-qualified gain; scan not started' >> "$SESSION/result.txt"
      finish "SESSION=$SESSION
RESULT=superscan_gain_unqualified"; exit 2
    fi
    GAIN_DB="$GSEL"
    echo "superscan gain auto -> $GAIN_DB dB ($(( $(date +%s) - TC )) s calibration)" | tee -a "$LOG" "$SESSION/result.txt"
  else
    GAIN_DB="$SGAIN"; echo "superscan gain fixed $GAIN_DB dB" | tee -a "$LOG" "$SESSION/result.txt"
  fi
  T0=$(date +%s); ss_args; PHASE=capture
  "$PY" "$REPO/tools/superscan_run.py" "$SESSION" --seconds "$SCAN_SECONDS" --gain "$GAIN_DB" --min-gain 20 --gain-step 6 -- \
    "${SS_ARGS[@]}" --headroom --headroom-max 0.5 --headroom-p999 0.2 --headroom-workspace "$WS" > "$ERR" 2>&1; RC=$?
  echo "superscan supervisor exit=$RC seconds=$(( $(date +%s) - T0 )) requested=$SCAN_SECONDS manifest=$SESSION/captures.json" | tee -a "$SESSION/result.txt"
  # Each gain context has a separate capture/report. Never relabel mixed-gain raw data.
  report_set "$SESSION"
  # Exit 130 after an honoured stop request (GUI Abort, queue cancel, runner limit) is a requested stop with the
  # accepted data kept, not a failed acquisition: report it as stopped, with who asked and how much was kept.
  STOPPED=""
  [ "$RC" = 130 ] && STOPPED=$("$PY" "$REPO/tools/superscan_run.py" --stop-summary "$SESSION" 2>/dev/null)
  if [ -n "$STOPPED" ]; then
    echo "superscan stopped on request: $STOPPED" | tee -a "$SESSION/result.txt"
    finish "SESSION=$SESSION
RESULT=superscan_stopped;$STOPPED;REPORT=$ARC"
    [ "$ARC" = 0 ] || exit 1
    exit 0
  fi
  RNAME="superscan_exit_$RC"; [ "$RC" = 130 ] && RNAME=superscan_interrupted   # a signal, not a stop request
  finish "SESSION=$SESSION
RESULT=$RNAME;REPORT=$ARC"
  [ "$RC" = 0 ] || exit "$RC"
  [ "$ARC" = 0 ] || exit 1
  exit 0
fi

# ---- 3c. hopscan (request key, integer 1): single-thread range hop scan for SCAN_SECONDS with the UHD ring enlarged in
# the device string (device-open arg), finishing the hop in flight instead of cutting it.
#   hopscan_range LO-HI MHz (default 140-150, raw file scan_140_150.jsonl; 137.5-140 -> scan_137p5_140.jsonl)
#   hopscan_rate  2 | 4 | 8 MS/s (default 2), bins 4096 x rate (244 Hz), overlap 25 %; dwell 0.25 | 0.5 | 1 | 2 s
if [ "${HOPSCAN:-$(req_field hopscan)}" = 1 ] && [ "$DEVICE_KIND" = b200 ]; then
  SESSION="$OUTDIR/hopscan-$STAMP"; mkdir -p "$SESSION"; save_request
  HRANGE="$(req_field hopscan_range)"; HRANGE="${HRANGE:-140-150}"
  HRATE="$(req_field hopscan_rate)"; case "$HRATE" in 2|4|8) ;; *) HRATE=2;; esac
  ERR="$SESSION/scan.log"
  HSTEM=$("$PY" -c 'import sys; from soapypower.bandplan import hopscan_plan; p = hopscan_plan(sys.argv[1], int(sys.argv[2])); print(p["raw_file"][:-6], len(p["centers_hz"]))' "$HRANGE" "$HRATE" 2>>"$ERR") || {
    echo "hopscan range '$HRANGE' rejected: $(tail -1 "$ERR")" | tee "$SESSION/result.txt"; finish "SESSION=$SESSION
RESULT=hopscan_plan_failed"; exit 2; }
  HHOPS="${HSTEM##* }"; HSTEM="${HSTEM% *}"
  OUT="$SESSION/$HSTEM.jsonl"; HLO="${HRANGE%-*}"; HHI="${HRANGE#*-}"; HBINS=$(( 4096 * HRATE ))
  HNEED=$(awk -v s="$SCAN_SECONDS" -v d="$DWELL" -v b="$HBINS" 'BEGIN{print int(s / (d + 0.10) * b * 23.77 / 1048576) + 1}')
  echo "hopscan range=${HLO}-${HHI} MHz rate=${HRATE}M dwell=${DWELL}s hops=$HHOPS estimated raw data ${HNEED} MB" | tee "$SESSION/result.txt"
  disk_check "$HNEED"
  HDEV="driver=uhd,type=b200,serial=$SERIAL,num_recv_frames=512"; HBW=()
  if [ "$HRATE" -gt 2 ]; then HDEV="driver=uhd,type=b200,serial=$SERIAL,num_recv_frames=1024"; HBW=(-w $(( 1250000 * HRATE ))); fi
  [ "$HRATE" -lt 8 ] || HDEV="$HDEV,recv_frame_size=16360"
  T0=$(date +%s); PHASE=capture
  "$WRAP" -d "$HDEV" -A "$ANTENNA" -C 0 -f "${HLO}M:${HHI}M" -r "${HRATE}M" ${HBW[@]+"${HBW[@]}"} -b "$HBINS" -g "$GAIN_DB" -o 25 -t "$DWELL" \
    -e "$SCAN_SECONDS" --deadline-policy finish-hop --fft-window blackman --dc-mask-width 5000 --tune-delay 0.05 \
    --fft-threads 1 --max-threads 1 --partial-policy reject -F json -O "$OUT" > "$ERR" 2>&1
  RC=$?; REC=$(wc -l < "$OUT" 2>/dev/null | tr -d ' ')
  echo "hopscan exit=$RC records=${REC:-0} settle_overflow_warnings=$(grep -c 'during settling' "$ERR") measurement_overflow=$(grep -c 'Measurement failed: SDR overflow' "$ERR") seconds=$(( $(date +%s) - T0 )) of=$SCAN_SECONDS" | tee -a "$SESSION/result.txt"
  report analyze_hopscan.py "$OUT" "$SESSION" hopscan
  finish "SESSION=$SESSION
RESULT=hopscan_exit_$RC;REPORT=$ARC"
  exit "$RC"
fi

if [ "$PROCEDURE" = baseline ]; then
  SESSION="$OUTDIR/baseline-$STAMP"; mkdir -p "$SESSION"; save_request
  FAILED=""
  for MHZ in 110 150 190 230 270; do
    OUT="$SESSION/baseline-${MHZ}MHz.jsonl"
    for TRY in 1 2; do
      rm -f "$OUT"
      if "$WRAP" -d "$DEV" -A "$ANTENNA" -C 0 -f "${MHZ}M" -r 56M -w 56M --master-clock-rate 56M --force-rate \
           -g "$GAIN_DB" -b 8192 -t 0.005 -u 200 --reopen-stream --tune-delay 0.02 --settle-samples 32768 \
           --lock-sensor lo_locked --require-timestamps --partial-policy reject --no-pyfftw --precision single \
           --max-threads 4 --max-queue-size 4 -F json -O "$OUT" --skip-driver-teardown; then echo "== $MHZ MHz ok"; break; fi
      echo "== $MHZ MHz attempt $TRY failed"; [ "$TRY" = 2 ] && FAILED="$FAILED $MHZ"
    done
  done
  {
    printf '{"kind":"baseline_captures","version":1,"input":"%s","antenna":"%s","gain_db":%s,"device":"%s",' "$INPUT" "$ANTENNA" "$GAIN_DB" "$DEV"
    printf '"settings":"-r 56M -b 8192 -t 0.005 -u 200 --reopen-stream --tune-delay 0.02 --settle-samples 32768","failed_mhz":"%s","files":{' "${FAILED# }"
    SEP=""; for F in "$SESSION"/baseline-*MHz.jsonl; do [ -f "$F" ] || continue
      printf '%s"%s":"%s"' "$SEP" "$(basename "$F")" "$(shasum -a 256 "$F" | awk '{print $1}')"; SEP=","; done
    printf '}}\n'
  } > "$SESSION/manifest.json"
  RESULT="done"; [ -n "$FAILED" ] && RESULT="partial:$FAILED"
  finish "SESSION=$SESSION
RESULT=$RESULT"
  echo "== ferdig: $SESSION ($RESULT)"
  [ -z "$FAILED" ]; exit $?
fi
if [ "$PROCEDURE" = fullrange ]; then
  SESSION="$OUTDIR/fullrange-$STAMP"; mkdir -p "$SESSION"; save_request
  # Freeze the cached observer/orbits before RX; never replace historical geometry with a live cache.
  if ! "$PY" "$REPO/tools/satdb.py" snapshot "$OUTDIR/satdb" "$SESSION/reference" --qth "$OUTDIR/qth.json" > "$SESSION/reference-snapshot.log" 2>&1; then
    mkdir -p "$SESSION/reference"; printf '%s\n' '{"status":"unavailable"}' > "$SESSION/reference/unavailable.json"
  fi
  printf '%s\n' '{"version":1,"temperature_interval_s":1.0,"temperature_max_age_s":3.0}' > "$SESSION/telemetry-policy.json"
  FAILED=""
  VARIANTS="features-on features-off"; case " $PLAN_ARGS " in *" --only-on "*) VARIANTS=features-on;; *" --only-off "*) VARIANTS=features-off;; esac
  # Headroom backoff: the survey covers 70 MHz-6 GHz, where FM/TV/GSM can overload a gain that suits the quiet bands.
  # features-on carries the headroom check; when it rejects, the gain steps down 6 dB (not below 20 dB) and the
  # sweep is repeated (evidence of every rejected attempt is kept). features-off then runs at the gain that passed,
  # so the comparison stays at one gain.
  GUSED="$GAIN_DB"; GTRIES=""; PHASE=capture
  for VARIANT in $VARIANTS; do
    OUT="$SESSION/$VARIANT.jsonl"
    while :; do
      EXTRA=""; [ "$VARIANT" = features-on ] && EXTRA="--rf-state --headroom --headroom-retries 2 --rejection-evidence $SESSION/rejected-iq-$STAMP-g$GUSED --ensure-coverage --telemetry-policy $SESSION/telemetry-policy.json"
      # shellcheck disable=SC2046
      "$PY" -c 'import sys;from soapypower.experiments import scan_argv;print("\0".join(scan_argv(sys.argv[1],70e6,6e9,float(sys.argv[2]),sys.argv[3],antenna=sys.argv[4],gain_db=float(sys.argv[5]),executable=sys.argv[6])))' \
        "$DEV" "$SCAN_SECONDS" "$OUT" "$ANTENNA" "$GUSED" "$WRAP" > "$SESSION/$VARIANT.argv0" || { RC=99; break; }
      ARGS=(); while IFS= read -r -d '' a; do ARGS+=("$a"); done < "$SESSION/$VARIANT.argv0"
      VLOG="$SESSION/$VARIANT-g$GUSED.log"
      "${ARGS[@]}" $EXTRA > >(tee "$VLOG") 2>&1; RC=$?
      echo "== $VARIANT gain $GUSED dB exit $RC"
      if [ "$VARIANT" = features-on ] && [ "$RC" -ne 0 ] && grep -q 'headroom rejected' "$VLOG" 2>/dev/null; then
        GTRIES="$GTRIES $GUSED"
        NEXT=$(awk -v g="$GUSED" 'BEGIN{n=g-6; if(n<20)n=20; print (g<=20)?"":n}')
        if [ -n "$NEXT" ]; then
          echo "== headroom rejected at $GUSED dB: repeating features-on at $NEXT dB"
          mv "$OUT" "$SESSION/$VARIANT-g$GUSED.rejected.jsonl" 2>/dev/null || true
          GUSED="$NEXT"; continue
        fi
      fi
      break
    done
    [ $RC -eq 0 ] || FAILED="$FAILED $VARIANT"
  done
  printf '{"version":1,"requested_gain_db":%s,"used_gain_db":%s,"headroom_rejected_at_db":[%s]}\n' "$GAIN_DB" "$GUSED" \
    "$(echo $GTRIES | tr ' ' ',')" > "$SESSION/fullrange-gain.json"
  PHASE=report
  "$PY" "$REPO/tools/fullrange_compare.py" "$SESSION" --input "$INPUT" > "$SESSION/compare.json" 2> "$SESSION/compare.err"; echo "== compare exit $?"
  # autogenerate the 3D waterfalls / intermittency / merged PDF into $SESSION/report (never fails the run; needs matplotlib)
  # (uses the first python that can import numpy + matplotlib: the SDR python often lacks them)
  if [ -z "${NO_REPORT:-}" ]; then
    RPY=""; for cand in "$PY" "$HOME/.venv/bin/python" "$HOME/.pyenv/shims/python3" /opt/homebrew/bin/python3 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /usr/local/bin/python3 python3; do
      "$cand" -c 'import numpy, matplotlib.pyplot, pypdf' >/dev/null 2>&1 && { RPY="$cand"; break; }
    done
    if [ -n "$RPY" ]; then "$RPY" "$REPO/tools/report_auto.py" "$SESSION" > "$SESSION/report.log" 2>&1; ARC=$?; echo "== report exit $ARC via $RPY ($(tail -n 1 "$SESSION/report.log" 2>/dev/null))"
    else echo "== report skipped: missing Python reporting dependencies"; echo "Automatic report unavailable: no Python with numpy and matplotlib" > "$SESSION/report-failure.txt"; fi
  fi
  RESULT="done"; [ -n "$FAILED" ] && RESULT="partial:$FAILED"
  finish "SESSION=$SESSION
RESULT=$RESULT;GAIN_REQUESTED=$GAIN_DB;GAIN_USED=$GUSED"
  [ -z "$FAILED" ]; exit $?
fi
SUITE="$OUTDIR/suite-$STAMP.json"
SESSION="$OUTDIR/okt-$STAMP"
"$PY" -m soapypower.experiments plan "$DEV" -O "$SUITE" --scan-seconds "$SCAN_SECONDS" --gain "$GAIN_DB" --antenna "$ANTENNA" --input "$INPUT" $PLAN_ARGS || { finish "RESULT=plan_failed"; exit 1; }
"$PY" -m soapypower.experiments run "$SUITE" "$SESSION" --soapy-power "$WRAP"
RUN=$?
[ ! -d "$SESSION" ] || save_request
echo "== run exit $RUN"
ANALYZE=skipped
if [ $RUN -eq 0 ]; then "$PY" -m soapypower.experiments analyze "$SESSION"; ANALYZE=$?; echo "== analyze exit $ANALYZE"; fi
finish "SESSION=$SESSION
RUN_EXIT=$RUN
ANALYZE_EXIT=$ANALYZE
RESULT=$([ $RUN -eq 0 ] && echo "done" || echo run_failed)"
echo "== ferdig: $SESSION   logg: $LOG"
[ $RUN -eq 0 ]
