# Cloud Claude on the devbox

Claude Code sessions that run on a GCP devbox, each one with its own Discord thread, started and steered from a phone or from the laptop. The laptop stays the place where you think; the devbox is where long sessions live. Architecture and flows: [`cloud-claude-architecture.md`](cloud-claude-architecture.md). Extending the daemon: [`../HACKING.md`](../HACKING.md). Things that bit us before: [`cloud-claude-lessons.md`](cloud-claude-lessons.md).

## What runs where

| Piece | Where | Notes |
|---|---|---|
| discord-daemon | devbox, user unit `discord-daemon` | owns the Discord gateway, one thread per session directory, HTTP + SSE on loopback `127.0.0.1:7777` |
| session-mcp | inside every claude session on the devbox | registers the session with the daemon, streams its thread into the session |
| `dclaude` | devbox, `~/.local/bin` | `claude` with the Discord channel, bypass permissions, a credentials slot, and the rule that Discord messages get answered in Discord |
| tmux | devbox | one session per repo directory; the daemon spawns into it, `cvps` attaches to it |
| giantmemd + ingest timer | devbox, user units | same memory stack as the laptop, rebuilt from synced files |
| mutagen | laptop daemon, agent on the devbox | carries transcripts, the vault, and per-repo `.giantmem` dirs both ways, and mirrors the laptop's claude.ai usage cache (`~/.cache/claude-usage`) one way to the box |
| doitd | both machines (launchd agent on the laptop, user unit `doitd` on the devbox) | single writer of the doit lists; syncs them with the hosted doit server, so Mutagen never touches them |
| repos | git clones on both machines | push from either side; nothing syncs `.git` |

The devbox is reachable only over Twingate. The laptop's `~/.ssh/config` has `Host devbox` with the hostname, user, and `ForwardAgent yes`, and every script here uses that alias.

### The path bridge

Hooks, `config/repos.csv`, transcript slugs under `~/.claude/projects`, and giantmem keys all carry the laptop's absolute home path. The devbox answers to that same path: `scripts/setup-vps.sh` bind-mounts the devbox home onto it (`BRIDGE` in the script). A bind mount, not a symlink, because `getcwd()` through a symlink returns the physical path and claude would file transcripts under a devbox-only slug. Repos get cloned under the bridged path, `tmux -c` uses it, and every session on the devbox then has the same cwd string as on the laptop.

`$BRIDGE` below means that path. Always `cd` through it on the box, never through the physical home: a session started from the physical path gets its own transcript slug and its own giantmem key, and nothing you synced applies to it.

## Bootstrap

