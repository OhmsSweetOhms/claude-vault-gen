# Claude Code → Obsidian Vault

Track every Claude Code session, skill, hook, rule, and MCP server in an
Obsidian vault with a connected graph view. Click any session node to resume
it in a terminal.

```
┌─────────────────┐    SessionEnd hook    ┌──────────────────────┐
│  Claude Code     │ ──────────────────►  │  Obsidian Vault      │
│  (any session)   │   writes session note│                      │
└─────────────────┘                       │  Sessions/           │
                                          │  Skills/             │
┌─────────────────┐    every 5 min        │  Rules/  Hooks/      │
│  Shell Commands  │ ◄─────────────────── │  Projects/           │
│  plugin rebuild  │   full vault rescan  │  MCPServers/         │
└─────────────────┘                       │                      │
                                          │  ┌────────────────┐  │
        click "▶ Resume"                  │  │  Graph View     │  │
┌─────────────────┐    URI trigger        │  │  ● sessions     │  │
│  Terminal opens  │ ◄─────────────────── │  │  ● skills       │  │
│  claude --resume │                      │  │  ● rules        │  │
└─────────────────┘                       │  └────────────────┘  │
                                          └──────────────────────┘
```

---

## What's in the box

| File | Purpose |
|------|---------|
| `claude_vault.py` | Full vault scanner/generator — sessions, skills, rules, hooks, MCP servers |
| `hooks/session_end_vault_hook.py` | Claude Code `SessionEnd` hook — incremental vault updates on every session close |
| `hooks/claude_resume.sh` | Terminal launcher — opens `claude --resume` in your preferred terminal |
| `setup_obsidian.py` | Configures Obsidian plugins — Shell Commands auto-rebuild, CSS, Dataview queries |
| `install.sh` | One-shot installer — hooks everything together |

---

## Requirements

- **Python 3.10+** (no pip dependencies — stdlib only)
- **Claude Code** (with hooks support, v1.0.85+)
- **Obsidian** (desktop, any OS)
- **jq** (recommended for `install.sh`, falls back to manual instructions)
- A terminal emulator (kitty, alacritty, wezterm, gnome-terminal, xterm, or macOS Terminal)

---

## Quick Start

### 1. Clone and install

```bash
git clone <repo-url> ~/claude-vault-gen
cd ~/claude-vault-gen
bash install.sh
```

The installer will:
- Make all scripts executable
- Create `~/ObsidianVaults/ClaudeCode/`
- Merge the `SessionEnd` hook into `~/.claude/settings.json`
- Run an initial full scan of all existing sessions, skills, and configs

### 2. Set up Obsidian

```bash
python3 setup_obsidian.py
```

This creates:
- Shell Commands plugin config (auto-rebuild every 5 min + resume command)
- CSS snippet for styled resume buttons
- Dataview query templates

Then open Obsidian:

1. **Open vault:** File → Open Vault → select `~/ObsidianVaults/ClaudeCode`
2. **Install plugins** from Settings → Community Plugins → Browse:
   - **Shell commands** (by Jarkko Linnanvirta) — required
   - **Dataview** (by Michael Brenan) — recommended
3. **Enable CSS snippet:** Settings → Appearance → CSS Snippets → toggle on `claude-vault-resume`
4. **Open Graph View:** press `Ctrl+G` (or `Cmd+G` on Mac)

### 3. Color the graph

In Graph View, click the gear icon → Groups and add:

| Query | Color | What it highlights |
|-------|-------|--------------------|
| `tag:#session` | Blue | Session notes |
| `tag:#project` | Green | Project hubs |
| `tag:#skill` | Purple | Skills |
| `tag:#rule` | Orange | CLAUDE.md and settings |
| `tag:#hook` | Red | Lifecycle hooks |
| `tag:#mcp-server` | Cyan | MCP server configs |

---

## How It Works

### Session tracking (automatic)

Every time you close a Claude Code session (exit, Ctrl+D, sigint):

1. Claude Code fires the `SessionEnd` hook
2. `session_end_vault_hook.py` reads stdin JSON:
   ```json
   {
     "session_id": "abc123",
     "cwd": "/home/you/projects/socks",
     "transcript_path": "/home/you/.claude/projects/.../abc123.jsonl",
     "reason": "exit"
   }
   ```
3. Parses the transcript JSONL — extracts first/last user messages, files referenced, tools used, message counts
4. Writes `Sessions/session-YYYYMMDD-HHMM-<hash>.md` with frontmatter, metadata table, and `[[wikilinks]]` to the project
5. Updates `Projects/<name>.md` with a linked session list
6. Regenerates `Index.md`

The hook always exits 0 — it never blocks session termination. Skips empty sessions and `clear` exits.

### Full vault rebuild (periodic)

The Shell Commands plugin runs `claude_vault.py` every 5 minutes (configurable). This scans:

| Source | What | Vault Folder |
|--------|------|-------------|
| `~/.claude/projects/` | Conversation history (JSON/JSONL) | `Sessions/` |
| `CLAUDE.md` files | Rules at global and project scope | `Rules/` |
| `settings.json` | Hooks, permissions, configs | `Rules/` + `Hooks/` |
| `SKILL.md` files | Skill definitions and cross-references | `Skills/` |
| `mcp_servers.json` | MCP server configurations | `MCPServers/` |
| Derived from sessions | Project groupings | `Projects/` |

