#!/usr/bin/env bash
# Laptop <-> devbox mutagen sessions for the state dirs that are not git repos:
# claude transcripts, the Obsidian vault, the claude.ai usage cache (mac-only fetch,
# mirrored one way so the devbox statusline and discord /usage show it), and the box's session
# bundles (copied one way to the laptop archive, so nothing of value lives only on the box). Idempotent.
#
# Usage:
#   scripts/mutagen-sync-state.sh                # host $VPS_HOST, default devbox
#   scripts/mutagen-sync-state.sh --recreate     # terminate + recreate the sessions

set -euo pipefail

VPS_HOST="${VPS_HOST:-devbox}"
REMOTE_HOME="/Users/bryan"
RECREATE="${1:-}"

# name|local|remote|comma-separated ignores|sync mode (default two-way-resolved; a trailing "<-" makes the box the source)
SESSIONS=(
  "claude-projects|$HOME/.claude/projects|$REMOTE_HOME/.claude/projects|"
  "vault|$HOME/Recharge-Notes|$REMOTE_HOME/Recharge-Notes|.git/,.obsidian/workspace*"
  "usage-cache|$HOME/.cache/claude-usage|$REMOTE_HOME/.cache/claude-usage|.lock,*.tmp|one-way-replica"
  "giantmem-bundles|$HOME/giantmem_archive/bundles|$REMOTE_HOME/giantmem_archive/bundles||one-way-safe<-"
)

mutagen daemon start >/dev/null 2>&1 || true
mkdir -p "$HOME/.cache/claude-usage" "$HOME/giantmem_archive/bundles"
ssh "$VPS_HOST" "mkdir -p $REMOTE_HOME/.claude/projects $REMOTE_HOME/Recharge-Notes $REMOTE_HOME/.cache/claude-usage $REMOTE_HOME/giantmem_archive/bundles"

for spec in "${SESSIONS[@]}"; do
  IFS='|' read -r name src dst ignores mode <<<"$spec"
  if mutagen sync list "$name" >/dev/null 2>&1; then
    if [ "$RECREATE" = "--recreate" ]; then
      echo "==> terminating '$name'"
      mutagen sync terminate "$name"
    else
      echo "==> '$name' exists, skipping (--recreate to start over)"
      continue
    fi
  fi
  flags=()
  IFS=',' read -ra pats <<<"$ignores"
  for p in "${pats[@]}"; do [ -n "$p" ] && flags+=(--ignore="$p"); done
  alpha="$src"; beta="$VPS_HOST:$dst"; arrow="<->"
  [ "${mode:-}" = one-way-replica ] && arrow="->"
  case "${mode:-}" in *"<-") mode=${mode%"<-"}; alpha="$VPS_HOST:$dst"; beta="$src"; arrow="<-" ;; esac
  echo "==> creating '$name': $src $arrow $VPS_HOST:$dst"
  mutagen sync create --name="$name" \
    --sync-mode="${mode:-two-way-resolved}" \
    --symlink-mode=posix-raw \
    ${flags[@]+"${flags[@]}"} \
    "$alpha" "$beta"
done

echo
mutagen sync list | grep -E '^Name|^\s*Status'
echo
echo "watch: mutagen sync monitor <name>    sessions pause while Twingate is down and resume on their own"