1. Add `Host devbox` to `~/.ssh/config` and check `ssh devbox true`.
2. From the laptop run `scripts/bootstrap-vps.sh devbox`. It syncs your git config and global ignore file, your shell dotfiles and `.creds.secret`, pulls the `claude-code-config` clone on the box (or seeds it with rsync the first time), cross-builds giantmem, copies the daemon `.env` and `access.json` if the box has none, then streams `scripts/setup-vps.sh` over ssh. Setup is idempotent: bridge, apt deps, the Twingate client with its bypass unit, bun, node shim, claude CLI, gh and glab, giantmem units, stow of `~/.claude`, `settings.local.json` (bypass permissions, xhigh effort, the Discord plugin off), the daemon unit, `~/.claude-devbox.sh`, the `dclaude` link, the MCP registration. `--skip-embed` skips the sentence-transformers venv (slow, large), `--skip-lsp` the language servers, `--restore <tar.age>` feeds a daemon state backup.
3. Clone the repos: `scripts/devbox-clone-repos.sh devbox` reads `config/repos.csv` and recreates the `-wt/.bare` worktree layouts under the bridged path. `--dry-run` prints the manifest, `--only <alias>` does one repo. GitLab goes over https: the credential helper uses `GITLAB_TOKEN` when the shell or `.creds.secret` has one, and the box's `glab` login otherwise. GitHub goes over ssh.
4. Log in on the box, one slot per account: `claude-team auth login`, then `claude-ent auth login`. Each prints a URL to open in the laptop browser. The authorize page grants whatever organization is active in that browser and shows no selector, so switch organization on claude.ai first, or open the URL in a private window and pick the organization at sign-in. Check with `claude-ent auth status | grep subscriptionType`. Ignore `orgName` in that output: it comes from the shared `~/.claude.json` and names whichever slot logged in or refreshed last, so both slots can show the same organization.
5. Bot token: regenerate it in the Discord developer portal, put it in `~/.claude/channels/discord/.env` as `DISCORD_BOT_TOKEN` on both machines, `systemctl --user restart discord-daemon`, and look for `gateway connected as <bot>` in `journalctl --user -u discord-daemon`. `DISCORD_SESSIONS_CHANNEL_ID` is the channel that holds the threads; a private channel needs the bot added as a member. In that channel the bot needs Manage Threads to delete threads (`kill`, `prune`, `tidy`, and the dormant cleanup) and Read Message History for `tidy`; a delete Discord refuses is counted in the DM reply and logged. The daemon also deletes the "started a thread" notice Discord posts in the channel for each thread it opens. Those notices are the bot's own messages, so that needs no extra permission; if Discord refuses anyway, the daemon logs it once and granting Manage Messages there clears it.
6. Allowlist your Discord user id in `access.json` (`allowFrom`).
7. Git from unattended sessions: add the devbox's `~/.ssh/id_ed25519.pub` (setup prints it) to GitHub, then `gh auth login --git-protocol ssh` and `glab auth login --hostname <gitlab host>` on the box (add `--token "$GITLAB_TOKEN"` when your `.creds.secret` exports one). That login is also what git uses for GitLab when no `GITLAB_TOKEN` is set, so a laptop that keeps its token in the keyring needs nothing synced.
8. State sync from the laptop: `scripts/mutagen-sync-state.sh` creates the `claude-projects` and `vault` sessions; `scripts/mutagen-sync-giantmem.sh <alias|path>` adds a repo's `.giantmem` dirs. Sessions pause while Twingate is down and resume on their own.
9. doit lists come from the doit server, not from Mutagen. Mint a token for the box (`doit-server-token add devbox`, run where the server's `DATABASE_URL` is at hand) and store it on the box as `~/.local/state/doit/token`, mode 0600. On the box, with `~/.local/share/nvim/doit/lists` empty: `doit sync clone --server <server-url>`, then `DOIT_SERVER_URL=<server-url> doit daemon install`. The daemon pushes edits made on the box at once and pulls the laptop's edits every 10 s. A longer pull (`DOIT_SYNC_INTERVAL_MS=<ms>` on the same install command) lets the server's database sleep between pulls, and `doit sync pull` then fetches on demand. `doit daemon status` shows the server and the interval. Setup reruns `doit daemon install`, which keeps both settings. The do-it.nvim README section "Daemon and Hosted Sync" has the rest.

## Twingate on the box

The box runs its own Twingate client for hosts that only resolve to private addresses, such as `recharge-auth.prod.rechargeapps.net`. Setup installs it, points it at the `recharge` network (`TWINGATE_NETWORK`), and enables it at boot.

Two kinds of traffic have to stay off the tunnel, and `scripts/twingate-bypass.sh` handles both. Setup installs it as `/usr/local/sbin/twingate-bypass`, run by the `twingate-bypass` system unit before `twingate.service`. Laptop ssh reaches the box through a Twingate connector inside stage, and Twingate routes the stage ranges into its tunnel, so without the bypass the replies leave through `sdwan0` and ssh dies the moment the client connects. The unit adds `ip rule from <box address> lookup 101`, where table 101 holds only the box's default route, so whatever answers an inbound connection leaves by the box's own interface. GitLab keeps its direct path: a resolver drop-in (`/etc/systemd/resolved.conf.d/twingate-bypass.conf`) sends `gitlab.rechargeapps.net` and its CNAME target to the GCP resolver instead of Twingate's, and a rule sends its address to table 101, so git never waits on a Twingate sign-in. The box's own `10.101.0.0/16` range gets the same rule. When another Twingate resource covers something the box reaches natively, add it to `BYPASS_TO` in the script and rerun `sudo bash scripts/twingate-bypass.sh --install`.

Sign-ins come in two kinds. The session login lasts about a week. On top of it, the `prod` resource sits behind a second sign-in that lasts a few days and is lost whenever the client restarts, a reboot included. Both are an Okta link whose redirect goes to Twingate's own server, so the link completes in any browser with nothing to tunnel. The daemon reads `twingate status` every five minutes (`TWINGATE_CHECK_MS`, 0 turns it off). When `prod` (`TWINGATE_AUTH_RESOURCE`) is locked it asks Twingate for a sign-in, and it DMs each new link to the allowlisted users, at most once every six hours. A link lives only a few minutes and dies once used, so when one reports a session error, DM `twingate`: it shows the state and the current link, asking Twingate for a new one when the old one is gone. From the laptop, `scripts/devbox-auth.sh twingate` opens the link in the browser and returns once the box reports it signed in.

Never test routing changes on the box without a dead-man switch. `sudo systemd-run --on-active=12min --unit=tg-deadman /bin/sh -c "[ -f /tmp/tg-keep ] || /usr/bin/twingate stop"` stops the client after 12 minutes unless `/tmp/tg-keep` exists, so ssh comes back on its own. If it does not, reach the box with `gcloud compute ssh --tunnel-through-iap` or the serial console and run `sudo twingate stop`.

## Starting a session

### From the laptop

`cvps` from a repo directory attaches a devbox tmux session named after that directory, started in the same path. Inside a `-wt` layout the name is `<base>-wt-<branch>`, so `dev/python/cc-wt/master` becomes `cc-wt-master`. From your home directory `cvps` opens the `main` session. `cvps-shell` is a plain ssh. The tmux session is just a shell until you start claude in it:

```
dclaude                                  # team slot, xhigh effort
dclaude --acct ent                       # enterprise slot
dclaude --acct ent --effort max          # one heavy run; any claude flag passes through
dclaude --resume <session-id>            # pick up a laptop session that mutagen already delivered
```

| Flag or variable | Effect |
|---|---|
| `--acct team\|ent` | credentials slot (`CLAUDE_SECURESTORAGE_CONFIG_DIR`); `DCLAUDE_ACCT` sets the default |
| `--effort <level>` | per-session override. The default is xhigh from the box's `settings.local.json`; `/effort` changes it inside the session |
| `--model <name>`, `--resume <id>`, anything else | passed straight to `claude` |

Inside tmux, `dclaude` also answers the three dialogs an interactive claude shows and that no flag can skip: the development-channels warning, a fresh folder's trust prompt, and the external CLAUDE.md imports prompt. That watcher stops once the prompt is up. `dclaude` appends one rule to the system prompt: messages tagged `<channel source="discord">` get answered with the `reply` tool, chat_id from the tag. A session started with plain `claude` still receives thread messages (the `discord` MCP is user-scope) but answers only in its terminal, so always use `dclaude` on the box.

### From the phone

DM the bot. Sessions never read DMs; DMs are control only.

| DM | Effect |
|---|---|
| `start [relpath] [--acct team\|ent] [--effort low..max] [--model opus\|sonnet\|fable]` | spawn `dclaude` in a tmux session at `$BRIDGE/<relpath>` (`mkdir -p` if missing); no path: `sandbox/`, a throwaway directory outside any repo |
| `projects` | repos and worktrees under `dev/` on the box, to depth 3; paste one back into `start` |
| `list` | every session as a link to its thread, with its state (`active` or `dormant`), the git branch of its directory, uptime and heartbeat age. A label repeats only when two sessions run in one directory at once; those rows also carry a short id. A label resolves to its one active session, and anything ambiguous asks for the short id (or at least its first 4 characters). A session dormant for 14 days (`DORMANT_PRUNE_DAYS`) drops off the list and its thread is deleted |
| `status <label\|id>` | one session in detail |
| `send <label> <text>` | message that session without opening its thread; the text also shows in the thread |
| `tail <label> [n]` | last n inbox events |
| `kill <label\|id>` | hard-remove the registry entry and delete its thread |
| `prune` | drop every dormant entry at once and delete their threads; the daemon does the same on its own for entries dormant longer than `DORMANT_PRUNE_DAYS` (default 14) |
| `tidy [--yes]` | list the threads in the sessions channel that the bot opened and no registry entry points at (active and archived), plus the bot's leftover "started a thread" notices; `tidy --yes` deletes them and replies with counts. Threads and messages from anyone else stay |
| `twingate` | the box's Twingate state, plus the sign-in link when the session login or the `prod` resource needs one. The daemon also DMs each new link on its own (see Twingate on the box) |
| `restart <label\|id>\|all [--force] [--dry-run]` | relaunch claude in its tmux pane on the same transcript, `--acct`/`--effort`/`--model` and Discord thread; a pane mid-turn, waiting on a question, or running a background shell restarts once idle unless `--force`. `remote-control` is skipped: it asks to enable and pick a spawn mode on every start, so restart it by hand; a relaunch that fails leaves a shell with the error in the pane |

The relpath is relative to the bridged home, so `start dev/python/cc-wt/master --acct ent` starts the monolith session. The tmux session and the Discord thread take the directory's name (worktree dirs: `<base>-wt-<branch>`), the same name `cvps` uses, so `cvps` from that directory on the laptop attaches to the session the phone started. `start` into a directory whose tmux session already exists reports the clash and creates nothing. `start` has no resume; a phone-started session is always fresh.

Each directory has one thread. A new session in a directory takes over the thread of the session that ran there before, unarchives it, and posts `session <label> online` in it within a few seconds; the earlier messages stay in the thread, but the new session only knows them if it resumed that transcript. A second session running in the same directory at the same time gets a thread of its own, named `<label>-<4 hex>`, and the next session there after it ends takes that thread over. Reply in the thread to talk to it; the thread link is `https://discord.com/channels/<guild id>/<thread id>`, or open the sessions channel and use the Threads view.

When the session asks a question (AskUserQuestion), the question and its numbered options also land in the thread. Reply with a number to pick that option, or with any other text to answer in your own words; the daemon types it into the waiting dialog and marks your reply with ✅. That works for one single-select question; several questions or multi-select still need tmux (`cvps`). A reply after you already answered in tmux goes to the session as an ordinary message. Start a thread message with `!` to run a command in that session: `!restart [--force]` relaunches it through the same path as the DM `restart`, and anything else (`!wrap <args>`, `!compact`, `!clear`, any skill) is typed into the session's pane as the matching slash command. A leading `/` works the same, but Discord's own command picker intercepts names it knows, `/clear` among them, so `!` is the dependable form. A busy session gets it when its turn ends, an open question has to be answered first, and `!exit` and `!quit` are refused because nothing could start the session again from the thread. About 1.5 s after a command goes into the pane, the daemon posts the pane's screen back as a code block (the bottom lines that fit one Discord message), with any link on it repeated above the block so it stays tappable; that is how a dialog such as `/mcp`, `/plugin`, `/model` or `/config` shows up in the thread. To roll a session over from the thread: `!wrap`, whose reply on the box ends with the handoff's paste prompt as a fenced block, then `!clear`, then paste that block as a new message. The thread and session stay; only the context resets. `!usage` is answered by the daemon instead: it posts the session's statusline as plain text plus context, session cost and any rate limits, from the snapshot the statusline writes every 30 s. The 5h, 7d and spend-cap gauges come from the laptop, because only the Mac can read the claude.ai cookies; `scripts/mutagen-sync-state.sh` mirrors that cache to the box, and the gauges go stale while the laptop sleeps. The daemon replies in the thread with what happened. Set `"ackReaction": "👀"` in `access.json` to see every thread message the daemon hands to a session; a server's custom emoji goes in as `name:id` (`"bg:<emoji id>"`), with the id from the server's emoji list.

| Thread command | Effect |
|---|---|
| `!screen` | posts the pane's screen without sending anything |
| `!<item>` with a menu open | picks that row by name: `!reconnect`, `!authenticate`, `!back`, or a server such as `!neon` or `!atlassian` for `plugin:kai:atlassian`. A shared start is enough (`!authorize` finds `Authenticate`), and a name that fits two rows asks which. It steps the pointer one row at a time and re-reads it, so headers that cannot be selected never throw it off, then presses enter and posts the screen. A command that names no row is refused rather than typed into the menu |
| `!down`, `!up 3`, `!enter`, `!esc` | one key, or a key repeated, without `!keys` |
| menu buttons | any reply posted while a menu is open carries a dropdown of its rows plus `↑`, `↓`, `enter`, `esc` and `refresh` buttons. Picking a row or tapping a button drives the pane and rewrites that same message with the new screen, so a whole `/mcp` reconnect or sign-in needs no typing after `!mcp` |
| `!keys <keys>` (or `!key`) | sends keys to the pane whatever state the session is in, then posts the screen. Keys: `up`, `down`, `left`, `right`, `enter`, `esc`, `tab`, `space`, `bs`, `pgup`, `pgdn`, digits and single letters, and `"quoted text"` typed as is (a phone's curly quotes count). Unknown keys are refused with that list. while a menu is open the screen echo shows only the dialog |
| `!callback <url>` | GETs a `http://localhost:<port>/...` or `http://127.0.0.1:<port>/...` address from the daemon, which runs on the box next to the session, and replies with the status code and the screen; anything else is refused |

MCP sign-in from the laptop is one command: `scripts/devbox-auth.sh <server>` from the session's directory (or `--session <label>` from anywhere) drives the box session's `/mcp` to that server's authenticate entry, tunnels its callback port over ssh, opens the sign-in in the laptop browser, and returns once the box reports the server signed in. Tokens are kept per login slot on the box, so one sign-in covers every box session on that slot. A server synced to the box after a session started only shows up in that session after `!restart`.

MCP sign-in from the phone: `!mcp`, then `!<server>` and `!authenticate`, and open the authorize link the screen echo posts. Claude Code waits for the sign-in on a callback listener on the box, so after you approve, the phone's browser lands on a failed `http://localhost:<port>/callback?code=...` page; copy that page's address into `!callback <url>` and the screen shows whether the server connected. When `/mcp` shows a box for the redirect address, `!keys "<url>" enter` pastes it there instead. Signing in from the laptop skips the copy: the screen reply prints `ssh -N -L <port>:localhost:<port> devbox` for that sign-in's port, and with it running the browser's redirect reaches the box's listener directly.

## Moving a session between machines

Transcripts live under `~/.claude/projects/<slug>/<session id>.jsonl`, where the slug is the cwd with `/` replaced by `-`. The `claude-projects` mutagen session carries that directory both ways within seconds, and the bridge makes the slug identical on both machines, so a resume on either side is a plain `--resume`.

Turns typed in the box's tmux show up in the session's thread too (`hooks/discord_mirror.sh`): the prompt quoted under **terminal:** and the final reply after it, so switching between `cvps` and Discord keeps one history. Turns that started in Discord are not posted twice.

Laptop to devbox is one command: type `/lift` in the session (`commands/lift.md`, `scripts/lift-from-session.sh`). The command ships disabled as `commands/lift.md.disabled`; rename it to `lift.md` to turn it back on. When the turn ends it sends `/exit` to the pane and runs `lift` there with the session's id, so the output lands where you are looking; it needs tmux, and it refuses, leaving the session up, when the box is unreachable over ssh. By hand it is `/exit` and then `lift` (`scripts/lift-to-vps.sh`) from the session's directory; `lift` refuses while that session is still running in a tmux pane, since both sides would then write the same conversation. It carries the checkout's git state to the box, creates the worktree there with the project's prefix function when it is missing, copies the transcript, and starts `dclaude --resume <id>` in the box's tmux session for that directory, so the Discord thread appears. The git state is the branch tip plus uncommitted and untracked work, pushed straight into the box's repo over ssh as a snapshot commit that never touches the index, the branch history, or the shared remote. The box session starts on the same login the laptop session used: `/lift` reads the session's own slot (`claude-team` or `claude-ent`), `lift` by hand reads the slot the statusline recorded for that session id, and both refuse rather than guess; `--acct team|ent` overrides. `/lift` takes flags only and refuses any other text before it exits the session. `lift -a` attaches once the session is up, `lift --no-start` stops after the copy and prints the resume command, `lift <session-id>` picks a session other than the newest, and `--effort` and `--model` go to `dclaude`. Each run appends every step to `~/.claude/state/lift.log`, from `/lift` being typed to the end, and finishes by confirming that the box pane carries the session id with its prompt drawn and that the daemon has its Discord thread; a dialog or a crash shows up there as `not verified` with the pane's last lines. `lift --verify` runs only that check for the directory's newest session, or `lift --verify <session-id>`. It refuses, and changes nothing, when the box's checkout has uncommitted work that was never carried or commits the laptop lacks.

Devbox to laptop is `land` (`scripts/land-from-vps.sh`) from the same directory, or `land <label|id>` from anywhere, taking the label or short id Discord `list` shows; it asks the daemon for that session's directory and works from there. It exits the box session if it is idle (`--force` exits it mid-turn), carries the git state back the same way, copies the transcript, and resumes the session on the laptop on the login the box session ran on (the box statusline's record for that session id; with no record it stops and prints both resume commands): `--acct team|ent` overrides, `--no-resume` stops after the sync.

Both directions deliver staged and unstaged changes as unstaged, and leave ignored files such as `.env` and dependency directories behind. Tracked files that each machine rewrites for itself go in the repo's `.carry-skip`, one path per line: neither side sends its copy and the receiver keeps its own. `claude-code-config` lists the `plugins/*.json` files Claude Code rewrites with machine paths. The manual path still works: `cvps` from the directory and `dclaude --resume <id>`, or `dclaude --continue` for the newest transcript there, and `claude --resume <id>` on the laptop. A resumed session lands in its directory's thread on the box like any other new session. `CLAUDE_SESSION_ID=<daemon id> dclaude --resume <claude id>` keeps that exact registry entry and its thread, which is what DM `restart` does; `status <label>` shows the daemon id.

## Directories on the box

| Path | Use |
|---|---|
| `$BRIDGE/sandbox/` | throwaway sessions not tied to a repo: `start` with no path lands here. The SessionStart hooks drop a `.giantmem/` in it; harmless |
| `$BRIDGE/dev/...` | repos, same layout as the laptop, cloned by `devbox-clone-repos.sh` |
| `$BRIDGE/.claude/projects` | transcripts, synced |
| `$BRIDGE/giantmem_archive/bundles` | the box's session bundles, copied one way to the laptop's archive by the `giantmem-bundles` mutagen session (giantmem indexes them there); a session that ran on both machines keeps the laptop's `bundle.json` and transcript copy, which shows as mutagen conflicts and loses nothing, since the live transcript syncs through `.claude/projects` |
| `$BRIDGE/.local/share/nvim/doit` | doit lists, a replica that doitd keeps in step with the doit server (`session.json` stays per machine) |
| `$BRIDGE/Recharge-Notes` | the vault, synced |
| `<repo>/.giantmem` | synced only for repos you added with `mutagen-sync-giantmem.sh`; everything else about giantmem (the `.db` files) is rebuilt per machine by the ingest timer |

## Repos and worktrees on the box

`devbox-clone-repos.sh` gives every `-wt` row in `repos.csv` the same `.bare` layout as the laptop, with one worktree checked out: the default branch (`cc-wt/.bare` plus `cc-wt/master`). Plain rows get a plain clone. Nothing syncs `.git`, so branches move through the remote: commit and push on one machine, fetch and check out on the other. Push works from unattended sessions (GitLab over https with the token, GitHub over the registered key).

The worktree prefix functions from dotfiles load on the box with their bases under the bridge, so the laptop commands work unchanged in a `cvps-shell`. With the monolith's prefix `cwt` as the example:

| Command | Effect |
|---|---|
| `cwta <branch> [base] [--push]` | add a worktree at `cc-wt/<branch>` for an existing or new branch |
| `cwt <branch>`, `cwt` | switch to that worktree; no argument toggles to the last one |
| `cwtl`, `cwtb`, `cwts` | list worktrees, list branches, status |
| `cwtp`, `cwtf` | pull, fetch |
| `cwtr <branch>` | remove the worktree |
| `cwtprune`, `cwtrepair` | prune stale worktree records, repair the layout |

`lift` creates the box worktree for the session it hands over and, when the checkout has a `.giantmem`, runs `mutagen-sync-giantmem.sh` on it. It then brings the worktree's dependencies in line with its lockfiles (giant-tooling `wt_ensure_deps`: pnpm, bun, yarn, npm or uv by lockfile, `nvm use` from `.nvmrc`), printing the result as `deps:` lines in `~/.claude/state/lift.log`, so the session starts able to run tests. Any other box session gets the same check at start from the `worktree_deps.py` hook, which installs in the background and says so in the session. The box runs real nvm with node 24.11.1 as the default and corepack's `pnpm` and `yarn` shims in `~/.local/bin`, all from `setup-vps.sh`. By hand, for a feature branch you want on both machines: push it from where it exists, `cwta <branch>` on the other machine, then from the laptop `scripts/mutagen-sync-giantmem.sh <alias>`. That script creates one `gm-<alias>-<branch>` session per worktree that exists on both sides and skips the rest, along with any `.giantmem` another mutagen session already covers; a path resolves to its `repos.csv` alias, so run it again after adding a worktree. When the branch is done, `cwtr <branch>` on each machine and `mutagen sync terminate gm-<alias>-<branch>`.

`git worktree list` on the box prints physical home paths for worktrees the clone script made and bridged paths for ones the prefix functions made. Both resolve to the same files; the cwd you start sessions from is what matters, and that stays `$BRIDGE/...`.

`scripts/pull-from-vps.sh <path-under-dev>` commits and pushes box-side edits and pulls them on the laptop in one go, for when a phone session left work uncommitted. It asks before committing on the box, and the laptop checkout must be clean for the pull. Pushed work needs neither: the `repo_autopull.py` SessionStart hook, and the 10-minute timer it installs on each machine, fast-forward claude-code-config, dotfiles, do-it.nvim and giant-tooling on both sides, as long as the checkout is clean, on its default branch, and has no unpushed commits. A session push of one of them from the laptop runs the box's pull straight away, and a claude-code-config pull re-stows `~/.claude`, so the box matches the laptop's last push within seconds; uncommitted laptop edits stay on the laptop. The giant-tooling copy on the box leaves out `giantmem/gui` as a sparse checkout, so the missing GUI does not read as a dirty tree. Anything it skips is listed at the next session start. MCP servers and enabled plugins follow the laptop through the `devbox_sync.py` SessionStart hook, which pushes them whenever they change on the laptop and again on every `lift`; HTTP servers then need one sign-in on the box each (`!mcp` in a thread, pick the server, `!authenticate`, then `!callback` with the failed redirect address). It never commits or pushes, and Mutagen only carries gitignored `.giantmem/`, `~/.claude/projects` and the vault, so the two never feed each other.

## Managing sessions and the daemon

A registry entry is `active` while its session-mcp heartbeats and `dormant` after the claude process exits or the heartbeat lapses. Dormant entries keep their thread id, archive their thread, and stay in `list` as `dormant`. The next session that registers in the same directory replaces the entry and takes over its thread; an `active` entry whose process has exited counts as gone for that, so a crashed session does not leave its directory with a second thread. `CLAUDE_SESSION_ID` reattaches to an entry by id instead. `kill`, `prune` and the `DORMANT_PRUNE_DAYS` cleanup remove entries for good and delete their threads. Only sessions started by `dclaude` register: session-mcp checks that the claude above it runs with `server:discord`, so `claude mcp list`, `claude auth login` and plain `claude` runs open no thread and leave no entry.

Shipping a change to the box after a push to `claude-code-config`:

| Changed | Do |
|---|---|
| scripts (`dclaude`, `setup-vps.sh`, anything under `scripts/`) | `ssh devbox 'bash -lc "git -C $BRIDGE/dev/claude-code-config pull --ff-only"'`; `dclaude` is a symlink into the clone, running sessions keep the old copy until restarted |
| daemon, session-mcp, the unit, setup steps | `scripts/bootstrap-vps.sh devbox --skip-embed --skip-lsp`: pulls, reruns setup, restarts the daemon, then restarts the claude sessions (busy ones once idle) so they load the new hooks, settings and env |
| hooks, `settings.json`, env only | pull as for scripts, then `scripts/devbox-restart.sh [label\|all] [--dry-run] [--force]` from the laptop, or DM `restart all`. A restart drops `/loop` schedules; the transcript, flags and thread carry over |
| giantmem | `make -C giantmem deploy-devbox` in giant-tooling |

Daemon ops on the box: `systemctl --user status discord-daemon`, `journalctl --user -u discord-daemon -f`, `curl -H "x-daemon-token: $DISCORD_DAEMON_TOKEN" http://127.0.0.1:7777/sessions`. From the laptop, `ssh -L 7777:127.0.0.1:7777 devbox` and then `scripts/daemon-cli.sh` against the default URL. `scripts/backup-daemon-state.sh` pulls an age-encrypted copy of `.env`, `access.json`, and `sessions.json`.

State sync: `mutagen sync list` for everything, `mutagen sync list | grep -E '^Name|^Status' | paste - -` for one line per session, `mutagen sync monitor <name>` to watch one. `[Paused]` means Twingate is down on the laptop; it resumes by itself.

The `claude-projects` session carries every transcript under `~/.claude/projects`, so whatever the laptop deletes the box loses too. Three things keep it small: Claude Code drops sessions idle longer than `cleanupPeriodDays` (30 in `settings.json`), removing a worktree on the laptop with its prefix function (`<prefix>r <branch>`) deletes that worktree's session directories, and `giantmem session prune-orphans --delete` clears every directory whose working directory is gone. Run that prune on the laptop only: on the box every repo the box lacks counts as gone, and the deletes sync back. The text of pruned sessions stays searchable in giantmem; only `--resume` for them is lost. The same removal on the box leaves the sessions alone: setup exports `WT_KEEP_CLAUDE_SESSIONS=1` there, because a delete on the box would sync back to a laptop that may still have the worktree.

After a devbox reboot, `scripts/restore-vps-tmux.sh` recreates sessions from `~/.claude/vps-sessions.yml` (one `cwd:` entry per session, optional `label:`), or DM `start` for each one you want back.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Copy in the box's tmux never reaches the Mac clipboard | The laptop's tmux runs `set-clipboard off` with `allow-passthrough on`, so it drops a bare OSC 52 from the nested tmux. The box's `~/.tmux.conf` needs the `terminal-overrides[90]` line from `setup-vps.sh`, which sends the copy both wrapped for passthrough and bare. Setup leaves an existing `~/.tmux.conf` alone, so add the line by hand on an older box. A client reads its terminal capabilities when it attaches: detach (`C-b d`) and reattach after the change. |
| `Discord start failed: DiscordjsError [TokenInvalid]` | Discord revoked the token; regenerate and set it in `.env` on both machines |
| a slot's `auth status` shows the wrong `subscriptionType` | the authorize page used the browser's active organization; switch it on claude.ai or sign in from a private window, then log in again |
| transcripts land under a `-home-...` slug | the session started from the physical home path, or the bridge is a symlink or missing; `mount \| grep <bridge path>` on the box, start from `$BRIDGE/...`, rerun setup if the mount is gone |
| the session answers in its terminal but nothing reaches the thread | it was started with plain `claude`, not `dclaude`; the reply rule lives in `dclaude` |
| DM `start` says the tmux session already exists | a session for that directory is running; `cvps` from the directory attaches to it, or `tmux kill-session -t <label>` on the box first, and the next `start` takes over its thread |
| a session runs at the wrong effort | the launch passed `--effort`; `/effort xhigh` inside it, or restart without the flag |
| `git pull` over ssh fails with `HTTP Basic: Access denied` | the helper found no token: nothing exports `GITLAB_TOKEN` and the box has no `glab` login. `glab auth status` on the box, then `glab auth login --hostname <gitlab host>`; a helper written by an older setup has no `glab` fallback, so rerun setup |
| stow refuses every link | `install.sh` ran from the bridged path; setup runs it from the physical home path |
| `git pull --ff-only` on the box refuses | the clone has untracked or edited files, usually from an old rsync; `git status`, clean, pull |
| mutagen session `[Paused]` | Twingate is down on the laptop; it resumes by itself. A session for a host that no longer exists: `mutagen sync terminate <name>` |
| a session started from a DM never answers | the tmux pane sits on a dialog the watcher does not know; `tmux attach -t <label>` on the box and read it |
| the sessions channel holds threads no session uses, or "started a thread" lines | threads whose registry entry is gone without its thread (a delete Discord refused, an entry removed from `sessions.json` by hand), and notices posted while the daemon was disconnected; DM `tidy` to see them and `tidy --yes` to delete them |
| `giantmem find` on the box misses a laptop doc | `.giantmem` files arrive without hooks; the ingest timer backfills live.db every ten minutes, or run `giantmem db index backfill` |
| `cvps` drops you in the box home instead of the repo | the directory does not exist on the box, and tmux falls back to the home directory; clone the repo (`scripts/devbox-clone-repos.sh devbox --only <alias>`) or add the worktree, then `cvps` again. A session started from the fallback files its transcript under a different slug |
| a box session warns `this sign-in ends between ...` | the slot's login has a fixed end date; run `claude-team auth login` or `claude-ent auth login` on the box before it |
| `Failed to authenticate: this login reached its time limit and cannot be renewed` | the slot's login passed its end date. `auth status` still prints `"loggedIn": true`, so read `loginExpiresAt` instead. Run `claude-team auth login` or `claude-ent auth login` on the box, as in Bootstrap step 4 |
| `dclaude --continue` resumes the wrong session | sync does not carry file times, so the box counts the transcript that arrived last as the newest; pass `--resume <id>` |
| the box runs an older Claude CLI than the laptop | setup installs the CLI once; `claude update` on the box |
| ssh to the box times out right after Twingate connects | the bypass rules are missing. From the serial console or `gcloud compute ssh --tunnel-through-iap`: `sudo twingate stop` brings ssh back, then `systemctl status twingate-bypass` and `ip rule` (look for `lookup 101`), and rerun `sudo bash scripts/twingate-bypass.sh --install` |
| `recharge-auth` or another prod host times out from the box | the `prod` resource is locked again (expired, or the client restarted): `scripts/devbox-auth.sh twingate` on the laptop, or DM `twingate` |
| git against GitLab hangs on the box while Twingate runs | the resolver drop-in or the GitLab rule is missing: `resolvectl query gitlab.rechargeapps.net` should answer the public address, not a `100.x` one. Rerun `sudo bash scripts/twingate-bypass.sh --install` |
| `lift` or `land` says the other side refused the code state | that checkout has uncommitted work that was never carried, or commits the sender lacks; commit or stash it there, or carry it the other way first. Nothing was changed |
