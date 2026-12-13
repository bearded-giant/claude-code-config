#!/usr/bin/env bash
# PreToolUse AskUserQuestion: post the question to this session's Discord thread; the daemon types a thread reply into the dialog
[[ -n "${TMUX_PANE:-}" && -n "${DISCORD_DAEMON_TOKEN:-}" ]] || { cat >/dev/null; exit 0; }
[[ "${CLAUDE_CODE_ENTRYPOINT:-cli}" == sdk* ]] && { cat >/dev/null; exit 0; }
jq -c --arg pane "$TMUX_PANE" '{pane: $pane, questions: .tool_input.questions}' 2>/dev/null |
	curl -fsS -m 3 -o /dev/null -X POST \
		-H "x-daemon-token: $DISCORD_DAEMON_TOKEN" -H 'content-type: application/json' \
		--data-binary @- "${DISCORD_DAEMON_URL:-http://127.0.0.1:7777}/ask" 2>/dev/null
exit 0
