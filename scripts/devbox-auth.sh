#!/usr/bin/env bash
# Sign the devbox's claude into an MCP server from the laptop. The box session opens the server's sign-in,
# an ssh tunnel carries its localhost callback port, and the link opens in this machine's browser, so the
# redirect reaches the listener on the box. Tokens live per login slot on the box, so one sign-in covers
# every box session on that slot.
#
# Usage:
#   scripts/devbox-auth.sh <server>                      # the box session for this directory, else the only one
#   scripts/devbox-auth.sh <server> --session <name>     # a box tmux session by name (Discord `list` label)
#   scripts/devbox-auth.sh atlassian --no-open           # print the link instead of opening it

set -euo pipefail

REMOTE="${LIFT_REMOTE:-${VPS_HOST:-devbox}}"
SERVER=""; SESSION=""; OPEN=1; WAIT_S="${DEVBOX_AUTH_WAIT:-300}"
while [ $# -gt 0 ]; do
  case "$1" in
    --session) [ $# -ge 2 ] || { echo "devbox-auth: --session needs a name" >&2; exit 2; }; SESSION="$2"; shift 2;;
    --no-open) OPEN=0; shift;;
    -h|--help) sed -n '2,11p' "$0"; exit 0;;
    -*)        echo "devbox-auth: unknown flag $1" >&2; exit 2;;
    *)         [ -z "$SERVER" ] || { echo "devbox-auth: one server at a time" >&2; exit 2; }; SERVER="$1"; shift;;
  esac
done
[ -n "$SERVER" ] || { sed -n '8,11p' "$0"; exit 2; }

die() { echo "devbox-auth: $*" >&2; exit 1; }
rsh() { local q; q=$(printf '%q ' "$@"); ssh -o BatchMode=yes "$REMOTE" "bash -l -s -- $q"; }
field() { python3 -c 'import json, sys; print(json.loads(sys.argv[1]).get(sys.argv[2], ""))' "$1" "$2"; }

if [ -z "$SESSION" ]; then
  NAME=$(basename "$PWD")
  case "$(dirname "$PWD")" in *-wt) NAME="$(basename "$(dirname "$PWD")")-$NAME" ;; esac
  NAME=${NAME//[.:]/_}
  RUNNING=$(rsh <<'EOF'
for s in $(tmux list-sessions -F '#{session_name}' 2>/dev/null); do
  [ "$(tmux display-message -p -t "=$s:" '#{pane_current_command}')" = claude ] && echo "$s"
done
EOF
  )
  if grep -qx "$NAME" <<<"$RUNNING"; then SESSION=$NAME
  elif [ "$(grep -c . <<<"$RUNNING")" = 1 ]; then SESSION=$RUNNING
  else die "pick a box session with --session: $(tr '\n' ' ' <<<"${RUNNING:-none running}")"
  fi
fi

tool() { rsh "$@" <<'EOF'
cd ~/dev/claude-code-config/discord-daemon && exec ~/.bun/bin/bun run src/mcp-auth.ts "$@"
EOF
}

echo "  session:  $SESSION on $REMOTE"
START=$(tool start "=$SESSION:" "$SERVER") || die "the box helper failed: $START"
ERR=$(field "$START" error)
[ -z "$ERR" ] || { echo "$(field "$START" screen)" >&2; die "$ERR"; }
URL=$(field "$START" url); PORT=$(field "$START" port); BASE=$(field "$START" baseline); FAILS=$(field "$START" failBaseline)
echo "  server:   $(field "$START" server), callback port $PORT"

ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -L "$PORT:localhost:$PORT" "$REMOTE" &
TUNNEL=$!
trap 'kill "$TUNNEL" 2>/dev/null || true' EXIT
sleep 2
kill -0 "$TUNNEL" 2>/dev/null || die "could not tunnel port $PORT (something on this laptop already uses it?)"

if [ "$OPEN" = 1 ] && command -v open >/dev/null; then
  open "$URL"
  echo "  opened the sign-in in your browser; approve it there"
else
  echo "  open this and approve it:"
  echo "  $URL"
fi

for _ in $(seq 1 $((WAIT_S / 3))); do
  sleep 3
  STATE=$(tool state "=$SESSION:" "$SERVER" 2>/dev/null) || continue
  if [ "$(field "$STATE" signIns)" -gt "$BASE" ]; then echo "  signed in: $SERVER on the box ($SESSION)"; exit 0; fi
  [ "$(field "$STATE" failures)" -gt "$FAILS" ] && die "the box session reported: $(field "$STATE" lastFailure)"
done
die "no sign-in after ${WAIT_S}s; the tunnel closes now"
