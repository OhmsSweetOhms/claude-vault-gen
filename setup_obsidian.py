#!/usr/bin/env python3
"""
setup_obsidian.py — Generate Obsidian plugin configs for the Claude Code vault.

Creates:
  1. Shell Commands plugin config with:
     - Auto-rebuild trigger (file created event in Sessions/)
     - Click-to-resume command (via URI with custom variables)
  2. CSS snippet for resume button styling
  3. Dataview query templates

Usage:
    python setup_obsidian.py [--vault-dir ~/ObsidianVaults/ClaudeCode]
"""

import argparse
import json
import os
import uuid
from pathlib import Path

# ---------------------------------------------------------------------------
# Config templates
# ---------------------------------------------------------------------------

def generate_shell_commands_config(vault_dir: str, vault_gen_dir: str) -> dict:
    """
    Generate the Shell Commands plugin data.json config.

    This creates three commands:
      1. vault-rebuild: Full vault rebuild, triggered by file events
      2. claude-resume: Resume a session, triggered by URI click
      3. sublime-open: Open project folder in Sublime Text

    Shell Commands plugin stores its config in:
      <vault>/.obsidian/plugins/obsidian-shellcommands/data.json
    """

    rebuild_id = "vault_rebuild_001"
    resume_id = "claude_resume_002"
    sublime_id = "sublime_open_003"

    def _shell_cmd(cmd: str, alias: str, events: dict = None) -> dict:
        """Build a shell command config matching the plugin's native schema."""
        output_handler = {"handler": "notification", "convert_ansi_code": True}
        return {
            "id": None,  # filled below
            "platform_specific_commands": {"default": cmd},
            "shells": {},
            "alias": alias,
            "icon": None,
            "confirm_execution": False,
            "ignore_error_codes": [],
            "input_contents": {"stdin": None},
            "output_handlers": {
                "stdout": output_handler.copy(),
                "stderr": output_handler.copy(),
            },
            "output_wrappers": {"stdout": None, "stderr": None},
            "output_channel_order": "stdout-first",
            "output_handling_mode": "buffered",
            "execution_notification_mode": None,
            "events": events or {},
            "debounce": None,
            "command_palette_availability": "enabled",
            "preactions": [],
            "variable_default_values": {},
        }

    rebuild = _shell_cmd(
        f"python3 {vault_gen_dir}/claude_vault.py --vault-dir {vault_dir} 2>&1 | tail -3 && python3 {vault_gen_dir}/research_vault.py 2>&1 | tail -3",
        "Claude Vault: Rebuild",
        events={"every-n-seconds": {"enabled": True, "seconds": 300}},
    )
    rebuild["id"] = rebuild_id

    resume = _shell_cmd(
        f"bash {vault_gen_dir}/hooks/claude_resume.sh \"$(echo '{{{{_cwd}}}}' | tr -d '\\\\')\"",
        "Claude Vault: Resume Session",
    )
    resume["id"] = resume_id

    sublime = _shell_cmd(
        "DIR=$(echo '{{_cwd}}' | tr -d '\\\\') && cd \"$DIR\" && subl -n .",
        "Claude Vault: Open in Sublime",
    )
    sublime["id"] = sublime_id

    config = {
        "settings": {
            "working_directory": vault_dir,
            "default_shell": "bash",
            "error_message_duration": 5,
            "notification_message_duration": 3,
            "max_visible_lines_in_shell_command_fields": False,
            "preview_variables_in_command_palette": True,
        },
        "shell_commands": [rebuild, resume, sublime],
        "custom_variables": [
            {
                "id": "cv_cwd_001",
                "name": "cwd",
                "description": "Working directory passed via URI from vault notes",
                "default_value": None,
            }
        ],
        "custom_variables_notify_changes_via": {
            "obsidian_uri": True,
            "output_assignment": True,
        },
        "prompts": [],
        "builtin_variables": {},
        "custom_shells": [],
        "output_wrappers": [],
    }
    return config


def generate_sublime_uri(vault_name: str, cwd: str, sublime_id: str = "sublime_open_003") -> str:
    """Generate an obsidian:// URI that opens the folder in Sublime Text."""
    from urllib.parse import quote
    return f"obsidian://shell-commands?vault={quote(vault_name)}&execute={sublime_id}&_cwd={quote(cwd, safe='')}"


def generate_resume_uri(vault_name: str, cwd: str, resume_id: str = "claude_resume_002") -> str:
    """Generate an obsidian:// URI that triggers the resume shell command."""
    # Shell Commands URI format:
    # obsidian://shell-commands?vault=NAME&execute=ID&_cwd=VALUE
    from urllib.parse import quote
    return f"obsidian://shell-commands?vault={quote(vault_name)}&execute={resume_id}&_cwd={quote(cwd, safe='')}"


