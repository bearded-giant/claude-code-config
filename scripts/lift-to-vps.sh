#!/usr/bin/env bash
# Hand the claude session in the current directory to the devbox, after /exit (or /lift from inside it):
# carry the checkout's git state (branch tip plus uncommitted work), copy the transcript, and
# start dclaude on it in the box's tmux session for this directory, on the login slot the session
# ran on here (the statusline's record for that session id, or --acct). It ends by confirming that
# claude is up on that session id with a Discord thread. Paths match on both machines through the
# /Users/bryan bridge, so nothing is rewritten. Every run appends to ~/.claude/state/lift.log.
#
# Usage:
#   cd ~/dev/<project>
#   scripts/lift-to-vps.sh                   # newest session in cwd
#   scripts/lift-to-vps.sh <session-id>      # a specific session uuid
#   scripts/lift-to-vps.sh -a --acct ent     # attach once it is up, on the ent login; other flags go to dclaude
#   scripts/lift-to-vps.sh --no-start        # carry code and transcript, print the resume command
#   scripts/lift-to-vps.sh --verify          # only check that the box session for this cwd is up

set -euo pipefail

LOG="$HOME/.claude/state/lift.log"
mkdir -p "$(dirname "$LOG")"
printf '\n=== %s lift%s (cwd %s)\n' "$(date '+%F %T')" "$([ $# -eq 0 ] || printf ' %q' "$@")" "$PWD" >>"$LOG"
exec 3>&1 4>&2 > >(tee -a "$LOG") 2>&1

REMOTE="${LIFT_REMOTE:-${VPS_HOST:-devbox}}"
HERE="$(cd "$(dirname "$0")" && pwd)"
SESSION_ID=""; ATTACH=0; START=1; VERIFY=0; ACCT=""; DCLAUDE_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    -a|--attach)      ATTACH=1; shift;;
    --no-start)       START=0; shift;;
    --verify)         VERIFY=1; shift;;
    -h|--help)        sed -n '2,15p' "$0"; exit 0;;
    --acct)           [ $# -ge 2 ] || { echo "lift: --acct needs team|ent" >&2; exit 2; }
                      ACCT="$2"; shift 2;;
    --effort|--model) [ $# -ge 2 ] || { echo "lift: $1 needs a value" >&2; exit 2; }
                      DCLAUDE_ARGS+=("$1" "$2"); shift 2;;
    -*)               DCLAUDE_ARGS+=("$1"); shift;;
    *)                [ -z "$SESSION_ID" ] || { echo "lift: unexpected argument '$1' (the session id is already $SESSION_ID)" >&2; exit 2; }
                      SESSION_ID="$1"; shift;;
  esac
done
case "$ACCT" in ""|team|ent) ;; *) echo "lift: --acct must be team or ent (got '$ACCT')" >&2; exit 2 ;; esac

die() { echo "lift: $*" >&2; exit 1; }
# the script comes on stdin; every argument is quoted for the remote login shell
rsh() { local q; q=$(printf '%q ' "$@"); ssh "$REMOTE" "bash -l -s -- $q"; }

# up = the box pane carries this session id with its prompt drawn (a dialog hides it) and the daemon has its thread
verify() {
  local thread
  if thread=$(rsh "$NAME" "$SESSION_ID" "${LIFT_VERIFY_TIMEOUT:-90}" <<'EOF'
name=$1 sid=$2 timeout=$3 t="=$1:"
for _ in $(seq 1 $((timeout / 3))); do
  if [ "$(tmux display-message -p -t "$t" '#{@claude_session_id}' 2>/dev/null)" = "$sid" ] \
      && tmux capture-pane -p -t "$t" 2>/dev/null | grep -q 'bypass permissions on'; then
    thread=$(curl -fsS -m 5 -G http://127.0.0.1:7777/sessions --data-urlencode "key=$name" -H "x-daemon-token: $DISCORD_DAEMON_TOKEN" 2>/dev/null \
      | python3 -c 'import json, sys; print((json.load(sys.stdin).get("session") or {}).get("threadId") or "")' 2>/dev/null) || true
    [ -z "$thread" ] || { echo "$thread"; exit 0; }
  fi
  sleep 3
done
echo "lift: the box session '$name' is not up on $sid after ${timeout}s; its pane shows:" >&2
tmux capture-pane -p -t "$t" 2>/dev/null | grep -v '^$' | tail -15 >&2
exit 1
EOF
  ); then
    echo "  verified: $(date '+%T') claude is up on $SESSION_ID in tmux '$NAME' on $REMOTE, Discord thread $thread"
  else
    echo "lift: $(date '+%T') not verified (above); cvps to look"
    return 1
  fi
}

