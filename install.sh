#!/bin/bash
# install.sh -- set up claude-code-config and its dependencies
# run from wherever you cloned claude-code-config:
#   git clone <repo> ~/wherever/claude-code-config
#   cd ~/wherever/claude-code-config && ./install.sh
#
# giant-tooling clones as a sibling by default. override with:
#   ./install.sh --tooling-dir ~/other/path/giant-tooling
set -euo pipefail

CONFIG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_PARENT="$(dirname "$CONFIG_DIR")"

# parse args
TOOLING_DIR=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tooling-dir) TOOLING_DIR="$2"; shift 2 ;;
        *) echo "unknown arg: $1"; exit 1 ;;
    esac
done
TOOLING_DIR="${TOOLING_DIR:-$CONFIG_PARENT/giant-tooling}"

TOOLING_REPO="https://github.com/bearded-giant/giant-tooling.git"

red()   { printf '\033[0;31m%s\033[0m\n' "$*"; }
green() { printf '\033[0;32m%s\033[0m\n' "$*"; }
dim()   { printf '\033[0;90m%s\033[0m\n' "$*"; }

# -- prereqs ------------------------------------------------------------------

check_prereq() {
    if ! command -v "$1" &>/dev/null; then
        red "missing: $1 -- $2"
        return 1
    fi
    dim "  ok: $1"
}

echo "checking prerequisites..."
fail=0
check_prereq git       "install git"                           || fail=1
check_prereq stow      "brew install stow / apt install stow"  || fail=1
check_prereq python3   "install python 3.10+"                  || fail=1
check_prereq fzf       "brew install fzf (optional, for interactive search)" || true
check_prereq bat       "brew install bat (optional, for search previews)"    || true

if [ "$fail" -eq 1 ]; then
    red "\nfix the missing prerequisites above, then re-run."
    exit 1
fi
echo ""

# -- clone repos ---------------------------------------------------------------

clone_if_missing() {
    local url="$1" dir="$2" name="$3"
    if [ -d "$dir" ]; then
        dim "  exists: $dir"
    else
        echo "  cloning $name..."
        git clone "$url" "$dir"
        green "  cloned: $dir"
    fi
}

echo "setting up giant-tooling..."
clone_if_missing "$TOOLING_REPO" "$TOOLING_DIR" "giant-tooling"
echo ""

# -- symlink giant-tooling into config -----------------------------------------

echo "wiring dependencies..."
mkdir -p "$CONFIG_DIR/lib"

if [ -L "$CONFIG_DIR/lib/workspace" ]; then
    dim "  symlink exists: lib/workspace -> giant-tooling/workspace"
elif [ -d "$CONFIG_DIR/lib/workspace" ]; then
    echo "  replacing copied lib/workspace with symlink..."
    rm -rf "$CONFIG_DIR/lib/workspace"
    ln -s "$TOOLING_DIR/workspace" "$CONFIG_DIR/lib/workspace"
    green "  linked: lib/workspace -> $TOOLING_DIR/workspace"
else
    ln -s "$TOOLING_DIR/workspace" "$CONFIG_DIR/lib/workspace"
    green "  linked: lib/workspace -> $TOOLING_DIR/workspace"
fi
echo ""

# -- stow into ~/.claude -------------------------------------------------------

echo "running stow..."
if [ -L "$HOME/.claude" ]; then
    red "  ~/.claude is a symlink; stow needs a real directory to link into."
    red "  remove the symlink, then re-run:"
    red "    rm ~/.claude"
    exit 1
fi
mkdir -p "$HOME/.claude"

# stow from the parent of the config dir, targeting home
stow_parent="$(dirname "$CONFIG_DIR")"
stow_pkg="$(basename "$CONFIG_DIR")"

cd "$stow_parent"
if ! stow_out="$(stow --restow -t "$HOME/.claude" "$stow_pkg" 2>&1)"; then
    red "  stow failed; move the conflicting files out of ~/.claude and re-run:"
    printf '%s\n' "$stow_out"
    exit 1
fi
[ -z "$stow_out" ] || printf '%s\n' "$stow_out"
green "  stowed: $CONFIG_DIR -> ~/.claude"

# settings.json is ignored by stow; seed or merge the live copy now so verify passes
python3 "$CONFIG_DIR/hooks/sync_settings.py"

if command -v agy &>/dev/null || [ -d "$HOME/.gemini" ]; then
    echo "projecting config for antigravity..."
    python3 "$CONFIG_DIR/scripts/sync-antigravity.py" --include-plugins
    green "  projected: $CONFIG_DIR -> ~/.gemini/config"
fi
if command -v codex &>/dev/null || [ -d "${CODEX_HOME:-$HOME/.codex}" ]; then
    echo "projecting config for codex..."
    python3 "$CONFIG_DIR/scripts/sync-codex.py"
    green "  projected: restart Codex and review the new hooks with /hooks"
fi
if command -v opencode &>/dev/null || [ -d "${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}" ]; then
    echo "projecting config for opencode..."
    python3 "$CONFIG_DIR/scripts/sync-opencode.py"
    green "  projected: $CONFIG_DIR -> ${OPENCODE_CONFIG_DIR:-~/.config/opencode}"
