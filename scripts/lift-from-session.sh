#!/usr/bin/env bash
# /lift from inside a claude session: once the turn ends, /exit it and run lift in the same pane.
# The box session starts on this session's login slot (team or ent) unless --acct says otherwise.
# Every step lands in ~/.claude/state/lift.log.
#
# Usage (the /lift command runs this; flags go to lift-to-vps.sh):
#   scripts/lift-from-session.sh
#   scripts/lift-from-session.sh -a --model opus

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LIFT="${LIFT_SCRIPT:-$HERE/lift-to-vps.sh}"
LOG="$HOME/.claude/state/lift.log"
READY_TIMEOUT="${LIFT_READY_TIMEOUT:-600}"
EXIT_TIMEOUT="${LIFT_EXIT_TIMEOUT:-60}"
mkdir -p "$(dirname "$LOG")"

log() { echo "$(date '+%F %T') $*" >>"$LOG"; }
fail() { echo "lift: $*, so this session stays up" >&2; log "refused: $*"; exit 1; }
opt() { tmux show-option -pqv -t "$1" "$2" 2>/dev/null; }
# display-message -p exits 0 with no output for a missing pane
alive() { [ "$(tmux display-message -p -t "$1" '#{pane_id}' 2>/dev/null)" = "$1" ]; }
# the SessionEnd hook clears @claude_session_id; the pane then drops back to its shell or closes
running() { alive "$1" && { [ -n "$(opt "$1" @claude_session_id)" ] || ! grep -qE '^-?(ba|z|da|fi)?sh$' <<<"$(tmux display-message -p -t "$1" '#{pane_current_command}')"; }; }
say() { tmux display-message -d 6000 "lift: $*" 2>/dev/null || true; log "lift: $*"; }

if [ "${1:-}" = --wait ]; then
  shift; pane=$1 sid=$2 cwd=$3; shift 3
  waited=0
  until [ "$(opt "$pane" @claude_state)" = ready ]; do
    running "$pane" || break
    [ "$waited" -lt "$READY_TIMEOUT" ] || { say "turn never ended after ${READY_TIMEOUT}s; /exit and run lift by hand"; exit 1; }
    sleep 1; waited=$((waited + 1))
  done
  if running "$pane"; then
    tmux send-keys -t "$pane" -l /exit
    tmux send-keys -t "$pane" Enter
    log "$sid turn ended after ${waited}s, sent /exit"
  fi
  waited=0
  while running "$pane"; do
    [ "$waited" -lt "$EXIT_TIMEOUT" ] || { say "claude did not exit after /exit; run lift by hand once it does"; exit 1; }
    sleep 1; waited=$((waited + 1))
  done
  cmd="$(printf %q "$LIFT") $(printf %q "$sid")$([ $# -eq 0 ] || printf ' %q' "$@")"
  log "$sid exited, running: $cmd"
  if alive "$pane"; then
    tmux send-keys -t "$pane" -l "cd $(printf %q "$cwd") && $cmd"
    tmux send-keys -t "$pane" Enter
  else
    tmux new-window -c "$cwd" "$cmd; exec \${SHELL:-bash} -l"
  fi
  exit 0
fi

acct=""
check_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --acct|--effort|--model) [ $# -ge 2 ] || fail "$1 needs a value"
                               [ "$1" != --acct ] || acct=$2; shift 2;;
      -*)                      shift;;
      *)                       fail "'$1' is not a flag: /lift takes only -a, --acct, --model, --effort";;
    esac
  done
}
check_args "$@"
if [ -z "$acct" ]; then
  slot=${CLAUDE_SECURESTORAGE_CONFIG_DIR:-}; slot=${slot%/}; slot=${slot##*/}
  case "$slot" in
    .claude-team) acct=team ;;
    .claude-ent)  acct=ent ;;
    *) fail "this session is not on a team or ent login slot (CLAUDE_SECURESTORAGE_CONFIG_DIR='${CLAUDE_SECURESTORAGE_CONFIG_DIR:-}'); /lift --acct team|ent picks one" ;;
  esac
  set -- "$@" --acct "$acct"
fi
case "$acct" in team|ent) ;; *) fail "--acct must be team or ent (got '$acct')" ;; esac

pane="${TMUX_PANE:-}"
[ -n "$pane" ] || fail "not in tmux; /exit, then run lift --acct $acct from this directory"
sid=$(opt "$pane" @claude_session_id)
[ -n "$sid" ] || fail "pane $pane has no @claude_session_id; /exit, then run lift --acct $acct"
cwd=$(tmux display-message -p -t "$pane" '#{pane_current_path}')
cwd=${cwd:-$PWD}
remote="${LIFT_REMOTE:-${VPS_HOST:-devbox}}"
[ -n "${LIFT_SKIP_PREFLIGHT:-}" ] || ssh -o BatchMode=yes -o ConnectTimeout=8 "$remote" true 2>/dev/null \
  || fail "cannot reach $remote over ssh"

tmux run-shell -b "$(printf %q "$0") --wait $(printf %q "$pane") $(printf %q "$sid") $(printf %q "$cwd")$(printf ' %q' "$@")"
log "$sid initiated from $cwd on $acct: lift$(printf ' %q' "$@")"
echo "lift: session ${sid:0:8} goes to the devbox on $acct once this turn ends (/exit, then lift in this pane; log ~/.claude/state/lift.log)"
