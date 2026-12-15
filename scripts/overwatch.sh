#!/usr/bin/env bash
# usage: overwatch.sh on|off|status [tmux session]   (default: the current tmux session)
set -u
cmd="${1:-status}"
sess="${2:-$(tmux display -p '#S' 2>/dev/null)}"
[[ -n "$sess" ]] || { echo "no tmux session: pass one"; exit 2; }
loops() {
	pgrep -f 'context_reset.py --loop' >/dev/null || nohup python3 "$HOME/.claude/hooks/context_reset.py" --loop 15 >/dev/null 2>&1 &
	pgrep -f 'lane_tasks.py --loop' >/dev/null || nohup python3 "$HOME/.claude/scripts/lane_tasks.py" --loop 20 >/dev/null 2>&1 &
}
case "$cmd" in
on)
	tmux set-option -t "$sess" @overwatch on && loops && echo "overwatch on for tmux session $sess"
	;;
off)
	tmux set-option -t "$sess" -u @overwatch && echo "overwatch off for tmux session $sess (sessions listed in config/context_reset.json stay on)"
	;;
status)
	echo "session $sess: @overwatch=$(tmux show-option -qv -t "$sess" @overwatch)"
	echo "listed in config: $(python3 -c 'import json,sys;print(sys.argv[1] in json.load(open(sys.argv[2])).get("tmux_sessions",[]))' "$sess" "$HOME/.claude/config/context_reset.json" 2>/dev/null)"
	pgrep -fl 'context_reset.py --loop|lane_tasks.py --loop' | cut -c1-90
	tmux list-panes -s -t "$sess" -F '#{window_name} ctx=#{@claude_ctx} #{@claude_state}' | grep 'ctx=[0-9]'
	;;
*) sed -n 2p "$0"; exit 2 ;;
esac