def generate_css_snippet() -> str:
    """CSS snippet for styling resume buttons in notes."""
    return """\
/* claude-vault-resume.css — Style resume links as buttons */

/* Target links with the shell-commands URI */
a[href^="obsidian://shell-commands"] {
    display: inline-block;
    padding: 6px 16px;
    margin: 4px 0;
    background-color: var(--interactive-accent);
    color: var(--text-on-accent) !important;
    border-radius: 6px;
    text-decoration: none !important;
    font-weight: 600;
    font-size: 0.9em;
    transition: background-color 0.2s ease, transform 0.1s ease;
    cursor: pointer;
}

a[href^="obsidian://shell-commands"]:hover {
    background-color: var(--interactive-accent-hover);
    transform: translateY(-1px);
}

/* No ::before — the note text already includes ▶ */

/* Style for the resume section */
.resume-section {
    background: var(--background-secondary);
    border-left: 3px solid var(--interactive-accent);
    padding: 12px 16px;
    border-radius: 4px;
    margin: 8px 0;
}
"""


def generate_dataview_templates() -> str:
    """Dataview query templates for the vault."""
    return """\
---
type: queries
tags:
  - template
  - dataview
---

# Dataview Query Templates

Use these with the Dataview plugin (install from Community Plugins).

## Recent Sessions (last 7 days)

```dataview
TABLE project, messages, reason, created
FROM "Sessions"
WHERE date(created) >= date(today) - dur(7 days)
SORT created DESC
LIMIT 20
```

## Sessions by Project

```dataview
TABLE length(rows) AS "Sessions", max(rows.created) AS "Last Active"
FROM "Sessions"
GROUP BY project
SORT length(rows) DESC
```

## All Skills

```dataview
TABLE category, description
FROM "Skills"
SORT category, file.name
```

## Rules & Hooks

```dataview
TABLE scope, rule_type, file.folder AS "Location"
FROM "Rules" OR "Hooks"
SORT scope, type
```

## MCP Servers

```dataview
TABLE command, scope
FROM "MCPServers"
SORT file.name
```

## Sessions with Most Messages

```dataview
TABLE project, messages, reason
FROM "Sessions"
SORT number(messages) DESC
LIMIT 15
```

## Recently Modified Notes (any type)

```dataview
TABLE type, tags
FROM ""
SORT file.mtime DESC
LIMIT 20
```
"""


# ---------------------------------------------------------------------------
# Update vault generator to include resume URIs
# ---------------------------------------------------------------------------

