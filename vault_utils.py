"""
vault_utils.py — Shared utilities for claude-vault-gen.

Used by both claude_vault.py (batch scanner) and session_end_vault_hook.py (incremental hook).
"""

import hashlib
import os
import re
from pathlib import Path
from urllib.parse import quote

# ---------------------------------------------------------------------------
# Config — override with env vars
# ---------------------------------------------------------------------------

VAULT_NAME = os.environ.get("CLAUDE_VAULT_NAME", "ClaudeCode")

# Shell Commands plugin command IDs
CMD_RESUME = "claude_resume_002"
CMD_SUBLIME = "sublime_open_003"
CMD_REBUILD = "vault_rebuild_001"


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def slugify(text: str, max_len: int = 80) -> str:
    """Convert text to a safe filename slug."""
    text = re.sub(r'[^\w\s-]', '', text.lower().strip())
    text = re.sub(r'[\s_]+', '-', text)
    return text[:max_len].rstrip('-')


def short_hash(text: str, length: int = 6) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:length]


def yaml_frontmatter(fields: dict) -> str:
    """Render YAML frontmatter block."""
    lines = []
    for k, v in fields.items():
        if isinstance(v, list):
            lines.append(f"{k}:")
            for item in v:
                lines.append(f'  - "{item}"')
        elif isinstance(v, bool):
            lines.append(f"{k}: {'true' if v else 'false'}")
        elif v is None:
            lines.append(f"{k}: null")
        else:
            val = str(v).replace('"', '\\"')
            lines.append(f'{k}: "{val}"')
    return f"---\n{chr(10).join(lines)}\n---\n"


def wikilink(name: str, folder: str = "") -> str:
    """Create an Obsidian wikilink."""
    if folder:
        return f"[[{folder}/{name}|{name}]]"
    return f"[[{name}]]"


# ---------------------------------------------------------------------------
# File mention extraction
# ---------------------------------------------------------------------------

# Comprehensive extension list (superset of both scanners)
_FILE_MENTION_RE = re.compile(
    r'[\w./+-]+\.(?:py|ts|js|jsx|tsx|md|json|toml|yaml|yml|sh|v|sv|vhd|xdc|rs|go|c|h|cpp)'
)


def extract_file_mentions(text: str, limit: int = 20) -> list[str]:
    """Extract file path mentions from text content."""
    return list(set(_FILE_MENTION_RE.findall(text)))[:limit]


def extract_mentions(text: str) -> dict:
    """Extract potential cross-references from text content."""
    return {
        "files": extract_file_mentions(text),
        "tools": list(set(re.findall(r'(?:mcp|tool)[_-][\w-]+', text, re.IGNORECASE))),
        "skills": list(set(re.findall(r'SKILL\.md|skill[_-]\w+', text, re.IGNORECASE))),
    }


# ---------------------------------------------------------------------------
# Obsidian URI generation
# ---------------------------------------------------------------------------

def resume_uri(cwd: str) -> str:
    """Generate an obsidian:// URI that triggers claude --resume via Shell Commands plugin."""
    return f"obsidian://shell-commands?vault={quote(VAULT_NAME)}&execute={CMD_RESUME}&_cwd={quote(cwd, safe='')}"


def sublime_uri(path: str) -> str:
    """Generate an obsidian:// URI that opens a path in Sublime Text.

    If path points to a file (has an extension), opens its parent directory.
    """
    p = Path(path)
    folder = str(p.parent) if p.suffix else str(p)
    return f"obsidian://shell-commands?vault={quote(VAULT_NAME)}&execute={CMD_SUBLIME}&_cwd={quote(folder, safe='')}"


# ---------------------------------------------------------------------------
# Domain classification
# ---------------------------------------------------------------------------

def classify_domain(project_name: str) -> str:
    """Classify a project name into a domain for graph coloring."""
    if project_name.startswith(("socks", "work")):
        return "socks"
    elif project_name.startswith(("~claude", "~home")):
        return "claude-config"
    elif project_name.startswith("tools"):
        return "tools"
    return "project"