DIR="$HOME/.claude/projects/$(echo "$PWD" | sed 's/[^A-Za-z0-9]/-/g')"
[ -d "$DIR" ] || die "no claude project dir for $PWD (expected $DIR)"
if [ -n "$SESSION_ID" ]; then
  JSONL="$DIR/$SESSION_ID.jsonl"
  [ -f "$JSONL" ] || die "no jsonl for session $SESSION_ID (expected $JSONL)"
else
  JSONL=$(ls -t "$DIR"/????????-*.jsonl 2>/dev/null | head -1)
  [ -n "$JSONL" ] || die "no session transcripts in $DIR"
  SESSION_ID=$(basename "$JSONL" .jsonl)
fi

NAME=$(basename "$PWD")
case "$(dirname "$PWD")" in *-wt) NAME="$(basename "$(dirname "$PWD")")-$NAME" ;; esac
NAME=${NAME//[.:]/_}

if [ "$VERIFY" = 1 ]; then
  verify
  exit
fi

if [ -n "${TMUX:-}" ] && tmux list-panes -a -F '#{@claude_session_id} #{pane_current_command}' 2>/dev/null \
    | awk -v s="$SESSION_ID" '$1 == s && $2 !~ /^-?(ba|z|da|fi)?sh$/ { f = 1 } END { exit !f }'; then
  die "session $SESSION_ID is still running in tmux: /exit it first, or run /lift inside it"
fi

if [ -z "$ACCT" ]; then
  tier=$(python3 -c 'import json, sys; print((json.load(open(sys.argv[1])).get("slotPin") or {}).get("tier", ""))' \
    "${TMPDIR:-/tmp}"/claude-statusline/"$SESSION_ID".json 2>/dev/null) || tier=""
  case "$tier" in
    team)       ACCT=team ;;
    enterprise) ACCT=ent ;;
    *)          die "no record of which login session $SESSION_ID ran on; rerun with --acct team|ent" ;;
  esac
fi

echo "  cwd:      $PWD"
echo "  session:  $SESSION_ID ($(du -h "$JSONL" | cut -f1))"
echo "  remote:   $REMOTE"
echo "  acct:     $ACCT"

if TOP=$(git rev-parse --show-toplevel 2>/dev/null); then
  COMMON=$(cd "$(git rev-parse --git-common-dir)" && pwd)
  ssh "$REMOTE" "test -d $(printf %q "$COMMON")" \
    || die "$REMOTE has no repo at $COMMON: scripts/devbox-clone-repos.sh $REMOTE --only <alias>"
  read -r BRANCH HEAD_SHA SNAP < <(cd "$TOP" && "$HERE/wt-carry.sh" make) || true
  [ -n "${SNAP:-}" ] || die "could not snapshot $TOP"
  git push -q --force "$REMOTE:$COMMON" \
    "$HEAD_SHA:refs/carry-in/head/$BRANCH" "$SNAP:refs/carry-in/snap/$BRANCH"

  rsh "$TOP" "$BRANCH" "$HEAD_SHA" <<'EOF' || die "could not create the worktree on $REMOTE"
top=$1 branch=$2 head=$3
[ -e "$top/.git" ] && exit 0
base=$(dirname "$top")
[ -d "$base/.bare" ] || { echo "lift: $top is missing on the box and $base is not a worktree layout" >&2; exit 1; }
git -C "$base/.bare" rev-parse -q --verify "refs/heads/$branch" >/dev/null || git -C "$base/.bare" branch -q "$branch" "$head"
prefix=$(wt_projects 2>/dev/null | awk -v b="$base" '$2 == b { print $1; exit }')
if [ -n "$prefix" ] && [ "$base/$branch" = "$top" ]; then
  # the prefix function asks y/N once, then runs the project's own worktree setup
  printf 'y\n' | "${prefix}a" "$branch" >/dev/null 2>&1 || true
