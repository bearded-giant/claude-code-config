#!/usr/bin/env bash
# UserPromptSubmit (user) / final Stop (assistant): copy terminal-typed turns into this session's Discord thread
[[ -n "${TMUX_PANE:-}" && -n "${DISCORD_DAEMON_TOKEN:-}" ]] || { cat >/dev/null; exit 0; }
[[ "${CLAUDE_CODE_ENTRYPOINT:-cli}" == sdk* ]] && { cat >/dev/null; exit 0; }
in=$(cat)

post() {
	jq -nc --arg pane "$TMUX_PANE" --arg role "$1" --arg text "$2" '{pane: $pane, role: $role, text: $text}' |
		curl -fsS -m 3 -o /dev/null -X POST \
			-H "x-daemon-token: $DISCORD_DAEMON_TOKEN" -H 'content-type: application/json' \
			--data-binary @- "${DISCORD_DAEMON_URL:-http://127.0.0.1:7777}/mirror" 2>/dev/null
}

case "${1:-}" in
user)
	prompt=$(jq -r '.prompt // ""' <<<"$in" 2>/dev/null)
	# a discord turn already lives in the thread, and its reply goes out through the reply tool
	if [[ "$prompt" == *'<channel source="discord"'* ]]; then
		tmux set-option -p -t "$TMUX_PANE" @claude_turn_src discord 2>/dev/null
		exit 0
	fi
	tmux set-option -p -t "$TMUX_PANE" @claude_turn_src terminal 2>/dev/null
	[[ "$prompt" == /* ]] || post user "$prompt"
	;;
assistant)
	[[ "$(tmux show-option -pqv -t "$TMUX_PANE" @claude_turn_src 2>/dev/null)" == discord ]] && exit 0
	text=$(jq -r '.last_assistant_message // ""' <<<"$in" 2>/dev/null)
	if [[ -z "$text" ]]; then
		transcript=$(jq -r '.transcript_path // ""' <<<"$in" 2>/dev/null)
		[[ -f "$transcript" ]] && text=$(tail -n 400 "$transcript" |
			jq -rs '[.[] | select(.type == "assistant") | .message.content | if type == "array" then [.[] | select(.type == "text") | .text] | join("\n") else . end | select(. != "")] | last // ""' 2>/dev/null)
	fi
	post assistant "$text"
	;;
esac
exit 0
