#!/usr/bin/env bash
# /lift from inside a claude session: once the turn ends, /exit it and run lift in the same pane.
#
# Usage (the /lift command runs this; flags go to lift-to-vps.sh):
#   scripts/lift-from-session.sh
#   scripts/lift-from-session.sh -a --acct ent

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LIFT="${LIFT_SCRIPT:-$HERE/lift-to-vps.sh}"
LOG="$HOME/.claude/state/lift-from-session.log"
READY_TIMEOUT="${LIFT_READY_TIMEOUT:-600}"
EXIT_TIMEOUT="${LIFT_EXIT_TIMEOUT:-60}"

opt() { tmux show-option -pqv -t "$1" "$2" 2>/dev/null; }
# display-message -p exits 0 with no output for a missing pane
alive() { [ "$(tmux display-message -p -t "$1" '#{pane_id}' 2>/dev/null)" = "$1" ]; }
# the SessionEnd hook clears @claude_session_id; the pane then drops back to its shell or closes
running() { alive "$1" && { [ -n "$(opt "$1" @claude_session_id)" ] || ! tmux display-message -p -t "$1" '#{pane_current_command}' | grep -qE '^-?(ba|z|da|fi)?sh$'; }; }
say() { tmux display-message -d 6000 "lift: $*" 2>/dev/null || true; echo "lift: $*" >>"$LOG"; }

if [ "${1:-}" = --wait ]; then
  shift; pane=$1 sid=$2 cwd=$3; shift 3
  mkdir -p "$(dirname "$LOG")"
  waited=0
  until [ "$(opt "$pane" @claude_state)" = ready ]; do
    running "$pane" || break
    [ "$waited" -lt "$READY_TIMEOUT" ] || { say "turn never ended after ${READY_TIMEOUT}s; /exit and run lift by hand"; exit 1; }
    sleep 1; waited=$((waited + 1))
  done
  if running "$pane"; then
    tmux send-keys -t "$pane" -l /exit
    tmux send-keys -t "$pane" Enter
  fi
  waited=0
  while running "$pane"; do
    [ "$waited" -lt "$EXIT_TIMEOUT" ] || { say "claude did not exit after /exit; run lift by hand once it does"; exit 1; }
    sleep 1; waited=$((waited + 1))
  done
  cmd="$(printf %q "$LIFT") $(printf %q "$sid")$([ $# -eq 0 ] || printf ' %q' "$@")"
  if alive "$pane"; then
    tmux send-keys -t "$pane" -l "cd $(printf %q "$cwd") && $cmd"
    tmux send-keys -t "$pane" Enter
  else
    tmux new-window -c "$cwd" "$cmd; exec \${SHELL:-bash} -l"
  fi
  echo "$(date '+%F %T') $sid -> $cmd" >>"$LOG"
  exit 0
fi

pane="${TMUX_PANE:-}"
[ -n "$pane" ] || { echo "lift: not in tmux; /exit, then run lift from this directory" >&2; exit 1; }
sid=$(opt "$pane" @claude_session_id)
[ -n "$sid" ] || { echo "lift: pane $pane has no @claude_session_id; /exit, then run lift" >&2; exit 1; }
cwd=$(tmux display-message -p -t "$pane" '#{pane_current_path}')
cwd=${cwd:-$PWD}
remote="${LIFT_REMOTE:-${VPS_HOST:-devbox}}"
[ -n "${LIFT_SKIP_PREFLIGHT:-}" ] || ssh -o BatchMode=yes -o ConnectTimeout=8 "$remote" true 2>/dev/null \
  || { echo "lift: cannot reach $remote over ssh, so this session stays up" >&2; exit 1; }

tmux run-shell -b "$(printf %q "$0") --wait $(printf %q "$pane") $(printf %q "$sid") $(printf %q "$cwd")$([ $# -eq 0 ] || printf ' %q' "$@")"
echo "lift: session ${sid:0:8} goes to the devbox once this turn ends (/exit, then lift in this pane)"
