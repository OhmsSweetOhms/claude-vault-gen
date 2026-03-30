#!/usr/bin/env python3
"""
session_end_vault_hook.py — Claude Code SessionEnd hook
Reads session metadata from stdin, extracts a summary from the transcript,
and incrementally updates the Obsidian vault.

Install: Add to ~/.claude/settings.json under hooks.SessionEnd
Receives via stdin:
{
    "session_id": "abc123",
    "cwd": "/path/to/project",
    "transcript_path": "/path/to/transcript.jsonl",
    "reason": "exit"  // exit | clear | sigint | error | logout | prompt_input_exit | other
}
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# Add parent's parent to path so we can import vault_utils
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vault_utils import (
    slugify, short_hash, yaml_frontmatter, wikilink,
    extract_file_mentions, resume_uri, sublime_uri,
)

# ---------------------------------------------------------------------------
# Config — override with env vars
# ---------------------------------------------------------------------------

VAULT_DIR = Path(os.environ.get(
    "CLAUDE_VAULT_DIR",
    os.path.expanduser("~/ObsidianVaults/ClaudeCode")
))

LOG_FILE = Path(os.environ.get(
    "CLAUDE_VAULT_LOG",
    os.path.expanduser("~/.claude/vault-hook.log")
))

# Max messages to scan for summary extraction
MAX_SCAN_MESSAGES = 200

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def log(msg: str):
    """Append to log file for debugging."""
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, 'a') as f:
            f.write(f"[{datetime.now().isoformat()}] {msg}\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Transcript Parser
# ---------------------------------------------------------------------------

def parse_transcript(transcript_path: str) -> dict:
    """Parse a Claude Code transcript JSONL file and extract session metadata."""
    path = Path(transcript_path)
    if not path.exists():
        return {}

    # Stream-parse: only read up to MAX_SCAN_MESSAGES lines, don't load entire file
    first_user_msg = ""
    last_user_msg = ""
    user_count = 0
    assistant_count = 0
    tool_uses = []
    files_mentioned = set()
    lines_parsed = 0

    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw_msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                lines_parsed += 1
                if lines_parsed > MAX_SCAN_MESSAGES:
                    break
                if not isinstance(raw_msg, dict):
                    continue

                # Claude Code JSONL wraps messages: {"type": "user", "message": {"role": "user", ...}}
                msg = raw_msg.get("message", raw_msg) if "message" in raw_msg else raw_msg
                if not isinstance(msg, dict):
                    continue
                role = msg.get("role", "") or raw_msg.get("type", "")
                content = msg.get("content", "")

                # Handle multi-part content
                if isinstance(content, list):
                    text_parts = []
                    for part in content:
                        if isinstance(part, dict):
                            if part.get("type") == "text":
                                text_parts.append(part.get("text", ""))
                            elif part.get("type") == "tool_use":
                                tool_uses.append(part.get("name", "unknown"))
                            elif part.get("type") == "tool_result":
                                result_content = part.get("content", "")
                                if isinstance(result_content, str):
                                    text_parts.append(result_content[:200])
                    content = " ".join(text_parts)
                elif not isinstance(content, str):
                    content = str(content)

                if role == "user":
                    user_count += 1
                    if not first_user_msg and content.strip():
                        first_user_msg = content.strip()[:300]
                    if content.strip():
                        last_user_msg = content.strip()[:200]
                elif role == "assistant":
                    assistant_count += 1

                files_mentioned.update(extract_file_mentions(content))
    except OSError:
        return {}

    if user_count == 0:
        return {}

    # Derive topic from first user message
    topic = first_user_msg[:100].replace('\n', ' ').strip() or "Untitled session"

    # Unique tools used
    unique_tools = sorted(set(tool_uses))

    return {
        "topic": topic,
        "first_message": first_user_msg,
        "last_message": last_user_msg,
        "user_messages": user_count,
        "assistant_messages": assistant_count,
        "total_messages": user_count + assistant_count,
        "tools_used": unique_tools[:15],
        "files_mentioned": sorted(files_mentioned)[:20],
    }


# ---------------------------------------------------------------------------
# Vault Writer (incremental)
# ---------------------------------------------------------------------------

def derive_project_name(cwd: str) -> str:
    """Get a reasonable project name from the working directory."""
    return Path(cwd).name if cwd else "unknown"


def update_session_note(session_id: str, cwd: str, transcript_path: str,
                        reason: str, transcript_data: dict):
    """Write or update a single session note in the vault."""
    sessions_dir = VAULT_DIR / "Sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(tz=timezone.utc)
    project_name = derive_project_name(cwd)
    note_id = f"session-{now.strftime('%Y%m%d-%H%M')}-{short_hash(session_id)}"

    topic = transcript_data.get("topic", "Untitled session")
    first_msg = transcript_data.get("first_message", "")
    last_msg = transcript_data.get("last_message", "")
    user_msgs = transcript_data.get("user_messages", 0)
    asst_msgs = transcript_data.get("assistant_messages", 0)
    total_msgs = transcript_data.get("total_messages", 0)
    tools = transcript_data.get("tools_used", [])
    files = transcript_data.get("files_mentioned", [])

    project_link = wikilink(slugify(project_name), "Projects")
    tools_str = ", ".join(f"`{t}`" for t in tools) or "_none_"
    files_str = "\n".join(f"- `{f}`" for f in files) or "- _none detected_"
    resume_link = resume_uri(cwd)

    fm = yaml_frontmatter({
        "type": "session",
        "session_id": session_id,
        "project": project_name,
        "cwd": cwd,
        "reason": reason,
        "created": now.isoformat(),
        "messages": total_msgs,
        "tags": ["session", reason],
    })

    body = f"""{fm}