fi
[ -e "$top/.git" ] || git -C "$base/.bare" worktree add -q "$top" "$branch"
EOF

  ssh "$REMOTE" "cd $(printf %q "$TOP") && bash -s -- apply $(printf %q "$BRANCH")" < "$HERE/wt-carry.sh" \
    || die "$REMOTE refused the code state (above); nothing was started"
  echo "  code:     $BRANCH @ ${HEAD_SHA:0:8}$([ "$SNAP" = "$HEAD_SHA" ] || echo ' + uncommitted work')"
  rsh "$TOP" <<'EOF' 2>&1 | sed 's/^/  deps:     /' || true
top=$1
type wt_ensure_deps >/dev/null 2>&1 || { echo "wt_ensure_deps is not loaded on the box (giant-tooling behind?); skipped"; exit 0; }
prefix=$(wt_projects 2>/dev/null | awk -v b="$(dirname "$top")" '$2 == b { print $1; exit }')
wt_ensure_deps "$prefix" "$top" 2>&1 | tail -15
EOF
  if [ -d "$TOP/.giantmem" ] && command -v mutagen >/dev/null; then
    if VPS_HOST="$REMOTE" "$HERE/mutagen-sync-giantmem.sh" "$TOP" >/dev/null 2>&1; then
      echo "  giantmem: synced with mutagen"
    else
      echo "  giantmem: mutagen sync not started (scripts/mutagen-sync-giantmem.sh $TOP)"
    fi
  fi
fi

ssh "$REMOTE" "mkdir -p $(printf %q "$DIR")"
rsync -aq "$JSONL" "$REMOTE:$DIR/"
if [ -d "$DIR/$SESSION_ID" ]; then
  rsync -aq "$DIR/$SESSION_ID/" "$REMOTE:$DIR/$SESSION_ID/"
fi
if [ -d "$HOME/.claude/file-history/$SESSION_ID" ]; then
  ssh "$REMOTE" "mkdir -p ~/.claude/file-history/$SESSION_ID"
  rsync -aq "$HOME/.claude/file-history/$SESSION_ID/" "$REMOTE:.claude/file-history/$SESSION_ID/"
fi

VPS_HOST="$REMOTE" python3 "$HERE/../hooks/devbox_sync.py" --now 2>&1 | sed 's/^/  mcp:      /' || true

RESUME="dclaude --resume $SESSION_ID --acct $ACCT"
[ ${#DCLAUDE_ARGS[@]} -eq 0 ] || RESUME="$RESUME$(printf ' %q' "${DCLAUDE_ARGS[@]}")"

if [ "$START" = 0 ]; then
  cat <<EOF

Resume on $REMOTE:

  cvps                          # tmux on the devbox, same cwd
  $RESUME

EOF
  exit 0
fi

rsh "$NAME" "$PWD" "$RESUME" <<'EOF' || die "code and transcript are on $REMOTE, but the session did not start"
name=$1 cwd=$2 cmd=$3
if tmux has-session -t "=$name" 2>/dev/null; then
  if [ "$(tmux display-message -p -t "=$name:" '#{pane_current_command}')" != bash ]; then
    echo "lift: tmux session '$name' on the box is running something: cvps to look" >&2
    exit 1
  fi
  tmux send-keys -t "=$name:" "cd $(printf %q "$cwd") && $cmd" Enter
else
  tmux new-session -d -s "$name" -c "$cwd" "bash -lc $(printf %q "$cmd")"
fi
EOF

echo "  started:  $(date '+%T') tmux '$NAME' on $REMOTE"
up=0; verify || up=1
echo "  next:     cvps to attach, land to bring it back"
[ "$ATTACH" = 0 ] || exec ssh -t "$REMOTE" "tmux attach -t $(printf %q "=$NAME")" >&3 2>&4
exit "$up"
