#!/usr/bin/env bash
# usage: lanewatch.sh on|off|status [tmux session] | install | uninstall | watch <instance> [seconds] | unwatch <instance>   (default session: the current one)
set -u
cmd="${1:-status}"
AGENTS="$HOME/Library/LaunchAgents"
LOGS="$HOME/.local/state/claude-lanewatch"
LOOPS=("reset|$HOME/.claude/hooks/context_reset.py|15" "lanes|$HOME/.claude/scripts/lane_tasks.py|20" "tick|$HOME/.claude/scripts/lanewatch_tick.py|60")

plist_of() { echo "$AGENTS/com.beardedgiant.lanewatch-$1.plist"; }

install() {
	local py name script secs plist
	py="$(python3 -c 'import sys;print(sys.executable)')"
	mkdir -p "$AGENTS" "$LOGS"
	for spec in "${LOOPS[@]}"; do
		IFS='|' read -r name script secs <<<"$spec"
		plist="$(plist_of "$name")"
		cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.beardedgiant.lanewatch-$name</string>
<key>ProgramArguments</key><array><string>$py</string><string>$script</string><string>--loop</string><string>$secs</string></array>
<key>EnvironmentVariables</key><dict><key>PATH</key><string>$PATH</string><key>HOME</key><string>$HOME</string><key>TZ</key><string>${TZ:-America/New_York}</string></dict>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>ThrottleInterval</key><integer>30</integer>
<key>StandardOutPath</key><string>$LOGS/$name.out.log</string>
<key>StandardErrorPath</key><string>$LOGS/$name.out.log</string>
</dict></plist>
EOF
		launchctl bootout "gui/$UID" "$plist" 2>/dev/null
		# the loop keeps one copy per pidfile: a nohup copy left running would make launchd's exit and respawn
		pkill -f "$script --loop" 2>/dev/null
		sleep 1
		launchctl bootstrap "gui/$UID" "$plist" && echo "loaded com.beardedgiant.lanewatch-$name"
	done
}

# one tick instance on its own schedule, with none of the three loops installed
watch() {
	local name="$1" secs="${2:-900}" py plist
	py="$(python3 -c 'import sys;print(sys.executable)')"
	plist="$(plist_of "tick-$name")"
	mkdir -p "$AGENTS" "$LOGS"
	cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.beardedgiant.lanewatch-tick-$name</string>
<key>ProgramArguments</key><array><string>$py</string><string>$HOME/.claude/scripts/lanewatch_tick.py</string><string>--once</string><string>$name</string></array>
<key>EnvironmentVariables</key><dict><key>PATH</key><string>$PATH</string><key>HOME</key><string>$HOME</string><key>TZ</key><string>${TZ:-America/New_York}</string></dict>
<key>RunAtLoad</key><true/>
<key>StartInterval</key><integer>$secs</integer>
<key>StandardOutPath</key><string>$LOGS/tick-$name.out.log</string>
<key>StandardErrorPath</key><string>$LOGS/tick-$name.out.log</string>
</dict></plist>
EOF
	launchctl bootout "gui/$UID" "$plist" 2>/dev/null
	launchctl bootstrap "gui/$UID" "$plist" && echo "loaded com.beardedgiant.lanewatch-tick-$name, every ${secs}s"
}

loops() {
	local name script secs
	for spec in "${LOOPS[@]}"; do
		IFS='|' read -r name script secs <<<"$spec"
		if [[ -f "$(plist_of "$name")" ]]; then
			launchctl print "gui/$UID/com.beardedgiant.lanewatch-$name" >/dev/null 2>&1 || launchctl bootstrap "gui/$UID" "$(plist_of "$name")"
		else
			pgrep -f "$script --loop" >/dev/null || nohup python3 "$script" --loop "$secs" >/dev/null 2>&1 &
		fi
	done
}

case "$cmd" in
install) install ;;
uninstall)
	for spec in "${LOOPS[@]}"; do
		IFS='|' read -r name _ _ <<<"$spec"
		launchctl bootout "gui/$UID" "$(plist_of "$name")" 2>/dev/null
		rm -f "$(plist_of "$name")" && echo "removed com.beardedgiant.lanewatch-$name"
	done
	;;
watch) watch "${2:?instance name}" "${3:-900}" ;;
unwatch)
	launchctl bootout "gui/$UID" "$(plist_of "tick-${2:?instance name}")" 2>/dev/null
	rm -f "$(plist_of "tick-$2")" && echo "removed com.beardedgiant.lanewatch-tick-$2"
	;;
on | off | status)
	sess="${2:-$(tmux display -p '#S' 2>/dev/null)}"
	[[ -n "$sess" ]] || { echo "no tmux session: pass one"; exit 2; }
	case "$cmd" in
	on) tmux set-option -t "$sess" @lanewatch on && loops && echo "lanewatch on for tmux session $sess" ;;
	off) tmux set-option -t "$sess" -u @lanewatch && echo "lanewatch off for tmux session $sess (sessions listed in config/context_reset.json stay on)" ;;
	status)
		echo "session $sess: @lanewatch=$(tmux show-option -qv -t "$sess" @lanewatch)"
		echo "listed in config: $(python3 -c 'import json,sys;print(sys.argv[1] in json.load(open(sys.argv[2])).get("tmux_sessions",[]))' "$sess" "$HOME/.claude/config/context_reset.json" 2>/dev/null)"
		for spec in "${LOOPS[@]}"; do
			IFS='|' read -r name _ _ <<<"$spec"
			echo "$name: $(launchctl print "gui/$UID/com.beardedgiant.lanewatch-$name" 2>/dev/null | awk '/^\tstate =|^\tpid =/{printf "%s ", $0}' | tr -s '\t ' ' ')"
		done
		tmux list-panes -s -t "$sess" -F '#{window_name} ctx=#{@claude_ctx} #{@claude_state}' | grep 'ctx=[0-9]'
		;;
	esac
	;;
*) sed -n 2p "$0"; exit 2 ;;
esac