You can also trigger a rebuild manually from Obsidian's command palette: `Ctrl+P` → "Claude Vault: Rebuild"

### Click to resume (interactive)

Every session note includes a styled button:

> **▶ Resume This Session**

Clicking it fires an `obsidian://shell-commands` URI that:
1. Passes the session's working directory to `claude_resume.sh`
2. The script detects your terminal emulator (tmux → kitty → alacritty → wezterm → gnome-terminal → xterm → Terminal.app)
3. Opens a new terminal window/tab with `cd <project> && claude --resume`

---

## Configuration

### Environment variables

Set these in your shell profile (`~/.bashrc`, `~/.zshrc`) to override defaults:

| Variable | Default | Purpose |
|----------|---------|---------|
| `CLAUDE_VAULT_DIR` | `~/ObsidianVaults/ClaudeCode` | Vault location |
| `CLAUDE_VAULT_NAME` | `ClaudeCode` | Obsidian vault name (used in resume URIs) |
| `CLAUDE_VAULT_LOG` | `~/.claude/vault-hook.log` | Hook debug log |

### Scanning additional projects

If you have project directories outside `~/.claude/` with their own `CLAUDE.md`, `.claude/`, or MCP configs:

```bash
python3 claude_vault.py \
  --scan-projects ~/projects/socks ~/projects/drone-aio ~/projects/motor-driver \
  --scan-skills ~/my-custom-skills
```

### Changing the rebuild interval

Edit the Shell Commands plugin settings in Obsidian, or modify the config directly:

```
<vault>/.obsidian/plugins/obsidian-shellcommands/data.json
```

Find `"seconds": 300` and change to your preferred interval.

### Manual hook installation

If `install.sh` couldn't auto-merge (no `jq`), add this to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionEnd": [
      {
        "hooks": [{
          "type": "command",
          "command": "python3 ~/claude-vault-gen/hooks/session_end_vault_hook.py",
          "timeout": 30
        }]
      }
    ]
  }
}
```

After editing, start a **new** Claude Code session — hooks are snapshotted at session start.

---

## Vault Structure

```
ClaudeCode/
├── .obsidian/
│   ├── plugins/obsidian-shellcommands/data.json
│   └── snippets/claude-vault-resume.css
├── Index.md                  ← Map of Content (MOC)
├── Dashboard.md              ← Stats, timeline, quick links
├── Queries.md                ← Dataview query templates
├── Sessions/
│   └── session-20250318-1430-a1b2c3.md
├── Projects/
│   ├── socks.md              ← links to all SOCKS sessions
│   └── drone-aio.md
├── Skills/
│   ├── docx.md
│   ├── frontend-design.md
│   └── ...
├── Rules/
│   ├── claude-md--global.md
│   └── settings--socks.md
├── Hooks/
│   └── precompact.md
├── MCPServers/
│   └── ieee-xplore.md
└── Commands/                 ← reserved for future use
```

Every note has YAML frontmatter with `type`, `tags`, and entity-specific fields. Dataview queries work on all of them.

---

## Dataview Queries

Open `Queries.md` in the vault for ready-to-use templates. Examples:

**Recent sessions:**
````
```dataview
TABLE project, messages, reason, created
FROM "Sessions"
WHERE date(created) >= date(today) - dur(7 days)
SORT created DESC
```
````

**Sessions by project:**
````
```dataview
TABLE length(rows) AS "Sessions", max(rows.created) AS "Last Active"
FROM "Sessions"
GROUP BY project
SORT length(rows) DESC
```
````

---

## Troubleshooting

**Hook not firing:**
- Start a new Claude Code session after install (hooks are snapshotted at start)
- Verify with `/hooks` inside Claude Code — look for `SessionEnd`
- Check `~/.claude/vault-hook.log` for errors

**Resume button not working:**
- Ensure Shell Commands plugin is installed **and enabled**
- Check that the command ID matches: `claude_resume_002`
- Verify `claude_resume.sh` is executable: `chmod +x ~/claude-vault-gen/hooks/claude_resume.sh`
- Make sure a supported terminal emulator is installed

**Empty vault after install:**
- Run manually: `python3 ~/claude-vault-gen/claude_vault.py`
- Check if `~/.claude/projects/` has session files
- Try with `--scan-projects` pointing to your working directories

**Graph view is empty:**
- Ensure notes are in the vault directory (not symlinked incorrectly)
- Click "Filters" in Graph View → make sure no folders are excluded

**Shell Commands rebuild not running:**
- Open Obsidian Settings → Shell Commands → check the "Claude Vault: Rebuild" command
- Verify the "every 5 minutes" event is enabled
- Test manually: `Ctrl+P` → "Claude Vault: Rebuild"

---

## Pairing with your existing setup

**tmux multi-pane sessions:** Your tmux layout script can log which pane launched which session purpose. The vault will pick up the transcripts automatically.

**PreCompact ADR hook:** Runs alongside this — ADR extraction and vault updates are independent hooks on different events.

**IEEE Xplore MCP server:** Will appear in `MCPServers/` after a full rebuild if configured in your `mcp_servers.json`.

**SOCKS skill:** Will appear in `Skills/` with cross-references to any other skills it mentions.

---

## License

MIT. Do whatever you want with it.