fi
echo ""

# -- symlink scripts/ccmd into ~/.local/bin -----------------------------------

echo "wiring scripts/ccmd into ~/.local/bin..."
mkdir -p "$HOME/.local/bin"
ccmd_src="$CONFIG_DIR/scripts/ccmd"
ccmd_dst="$HOME/.local/bin/ccmd"

if [ ! -f "$ccmd_src" ]; then
    red "  missing: $ccmd_src"
elif [ -L "$ccmd_dst" ] && [ "$(readlink "$ccmd_dst")" = "$ccmd_src" ]; then
    dim "  symlink exists: ~/.local/bin/ccmd -> $ccmd_src"
elif [ -e "$ccmd_dst" ]; then
    red "  ~/.local/bin/ccmd exists and points elsewhere (or is a real file)."
    red "  remove it and re-run, or symlink manually:"
    red "    ln -sf $ccmd_src $ccmd_dst"
else
    ln -s "$ccmd_src" "$ccmd_dst"
    green "  linked: ~/.local/bin/ccmd -> $ccmd_src"
fi

case ":$PATH:" in
    *":$HOME/.local/bin:"*) dim "  ~/.local/bin already on PATH" ;;
    *) red "  ~/.local/bin not on PATH -- add it to your shell rc" ;;
esac
echo ""

# -- shell env -----------------------------------------------------------------

echo "checking shell environment..."
shell_rc="$HOME/.bashrc"
[ -f "$HOME/.zshrc" ] && shell_rc="$HOME/.zshrc"

needs_env=0
if ! grep -q "GIANT_TOOLING_DIR" "$shell_rc" 2>/dev/null; then
    needs_env=1
fi

if [ "$needs_env" -eq 1 ]; then
    echo ""
    echo "add these to your $shell_rc:"
    echo ""
    echo "  export GIANT_TOOLING_DIR=\"$TOOLING_DIR\""
    echo "  source \"\$GIANT_TOOLING_DIR/workspace/workspace-lib.sh\""
    echo ""
else
    dim "  GIANT_TOOLING_DIR already in $shell_rc"
fi

# -- verify --------------------------------------------------------------------

echo ""
echo "verifying..."
ok=0
[ -f "$HOME/.claude/CLAUDE.md" ]                     && dim "  ok: ~/.claude/CLAUDE.md" || { red "  missing: ~/.claude/CLAUDE.md"; ok=1; }
[ -f "$HOME/.claude/settings.json" ]                  && dim "  ok: ~/.claude/settings.json" || { red "  missing: ~/.claude/settings.json"; ok=1; }
[ -f "$HOME/.claude/lib/workspace/workspace-lib.sh" ] && dim "  ok: ~/.claude/lib/workspace/workspace-lib.sh" || { red "  missing: workspace-lib.sh"; ok=1; }
[ -x "$HOME/.local/bin/giantmem" ]                    && dim "  ok: ~/.local/bin/giantmem" || { red "  missing: ~/.local/bin/giantmem -- build it with: make -C $TOOLING_DIR bootstrap"; ok=1; }
if command -v agy &>/dev/null || [ -d "$HOME/.gemini" ]; then
    [ -L "$HOME/.gemini/config/hooks.json" ]                && dim "  ok: ~/.gemini/config/hooks.json (stowed)" || { red "  missing or not stowed: ~/.gemini/config/hooks.json"; ok=1; }
    [ -L "$HOME/.gemini/config/skills.json" ]               && dim "  ok: ~/.gemini/config/skills.json (stowed)" || { red "  missing or not stowed: ~/.gemini/config/skills.json"; ok=1; }
    [ -f "$HOME/.gemini/config/mcp_config.json" ]           && dim "  ok: ~/.gemini/config/mcp_config.json" || { red "  missing: ~/.gemini/config/mcp_config.json"; ok=1; }
    [ -f "$HOME/.gemini/config/rules/10-core-guidelines.md" ] && dim "  ok: ~/.gemini/config/rules/10-core-guidelines.md" || { red "  missing: ~/.gemini/config/rules/10-core-guidelines.md"; ok=1; }
fi
if command -v opencode &>/dev/null || [ -d "${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}" ]; then
    oc_dir="${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}"
    [ -L "$oc_dir/AGENTS.md" ]               && dim "  ok: $oc_dir/AGENTS.md (stowed)" || { red "  missing or not stowed: $oc_dir/AGENTS.md"; ok=1; }
    [ -L "$oc_dir/opencode.jsonc" ]          && dim "  ok: $oc_dir/opencode.jsonc (stowed)" || { red "  missing or not stowed: $oc_dir/opencode.jsonc"; ok=1; }
    [ -L "$oc_dir/plugins/claude-hooks.js" ] && dim "  ok: $oc_dir/plugins/claude-hooks.js (stowed)" || { red "  missing or not stowed: $oc_dir/plugins/claude-hooks.js"; ok=1; }
fi

echo ""
if [ "$ok" -eq 0 ]; then
    green "done. restart claude code to pick up the new config."
else
    red "some files are missing -- check the errors above."
    exit 1
fi
