#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# claude_resume.sh — Launch Claude Code --resume in a new terminal
#
# Called by Obsidian Shell Commands plugin via URI or hotkey.
# Accepts the working directory as $1 or via the _cwd custom variable.
#
# Usage:
#   ./claude_resume.sh /path/to/project
#   ./claude_resume.sh /path/to/project SESSION_ID
# ---------------------------------------------------------------------------

set -euo pipefail

CWD="${1:-$(pwd)}"
SESSION_ID="${2:-}"

# Validate
if [ ! -d "$CWD" ]; then
    echo "ERROR: Directory does not exist: $CWD" >&2
    # Try to notify via Obsidian-friendly method
    notify-send "Claude Vault" "Directory not found: $CWD" 2>/dev/null || true
    exit 1
fi

# Build the claude command (use double quotes so paths with spaces/quotes work)
CLAUDE_CMD="cd \"$CWD\" && claude --resume"
if [ -n "$SESSION_ID" ]; then
    CLAUDE_CMD="cd \"$CWD\" && claude --resume \"$SESSION_ID\""
fi

# ---------------------------------------------------------------------------
# Terminal detection — try multiple launchers in priority order
# ---------------------------------------------------------------------------

launch_in_terminal() {
    local cmd="$1"

    # Helper: write a tiny launcher script so we never need to nest quotes.
    # The script is sourced by bash -c and then deleted.
    local launcher
    launcher=$(mktemp /tmp/claude-resume-XXXXXX.sh)
    printf '%s\nexec bash\n' "$cmd" > "$launcher"
    chmod +x "$launcher"
    trap "rm -f '$launcher'" RETURN

    # 1. tmux — preferred for your workflow
    if command -v tmux &>/dev/null && [ -n "${TMUX:-}" ]; then
        # Already in tmux — open a new window
        tmux new-window -n "claude-resume" "bash $launcher"
        return 0
    elif command -v tmux &>/dev/null; then
        # tmux exists but we're not in a session — create/attach
        tmux new-session -d -s "claude-resume-$$" "bash $launcher" 2>/dev/null && \
        tmux attach -t "claude-resume-$$" 2>/dev/null && return 0
        # If attach fails (no tty from Obsidian), try spawning in a terminal
    fi

    # 2. kitty
    if command -v kitty &>/dev/null; then
        kitty --title "Claude Code Resume" bash "$launcher" &
        return 0
    fi

    # 3. alacritty
    if command -v alacritty &>/dev/null; then
        alacritty --title "Claude Code Resume" -e bash "$launcher" &
        return 0
    fi

    # 4. wezterm
    if command -v wezterm &>/dev/null; then
        wezterm start --cwd "$CWD" -- bash "$launcher" &
        return 0
    fi

    # 5. gnome-terminal
    if command -v gnome-terminal &>/dev/null; then
        gnome-terminal --title="Claude Code Resume" -- bash "$launcher" &
        return 0
    fi

    # 6. xterm (fallback)
    if command -v xterm &>/dev/null; then
        xterm -title "Claude Code Resume" -e bash "$launcher" &
        return 0
    fi

    # 7. macOS Terminal.app
    if [ "$(uname)" = "Darwin" ]; then
        osascript -e "tell application \"Terminal\" to do script \"bash $launcher\"" &
        return 0
    fi

    # 8. Windows Terminal (WSL)
    if command -v wt.exe &>/dev/null; then
        wt.exe new-tab --title "Claude Code Resume" bash "$launcher" &
        return 0
    fi

    echo "ERROR: No supported terminal emulator found" >&2
    echo "Install one of: kitty, alacritty, wezterm, gnome-terminal, xterm" >&2
    notify-send "Claude Vault" "No terminal emulator found" 2>/dev/null || true
    return 1
}

# ---------------------------------------------------------------------------
# Launch
# ---------------------------------------------------------------------------

echo "Resuming Claude Code in: $CWD"
launch_in_terminal "$CLAUDE_CMD"

# Log for debugging
echo "[$(date -Is)] Launched: $CLAUDE_CMD" >> "${HOME}/.claude/vault-hook.log" 2>/dev/null || true