# {topic[:80]}

[📂 Open in Sublime]({sublime_uri(cwd)})  |  [▶ Resume This Session]({resume_link})

| Field | Value |
|-------|-------|
| Project | {project_link} |
| Session ID | `{session_id}` |
| Working Dir | `{cwd}` |
| Messages | {user_msgs} user / {asst_msgs} assistant |
| Exit Reason | `{reason}` |
| Timestamp | {now.strftime('%Y-%m-%d %H:%M UTC')} |

## First Message
> {first_msg[:300]}

## Last Message
> {last_msg[:200]}

## Tools Used
{tools_str}

## Files Referenced
{files_str}

## Resume
```bash
cd {cwd}
claude --resume
```

## Transcript
`{transcript_path}`
"""

    note_path = sessions_dir / f"{note_id}.md"
    with open(note_path, 'w', encoding='utf-8') as f:
        f.write(body)

    log(f"Wrote session note: {note_path}")
    return note_id, project_name


def update_project_note(project_name: str, new_session_note_id: str, topic: str):
    """Append a session link to the project note. Creates the note if missing.

    This is O(1) — no scanning of other session files. The periodic full rebuild
    (via claude_vault.py / Shell Commands cron) handles complete reconciliation.
    """
    projects_dir = VAULT_DIR / "Projects"
    projects_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(project_name)
    note_path = projects_dir / f"{slug}.md"

    new_link = f"- {wikilink(new_session_note_id, 'Sessions')}"

    if note_path.exists():
        # Append the new session link after the "## Sessions" heading
        import re
        content = note_path.read_text(encoding='utf-8', errors='replace')
        # Insert after "## Sessions" line
        marker = "## Sessions (most recent first)"
        if marker in content:
            content = content.replace(marker, f"{marker}\n{new_link}", 1)
        else:
            content += f"\n{new_link}\n"
        note_path.write_text(content, encoding='utf-8')
    else:
        fm = yaml_frontmatter({
            "type": "project",
            "tags": ["project"],
        })
        body = f"""{fm}
# Project: {project_name}

## Sessions (most recent first)
{new_link}
"""
        note_path.write_text(body, encoding='utf-8')

    log(f"Updated project note: {note_path}")


def update_vault_index():
    """Lightweight index update — just count notes per folder.

    The full Index.md with complete listings is rebuilt by the periodic
    claude_vault.py cron. This keeps the hook fast.
    """
    index_path = VAULT_DIR / "Index.md"

    counts = []
    for folder in ["Sessions", "Projects", "Skills", "Rules", "Hooks", "MCPServers"]:
        folder_path = VAULT_DIR / folder
        if folder_path.exists():
            n = sum(1 for _ in folder_path.glob("*.md"))
            counts.append(f"| {folder} | {n} |")

    body = f"""---
type: index
tags:
  - MOC
---

# Claude Code Vault — Map of Content

_Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M')}_

| Category | Notes |
|----------|-------|
{chr(10).join(counts)}

_Full index rebuilt periodically by vault scanner._
"""

    with open(index_path, 'w', encoding='utf-8') as f:
        f.write(body)

    log("Updated Index.md")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Read hook input from stdin
    try:
        hook_input = json.load(sys.stdin)
    except (json.JSONDecodeError, EOFError):
        log("ERROR: Failed to read JSON from stdin")
        sys.exit(0)  # Exit 0 — don't block session close

    session_id = hook_input.get("session_id", "unknown")
    cwd = hook_input.get("cwd", os.getcwd())
    transcript_path = hook_input.get("transcript_path", "")
    reason = hook_input.get("reason", "unknown")

    log(f"SessionEnd fired: id={session_id} cwd={cwd} reason={reason}")

    # Skip vault update for certain exit reasons
    if reason in ("clear",):
        log(f"Skipping vault update for reason: {reason}")
        sys.exit(0)

    # Parse transcript for session metadata
    transcript_data = {}
    if transcript_path:
        transcript_data = parse_transcript(transcript_path)

    if not transcript_data.get("total_messages", 0):
        log("No messages found in transcript, skipping")
        sys.exit(0)

    # Ensure vault exists
    VAULT_DIR.mkdir(parents=True, exist_ok=True)

    # Write session note
    note_id, project_name = update_session_note(
        session_id, cwd, transcript_path, reason, transcript_data
    )

    # Update project note (O(1) append, not O(n) rescan)
    topic = transcript_data.get("topic", "Untitled")
    update_project_note(project_name, note_id, topic)

    # Regenerate index
    update_vault_index()

    log(f"Vault updated successfully: {note_id}")
    sys.exit(0)


if __name__ == "__main__":
    main()