def patch_session_notes_with_uri(vault_dir: Path, vault_name: str):
    """
    Post-process existing session notes to add clickable resume URIs.
    Reads cwd from frontmatter, generates URI, appends resume button.
    """
    import re

    sessions_dir = vault_dir / "Sessions"
    if not sessions_dir.exists():
        return 0

    patched = 0
    for note_path in sessions_dir.glob("session-*.md"):
        content = note_path.read_text(encoding='utf-8', errors='replace')

        # Skip if already has a resume URI
        if "obsidian://shell-commands" in content:
            continue

        # Extract cwd from frontmatter
        cwd_match = re.search(r'^cwd:\s*"(.+)"', content, re.MULTILINE)
        if not cwd_match:
            continue

        cwd = cwd_match.group(1)
        uri = generate_resume_uri(vault_name, cwd)

        # Replace the Resume section with a clickable version
        old_resume = re.search(
            r'## Resume\n```bash\n.+?\n```',
            content,
            re.DOTALL
        )
        if old_resume:
            new_resume = f"""## Resume

[Resume This Session]({uri})

```bash
cd {cwd}
claude --resume
```"""
            content = content[:old_resume.start()] + new_resume + content[old_resume.end():]
            note_path.write_text(content, encoding='utf-8')
            patched += 1

    return patched


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Set up Obsidian plugins for the Claude Code vault"
    )
    parser.add_argument(
        "--vault-dir", type=str,
        default=os.path.expanduser("~/ObsidianVaults/ClaudeCode"),
        help="Path to the Obsidian vault"
    )
    parser.add_argument(
        "--vault-name", type=str, default="ClaudeCode",
        help="Obsidian vault name (used in URIs)"
    )
    parser.add_argument(
        "--vault-gen-dir", type=str, default=None,
        help="Path to claude-vault-gen directory (auto-detected)"
    )
    args = parser.parse_args()

    vault_dir = Path(args.vault_dir)
    vault_name = args.vault_name

    # Auto-detect vault-gen directory
    vault_gen_dir = args.vault_gen_dir or str(Path(__file__).parent.resolve())

    print(f"=== Obsidian Setup for Claude Code Vault ===")
    print(f"  Vault:     {vault_dir}")
    print(f"  Vault Gen: {vault_gen_dir}")
    print()

    # Ensure vault and plugin dirs exist
    obsidian_dir = vault_dir / ".obsidian"
    obsidian_dir.mkdir(parents=True, exist_ok=True)

    # --- 1. Shell Commands plugin config ---
    sc_dir = obsidian_dir / "plugins" / "obsidian-shellcommands"
    sc_dir.mkdir(parents=True, exist_ok=True)

    sc_config = generate_shell_commands_config(str(vault_dir), vault_gen_dir)
    sc_config_path = sc_dir / "data.json"

    if sc_config_path.exists():
        print("[~] Shell Commands config already exists")
        print(f"    Review and merge manually: {sc_config_path}")
        # Write a reference copy instead
        ref_path = vault_dir / "_setup" / "shell-commands-config-reference.json"
        ref_path.parent.mkdir(parents=True, exist_ok=True)
        with open(ref_path, 'w') as f:
            json.dump(sc_config, f, indent=2)
        print(f"    Reference config written to: {ref_path}")
    else:
        with open(sc_config_path, 'w') as f:
            json.dump(sc_config, f, indent=2)
        # Also need manifest.json for Obsidian to recognize the plugin
        print(f"[✓] Shell Commands config: {sc_config_path}")
        print("    NOTE: You still need to install the Shell Commands plugin from")
        print("    Obsidian Community Plugins. This config will be loaded automatically.")

    # --- 2. CSS snippet for resume buttons ---
    snippets_dir = obsidian_dir / "snippets"
    snippets_dir.mkdir(parents=True, exist_ok=True)

    css_path = snippets_dir / "claude-vault-resume.css"
    with open(css_path, 'w') as f:
        f.write(generate_css_snippet())
    print(f"[✓] CSS snippet: {css_path}")
    print("    Enable in Obsidian → Settings → Appearance → CSS Snippets")

    # --- 3. Dataview query templates ---
    templates_path = vault_dir / "Queries.md"
    with open(templates_path, 'w') as f:
        f.write(generate_dataview_templates())
    print(f"[✓] Dataview queries: {templates_path}")

    # --- 4. Graph view color groups ---
    graph_config = {
        "collapse-filter": False,
        "search": "",
        "showTags": False,
        "showAttachments": False,
        "hideUnresolved": False,
        "showOrphans": True,
        "collapse-color-groups": False,
        "colorGroups": [
            {"query": "tag:#socks",          "color": {"a": 1,   "rgb": 26367}},
            {"query": "tag:#socks-session",   "color": {"a": 0.4, "rgb": 5592575}},
            {"query": "tag:#claude-config",   "color": {"a": 1,   "rgb": 65280}},
            {"query": "tag:#claude-session",  "color": {"a": 0.4, "rgb": 5635925}},
            {"query": "tag:#tools",           "color": {"a": 1,   "rgb": 16750848}},
            {"query": "tag:#tools-session",   "color": {"a": 0.4, "rgb": 16770509}},
            {"query": "tag:#skill",           "color": {"a": 1,   "rgb": 11141290}},
            {"query": "tag:#rule",            "color": {"a": 1,   "rgb": 16744448}},
            {"query": "tag:#hook",            "color": {"a": 1,   "rgb": 16711680}},
            {"query": "tag:#mcp-server",      "color": {"a": 1,   "rgb": 65535}},
        ],
        "collapse-display": True,
        "showArrow": False,
        "textFadeMultiplier": 0,
        "nodeSizeMultiplier": 1,
        "lineSizeMultiplier": 1,
        "collapse-forces": True,
        "centerStrength": 0.518713248970312,
        "repelStrength": 10,
        "linkStrength": 1,
        "linkDistance": 250,
        "scale": 1,
        "close": False,
    }
    graph_path = obsidian_dir / "graph.json"
    with open(graph_path, 'w') as f:
        json.dump(graph_config, f, indent=2)
    print(f"[✓] Graph view colors: {graph_path}")

    # --- 5. Patch existing session notes with resume URIs ---
    patched = patch_session_notes_with_uri(vault_dir, vault_name)
    print(f"[✓] Patched {patched} session notes with clickable resume links")

    # --- 5. Print setup instructions ---
    print()
    print("=== Required Obsidian Plugins ===")
    print()
    print("Install these from Settings → Community Plugins → Browse:")
    print()
    print("  1. Shell commands (by Jarkko Linnanvirta)")
    print("     - Enables auto-rebuild + click-to-resume")
    print("     - After install, check Settings → Shell Commands for the two commands")
    print()
    print("  2. Dataview (by Michael Brenan)")
    print("     - Powers the query templates in Queries.md")
    print()
    print("  3. (Optional) Graph Analysis")
    print("     - Enhanced graph metrics and clustering")
    print()
    print("=== How Click-to-Resume Works ===")
    print()
    print("  Each session note has a [Resume This Session] link.")
    print("  Clicking it triggers the Shell Commands plugin via URI:")
    print(f"    obsidian://shell-commands?vault={vault_name}&execute=claude_resume_002&_cwd=/path/to/project")
    print()
    print(f"  This runs: bash {vault_gen_dir}/hooks/claude_resume.sh '<cwd>'")
    print("  Which opens your preferred terminal with `claude --resume`")
    print()
    print("=== Graph View Tips ===")
    print()
    print("  1. Open Graph View (Ctrl/Cmd+G)")
    print("  2. Click the gear icon → Groups")
    print("  3. Add color groups:")
    print('     - tag:#session  → Blue')
    print('     - tag:#project  → Green')
    print('     - tag:#skill    → Purple')
    print('     - tag:#rule     → Orange')
    print('     - tag:#hook     → Red')
    print('     - tag:#mcp-server → Cyan')


if __name__ == "__main__":
    main()
