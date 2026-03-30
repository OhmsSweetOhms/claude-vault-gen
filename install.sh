#!/usr/bin/env bash
set -euo pipefail

# ---------------------------------------------------------------------------
# install.sh — Install the Claude Code vault hook
# ---------------------------------------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOOK_SCRIPT="${SCRIPT_DIR}/hooks/session_end_vault_hook.py"
VAULT_SCRIPT="${SCRIPT_DIR}/claude_vault.py"
CLAUDE_SETTINGS="${HOME}/.claude/settings.json"
VAULT_DIR="${CLAUDE_VAULT_DIR:-${HOME}/ObsidianVaults/ClaudeCode}"

echo "=== Claude Code Vault Hook Installer ==="
echo ""
echo "  Hook script:  ${HOOK_SCRIPT}"
echo "  Vault dir:    ${VAULT_DIR}"
echo "  Settings:     ${CLAUDE_SETTINGS}"
echo ""

# ---------------------------------------------------------------------------
# 1. Make hook executable
# ---------------------------------------------------------------------------
chmod +x "${HOOK_SCRIPT}"
chmod +x "${VAULT_SCRIPT}"
echo "[✓] Made scripts executable"

# ---------------------------------------------------------------------------
# 2. Create vault directory
# ---------------------------------------------------------------------------
mkdir -p "${VAULT_DIR}"
echo "[✓] Vault directory: ${VAULT_DIR}"

# ---------------------------------------------------------------------------
# 3. Merge hook into settings.json
# ---------------------------------------------------------------------------

HOOK_COMMAND="python3 ${HOOK_SCRIPT}"

# The JSON block we want to inject
HOOK_JSON=$(cat <<EOF
{
  "hooks": [{
    "type": "command",
    "command": "${HOOK_COMMAND}",
    "timeout": 30
  }]
}
EOF
)

if [ ! -f "${CLAUDE_SETTINGS}" ]; then
    # No settings file yet — create one
    mkdir -p "$(dirname "${CLAUDE_SETTINGS}")"
    cat > "${CLAUDE_SETTINGS}" <<EOF
{
  "hooks": {
    "SessionEnd": [
      ${HOOK_JSON}
    ]
  }
}
EOF
    echo "[✓] Created ${CLAUDE_SETTINGS} with SessionEnd hook"
else
    # Settings file exists — check if we need to add the hook
    if command -v jq &>/dev/null; then
        # Use jq for precise merge
        if jq -e '.hooks.SessionEnd' "${CLAUDE_SETTINGS}" &>/dev/null; then
            # SessionEnd already exists — check if our hook is in there
            if grep -q "session_end_vault_hook" "${CLAUDE_SETTINGS}"; then
                echo "[~] SessionEnd vault hook already registered, skipping"
            else
                # Append our hook to existing SessionEnd array
                TEMP=$(mktemp)
                jq --argjson hook "${HOOK_JSON}" \
                    '.hooks.SessionEnd += [$hook]' \
                    "${CLAUDE_SETTINGS}" > "${TEMP}" && mv "${TEMP}" "${CLAUDE_SETTINGS}"
                echo "[✓] Appended vault hook to existing SessionEnd hooks"
            fi
        else
            # No SessionEnd yet — add it
            TEMP=$(mktemp)
            jq --argjson hook "${HOOK_JSON}" \
                '.hooks = (.hooks // {}) | .hooks.SessionEnd = [$hook]' \
                "${CLAUDE_SETTINGS}" > "${TEMP}" && mv "${TEMP}" "${CLAUDE_SETTINGS}"
            echo "[✓] Added SessionEnd hook to ${CLAUDE_SETTINGS}"
        fi
    else
        echo ""
        echo "[!] jq not found — cannot auto-merge into settings.json"
        echo "    Please manually add this to your ${CLAUDE_SETTINGS}:"
        echo ""
        echo '    "hooks": {'
        echo '      "SessionEnd": ['
        echo "        ${HOOK_JSON}"
        echo '      ]'
        echo '    }'
        echo ""
    fi
fi

# ---------------------------------------------------------------------------
# 4. Run initial full vault scan
# ---------------------------------------------------------------------------
echo ""
echo "Running initial vault scan..."
python3 "${VAULT_SCRIPT}" --vault-dir "${VAULT_DIR}" 2>&1 | sed 's/^/  /'

# ---------------------------------------------------------------------------
# 5. Done
# ---------------------------------------------------------------------------
echo ""
echo "=== Installation Complete ==="
echo ""
echo "What happens now:"
echo "  • Every time a Claude Code session ends, the hook will:"
echo "    1. Read the session transcript"
echo "    2. Create/update a note in ${VAULT_DIR}/Sessions/"
echo "    3. Update the project index and Map of Content"
echo ""
echo "  • Open ${VAULT_DIR} as an Obsidian vault"
echo "  • Enable Graph View → color by tag for the best visualization"
echo ""
echo "Optional env vars:"
echo "  CLAUDE_VAULT_DIR    Override vault location (default: ~/ObsidianVaults/ClaudeCode)"
echo "  CLAUDE_VAULT_LOG    Override log file (default: ~/.claude/vault-hook.log)"
echo ""
echo "To re-run a full scan anytime:"
echo "  python3 ${VAULT_SCRIPT} --vault-dir ${VAULT_DIR}"
echo ""
echo "To verify hook is registered:"
echo "  Open Claude Code → type /hooks → look for SessionEnd"
