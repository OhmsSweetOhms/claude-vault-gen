#!/usr/bin/env python3
"""
claude_vault.py — Scan Claude Code sessions, skills, hooks, and rules
into an Obsidian vault with wikilinks for graph visualization.

Usage:
    python claude_vault.py [--claude-dir ~/.claude] [--vault-dir ~/ObsidianVaults/ClaudeCode]
    python claude_vault.py --scan-skills /path/to/skills
    python claude_vault.py --scan-projects /path/to/project1 /path/to/project2
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from vault_utils import (
    slugify, short_hash, yaml_frontmatter, wikilink,
    extract_mentions, resume_uri, sublime_uri, classify_domain,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

VAULT_DIRS = ["Sessions", "Skills", "Hooks", "Rules", "Projects", "Commands", "MCPServers"]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def safe_read_json(path: Path) -> dict | list | None:
    """Read JSON file, returning None on failure."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def safe_read_text(path: Path) -> str:
    """Read text file, returning empty string on failure."""
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Scanners
# ---------------------------------------------------------------------------

class SessionScanner:
    """Scan ~/.claude/projects/ for session data."""

    def __init__(self, claude_dir: Path, vault_dir: Path = None):
        self.claude_dir = claude_dir
        self.projects_dir = claude_dir / "projects"
        self._resumable_ids = self._load_resumable_ids()
        self._excluded_ids = self._load_excluded_ids(vault_dir) if vault_dir else set()

    @staticmethod
    def _load_excluded_ids(vault_dir: Path) -> set[str]:
        """Load excluded session UUIDs from Sessions/_removed.md."""
        removed_path = vault_dir / "Sessions" / "_removed.md" if vault_dir else None
        if not removed_path or not removed_path.exists():
            return set()
        ids = set()
        in_block = False
        try:
            for line in removed_path.read_text(errors='replace').splitlines():
                if line.strip() == '```excluded':
                    in_block = True
                    continue
                if line.strip() == '```' and in_block:
                    break
                if in_block:
                    uuid = line.strip()
                    if uuid:
                        ids.add(uuid)
        except OSError:
            pass
        return ids

    def _load_resumable_ids(self) -> set[str]:
        """Load session IDs from history.jsonl — these are resumable."""
        history_path = self.claude_dir / "history.jsonl"
        ids = set()
        if not history_path.exists():
            return ids
        try:
            with open(history_path, 'r', encoding='utf-8', errors='replace') as f:
                for line in f:
                    try:
                        entry = json.loads(line.strip())
                        sid = entry.get("sessionId")
                        if sid:
                            ids.add(sid)
                    except json.JSONDecodeError:
                        continue
        except OSError:
            pass
        return ids

    def _derive_project_group(self, encoded_name: str, real_path: str) -> str:
        """Map a project to a logical group name.

        Uses CLAUDE_WORK_ROOT env var to create relative groupings.
        Falls back to leaf directory name.
        """
        work_root = os.environ.get("CLAUDE_WORK_ROOT")
        if work_root:
            p = Path(real_path)
            try:
                rel = p.relative_to(work_root)
                parts = rel.parts[:3]
                if parts:
                    return "/".join(parts)
            except ValueError:
                pass

        # Paths under ~/.claude get a tidy group
        p = Path(real_path)
        home = Path.home()
        claude_dir = home / ".claude"
        try:
            rel = p.relative_to(claude_dir)
            parts = rel.parts[:2]
            return "~claude-config/" + "/".join(parts) if parts else "~claude-config"
        except ValueError:
            pass

        return p.name

    @staticmethod
    def _reconstruct_project_path(encoded: str) -> str:
        """Best-effort reconstruction of the original path from Claude's encoded dir name.

        Claude Code encodes e.g. /home/user/my-project as -home-user-my-project.
        Naively replacing every '-' with '/' breaks hyphenated directory names.
        Strategy: walk from the root, greedily matching the longest real directory
        segment at each level.  Falls back to the encoded name if nothing matches.
        """
        if not encoded.startswith('-'):
            return encoded

        parts = encoded.lstrip('-').split('-')
        # Try greedy left-to-right: at each position, take the longest run of
        # parts that forms an existing directory.
        path = Path('/')
        i = 0
        while i < len(parts):
            matched = False
            # Try longest possible segment first (rejoin with '-')
            for j in range(len(parts), i, -1):
                candidate = '-'.join(parts[i:j])
                if (path / candidate).exists():
                    path = path / candidate
                    i = j
                    matched = True
                    break
            if not matched:
                # No match on disk — just use single part
                path = path / parts[i]
                i += 1
        return str(path)

    def scan(self) -> list[dict]:
        sessions = []
        if not self.projects_dir.exists():
            print(f"  [!] No projects dir found at {self.projects_dir}")
            return sessions

        for project_dir in sorted(self.projects_dir.iterdir()):
            if not project_dir.is_dir():
                continue

            # Claude Code encodes paths: /home/user/my-project -> -home-user-my-project
            # Reconstruction is lossy (hyphens in real path segments are ambiguous).
            # Store the raw encoded name and try to find the real path on disk.
            encoded_name = project_dir.name
            reconstructed = self._reconstruct_project_path(encoded_name)
            project_name = self._derive_project_group(encoded_name, reconstructed)

            # Scan for session files — skip subagent transcripts and excluded sessions
            for session_file in sorted(project_dir.glob("*.jsonl")):
                if session_file.stem in self._excluded_ids:
                    continue
                session = self._parse_session_file(session_file, project_name, reconstructed)
                if session:
                    sessions.append(session)

            for session_file in sorted(project_dir.glob("*.json")):
                if session_file.name in ("settings.json", "config.json"):
                    continue
                if session_file.stem in self._excluded_ids:
                    continue
                session = self._parse_session_file(session_file, project_name, reconstructed)
                if session:
                    sessions.append(session)

        print(f"  Found {len(sessions)} sessions")
        return sessions

    def _parse_session_file(self, path: Path, project_name: str, project_path: str) -> dict | None:
        """Parse a session file and extract metadata."""
        stat = path.stat()
        modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        # st_ctime on Linux is metadata-change time, not creation time.
        # Use st_birthtime where available (macOS/BSD), fall back to st_mtime.
        birth_ts = getattr(stat, 'st_birthtime', None) or stat.st_mtime
        created = datetime.fromtimestamp(birth_ts, tz=timezone.utc)
        size_kb = stat.st_size / 1024

        # Try to read and extract content
        messages = []
        raw = safe_read_text(path)

        if not raw.strip():
            return None

        # Try JSONL first
        if path.suffix == '.jsonl':
            for line in raw.strip().split('\n'):
                line = line.strip()
                if line:
                    try:
                        messages.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        else:
            data = safe_read_json(path)
            if isinstance(data, list):
                messages = data
            elif isinstance(data, dict):
                messages = data.get("messages", data.get("conversation", []))
                if not messages and "content" in data:
                    messages = [data]

        if not messages:
            return None

        # Extract first user message as session topic
        first_user_msg = ""
        user_msg_count = 0
        assistant_msg_count = 0
        files_mentioned = set()

        for raw_msg in messages:
            if not isinstance(raw_msg, dict):
                continue
            # Claude Code JSONL wraps messages: {"type": "user", "message": {"role": "user", "content": ...}}
            msg = raw_msg.get("message", raw_msg) if "message" in raw_msg else raw_msg
            if not isinstance(msg, dict):
                continue
            role = msg.get("role", "") or raw_msg.get("type", "")
            content = msg.get("content", "")

            if isinstance(content, list):
                # Multi-part content
                text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
                content = " ".join(text_parts)
            elif not isinstance(content, str):
                content = str(content)

            if role == "user":
                user_msg_count += 1
                if not first_user_msg and content.strip():
                    first_user_msg = content.strip()[:200]
            elif role == "assistant":
                assistant_msg_count += 1

            # Extract file references
            mentions = extract_mentions(content)
            files_mentioned.update(mentions["files"])

        if user_msg_count == 0:
            return None

        # Generate a topic/title from first message
        topic = first_user_msg[:80].replace('\n', ' ').strip()
        if not topic:
            topic = f"Session {path.stem}"

        session_id = f"{modified.strftime('%Y%m%d-%H%M')}-{short_hash(str(path))}"
        # The file stem is the session UUID used by claude --resume
        session_uuid = path.stem
        resumable = session_uuid in self._resumable_ids

        return {
            "id": session_id,
            "uuid": session_uuid,
            "resumable": resumable,
            "topic": topic,
            "first_message": first_user_msg,
            "project_name": project_name,
            "project_path": project_path,
            "file_path": str(path),
            "created": created.isoformat(),
            "modified": modified.isoformat(),
            "user_messages": user_msg_count,
            "assistant_messages": assistant_msg_count,
            "total_messages": user_msg_count + assistant_msg_count,
            "size_kb": round(size_kb, 1),
            "files_mentioned": sorted(files_mentioned)[:20],  # Cap at 20
            "resume_hint": f"claude --resume  # from {project_path}",
        }


class RulesScanner:
    """Scan for CLAUDE.md files and .claude/ config directories."""

    def __init__(self, claude_dir: Path, extra_paths: list[Path] = None):
        self.claude_dir = claude_dir
        self.extra_paths = extra_paths or []

    def scan(self) -> list[dict]:
        rules = []

        # Global CLAUDE.md
        global_claude_md = self.claude_dir / "CLAUDE.md"
        if global_claude_md.exists():
            rules.append(self._parse_rules_file(global_claude_md, scope="global"))

        # Global settings
        settings_file = self.claude_dir / "settings.json"
        if settings_file.exists():
            data = safe_read_json(settings_file)
            if data:
                rules.append({
                    "name": "Global Settings",
                    "scope": "global",
                    "type": "settings",
                    "file_path": str(settings_file),
                    "content_preview": json.dumps(data, indent=2)[:500],
                    "hooks": self._extract_hooks(data),
                    "permissions": data.get("permissions", {}),
                })

        # Scan project dirs for local CLAUDE.md / .claude/
        projects_dir = self.claude_dir / "projects"
        if projects_dir.exists():
            for pdir in projects_dir.iterdir():
                if not pdir.is_dir():
                    continue
                local_claude_md = pdir / "CLAUDE.md"
                if local_claude_md.exists():
                    rules.append(self._parse_rules_file(local_claude_md, scope="project", project=pdir.name))

                local_settings = pdir / "settings.json"
                if local_settings.exists():
                    data = safe_read_json(local_settings)
                    if data:
                        rules.append({
                            "name": f"Settings: {pdir.name}",
                            "scope": "project",
                            "project": pdir.name,
                            "type": "settings",
                            "file_path": str(local_settings),
                            "content_preview": json.dumps(data, indent=2)[:500],
                            "hooks": self._extract_hooks(data),
                        })

        # Scan extra paths (user project directories)
        for p in self.extra_paths:
            p = Path(p)
            claude_md = p / "CLAUDE.md"
            if claude_md.exists():
                rules.append(self._parse_rules_file(claude_md, scope="project", project=p.name))
            claude_dir_local = p / ".claude"
            if claude_dir_local.is_dir():
                for f in claude_dir_local.glob("*.md"):
                    rules.append(self._parse_rules_file(f, scope="project", project=p.name))
                for f in claude_dir_local.glob("*.json"):
                    data = safe_read_json(f)
                    if data:
                        rules.append({
                            "name": f"Config: {p.name}/{f.name}",
                            "scope": "project",
                            "project": p.name,
                            "type": "settings",
                            "file_path": str(f),
                            "content_preview": json.dumps(data, indent=2)[:500],
                            "hooks": self._extract_hooks(data),
                        })

        print(f"  Found {len(rules)} rules/configs")
        return rules

    def _parse_rules_file(self, path: Path, scope: str, project: str = "") -> dict:
        content = safe_read_text(path)
        # Extract section headers as rule topics
        headers = re.findall(r'^#{1,3}\s+(.+)', content, re.MULTILINE)
        mentions = extract_mentions(content)

        return {
            "name": f"CLAUDE.md: {project or 'global'}",
            "scope": scope,
            "project": project,
            "type": "claude-md",
            "file_path": str(path),
            "headers": headers,
            "content_preview": content[:800],
            "full_content": content,
            "files_mentioned": mentions["files"],
            "hooks": [],
        }

    def _extract_hooks(self, data: dict) -> list[str]:
        hooks = []
        if isinstance(data, dict):
            for key in ("hooks", "preCompact", "postCompact", "onSave", "onExit", "lifecycle"):
                if key in data:
                    val = data[key]
                    if isinstance(val, str):
                        hooks.append(f"{key}: {val}")
                    elif isinstance(val, dict):
                        for hk, hv in val.items():
                            hooks.append(f"{key}.{hk}: {hv}")
                    elif isinstance(val, list):
                        for item in val:
                            hooks.append(f"{key}: {item}")
        return hooks


class SkillsScanner:
    """Scan for SKILL.md files."""

    def __init__(self, skill_paths: list[Path]):
        self.skill_paths = skill_paths

    def scan(self) -> list[dict]:
        skills = []

        for base_path in self.skill_paths:
            base_path = Path(base_path)
            if not base_path.exists():
                continue

            for skill_md in base_path.rglob("SKILL.md"):
                skill = self._parse_skill(skill_md, base_path)
                if skill:
                    skills.append(skill)

        print(f"  Found {len(skills)} skills")
        return skills

    def _parse_skill(self, path: Path, base_path: Path) -> dict | None:
        content = safe_read_text(path)
        if not content.strip():
            return None

        # Skill name from parent directory
        skill_name = path.parent.name
        relative = path.relative_to(base_path)
        category = str(relative.parts[0]) if len(relative.parts) > 1 else "uncategorized"

        # Extract description: skip YAML frontmatter if present
        body = content.strip()
        if body.startswith('---'):
            end = body.find('---', 3)
            if end != -1:
                body = body[end + 3:].strip()

        # Also try to extract from frontmatter description field
        description = ""
        fm_match = re.search(r'^description:\s*(.+)', content, re.MULTILINE)
        if fm_match:
            description = fm_match.group(1).strip()[:200]
        else:
            for line in body.split('\n'):
                line = line.strip()
                if line and not line.startswith('#') and not line.startswith('-'):
                    description = line[:200]
                    break

        headers = re.findall(r'^#{1,3}\s+(.+)', content, re.MULTILINE)
        mentions = extract_mentions(content)

        # Check for dependencies/references to other skills
        skill_refs = re.findall(r'skills?/(\w+)', content, re.IGNORECASE)

        return {
            "name": skill_name,
            "category": category,
            "description": description,
            "file_path": str(path),
            "headers": headers,
            "content_preview": content[:600],
            "files_mentioned": mentions["files"],
            "skill_refs": list(set(skill_refs)),
            "tools_mentioned": mentions["tools"],
        }


class MCPScanner:
    """Scan for MCP server configurations."""

    def __init__(self, claude_dir: Path, extra_paths: list[Path] = None):
        self.claude_dir = claude_dir
        self.extra_paths = extra_paths or []

    def scan(self) -> list[dict]:
        servers = []
        search_paths = [self.claude_dir] + self.extra_paths

        for base in search_paths:
            base = Path(base)
            # Look in common MCP config locations
            for config_name in ("mcp_servers.json", "mcp.json", ".mcp.json"):
                cfg_path = base / config_name
                if cfg_path.exists():
                    data = safe_read_json(cfg_path)
                    if isinstance(data, dict):
                        for name, config in data.get("mcpServers", data).items():
                            if isinstance(config, dict):
                                servers.append({
                                    "name": name,
                                    "command": config.get("command", ""),
                                    "args": config.get("args", []),
                                    "source_file": str(cfg_path),
                                    "scope": "global" if base == self.claude_dir else "project",
                                })

            # Also check .claude/ subdirectory
            claude_subdir = base / ".claude"
            if claude_subdir.is_dir():
                for config_name in ("mcp_servers.json", "mcp.json"):
                    cfg_path = claude_subdir / config_name
                    if cfg_path.exists():
                        data = safe_read_json(cfg_path)
                        if isinstance(data, dict):
                            for name, config in data.get("mcpServers", data).items():
                                if isinstance(config, dict):
                                    servers.append({
                                        "name": name,
                                        "command": config.get("command", ""),
                                        "args": config.get("args", []),
                                        "source_file": str(cfg_path),
                                        "scope": "project",
                                    })

        # Deduplicate
        seen = set()
        unique = []
        for s in servers:
            key = s["name"]
            if key not in seen:
                seen.add(key)
                unique.append(s)

        print(f"  Found {len(unique)} MCP servers")
        return unique


# ---------------------------------------------------------------------------
# Vault Generator
# ---------------------------------------------------------------------------

def _session_title(topic: str, max_len: int = 50) -> str:
    """Clean a session topic into a readable title (spaces between words)."""
    # Replace dashes, underscores, and special chars with spaces
    clean = re.sub(r'[^\w\s]', ' ', topic[:max_len])
    clean = re.sub(r'[_]', ' ', clean)
    return re.sub(r'\s+', ' ', clean).strip() or "untitled"


class VaultGenerator:
    """Generate Obsidian vault from scanned data."""

    def __init__(self, vault_dir: Path):
        self.vault_dir = vault_dir

    def generate(self, sessions: list, skills: list, rules: list, mcp_servers: list):
        # Create directory structure
        for d in VAULT_DIRS:
            (self.vault_dir / d).mkdir(parents=True, exist_ok=True)

        # Track all generated notes for the index
        generated = {"Sessions": [], "Skills": [], "Rules": [], "Hooks": [], "Projects": [], "MCPServers": [], "Commands": []}

        # --- Sessions ---
        project_set = set()
        for s in sessions:
            name = self._write_session(s)
            generated["Sessions"].append(name)
            project_set.add(s["project_name"])

        # --- Skills ---
        for skill in skills:
            name = self._write_skill(skill)
            generated["Skills"].append(name)

        # --- Rules & Hooks ---
        all_hooks = []
        for rule in rules:
            name = self._write_rule(rule)
            generated["Rules"].append(name)
            # Extract hooks into their own notes
            for hook in rule.get("hooks", []):
                hook_name = self._write_hook(hook, rule)
                if hook_name:
                    all_hooks.append(hook_name)
                    generated["Hooks"].append(hook_name)

        # --- MCP Servers ---
        for server in mcp_servers:
            name = self._write_mcp_server(server)
            generated["MCPServers"].append(name)

        # --- Projects (derived from sessions + config children) ---
        # Pre-group sessions by project name to avoid O(n×m) linear search
        from collections import defaultdict
        sessions_by_project = defaultdict(list)
        for s in sessions:
            sessions_by_project[s["project_name"]].append(s)
        # Ensure config projects exist even without sessions
        project_set.add("~claude-config")
        project_set.add("~claude-config/skills")
        for proj in sorted(project_set):
            proj_sessions = sessions_by_project.get(proj, [])
            name = self._write_project(proj, proj_sessions, generated)
            generated["Projects"].append(name)

        # --- Index / MOC (Map of Content) ---
        self._write_index(generated)

        # --- Dashboard ---
        self._write_dashboard(sessions, skills, rules, mcp_servers, all_hooks)

        total = sum(len(v) for v in generated.values()) + 2  # +2 for index and dashboard
        print(f"\n  Vault generated: {total} notes in {self.vault_dir}")

    # --- Writers ---

    def _write_session(self, s: dict) -> str:
        # Human-readable filename: date prefix + topic in plain words
        date_prefix = s['modified'][:10]  # YYYY-MM-DD
        name = f"{date_prefix} {_session_title(s['topic'])}"
        project_link = wikilink(slugify(s['project_name'].replace("/", "--")), "Projects")

        # Tag session with its parent domain
        domain = classify_domain(s["project_name"])
        session_domain = f"{domain}-session" if domain != "project" else "session"

        fm = yaml_frontmatter({
            "type": "session",
            "created": s["created"],
            "modified": s["modified"],
            "project": s["project_name"],
            "messages": s["total_messages"],
            "size_kb": s["size_kb"],
            "tags": ["session", session_domain],
        })

        files_links = "\n".join(f"- `{f}`" for f in s["files_mentioned"][:15]) or "- _none detected_"

        body = f"""{fm}
# {s['topic'][:80]}

[📂 Open in Sublime]({sublime_uri(s['project_path'])}){"  |  [▶ Resume This Session](" + resume_uri(s['project_path']) + ")" if s.get('resumable') else ""}

| Field | Value |
|-------|-------|
| Project | {project_link} |
| Messages | {s['user_messages']} user / {s['assistant_messages']} assistant |
| Size | {s['size_kb']} KB |
| Created | {s['created']} |
| Modified | {s['modified']} |

## First Message
> {s['first_message'][:300]}

## Files Referenced
{files_links}

## Resume
```bash
{s['resume_hint']}
```

## Source
`{s['file_path']}`
"""
        self._write_note("Sessions", name, body)
        return name

    def _write_project(self, project_name: str, sessions: list, generated: dict = None) -> str:
        # Convert group paths like 'socks/modules/i2c' to safe filenames
        name = slugify(project_name.replace("/", "--"))
        session_links = "\n".join(
            f"- {wikilink(s['modified'][:10] + ' ' + _session_title(s['topic']), 'Sessions')}"
            for s in sorted(sessions, key=lambda x: x['modified'], reverse=True)
        )

        domain = classify_domain(project_name)
        group_parts = project_name.split("/")
        tags = [domain]
        for i in range(len(group_parts)):
            tags.append("-".join(group_parts[:i+1]))

        project_path = sessions[0]['project_path'] if sessions else 'unknown'

        # Build child links for config projects
        children_section = ""
        if generated and project_name == "~claude-config":
            # Link to skills, rules, hooks, MCP servers
            child_links = []
            child_links.append(f"- {wikilink('claude-config--skills', 'Projects')} — Skills")
            for r in generated.get("Rules", []):
                child_links.append(f"- {wikilink(r, 'Rules')}")
            for h in generated.get("Hooks", []):
                child_links.append(f"- {wikilink(h, 'Hooks')}")
            for m in generated.get("MCPServers", []):
                child_links.append(f"- {wikilink(m, 'MCPServers')}")
            children_section = f"\n## Config Children\n{chr(10).join(child_links)}\n"
        elif generated and project_name == "~claude-config/skills":
            child_links = [f"- {wikilink(s, 'Skills')}" for s in generated.get("Skills", [])]
            parent_link = wikilink("claude-config", "Projects")
            children_section = f"\n**Parent:** {parent_link}\n\n## Skills\n{chr(10).join(child_links)}\n"

        fm = yaml_frontmatter({
            "type": "project",
            "group": project_name,
            "session_count": len(sessions),
            "tags": tags,
        })

        sublime_link = f"[📂 Open in Sublime]({sublime_uri(project_path)})\n" if project_path != 'unknown' else ""

        body = f"""{fm}
# Project: {project_name}

{sublime_link}{children_section}
**Path:** `{project_path}`
**Sessions:** {len(sessions)}

## Sessions (most recent first)
{session_links or '- _no sessions_'}
"""
        self._write_note("Projects", name, body)
        return name

    def _write_skill(self, skill: dict) -> str:
        name = slugify(skill["name"])

        refs = "\n".join(f"- {wikilink(slugify(r), 'Skills')}" for r in skill.get("skill_refs", []) if r != skill["name"])
        files = "\n".join(f"- `{f}`" for f in skill.get("files_mentioned", [])[:10])

        fm = yaml_frontmatter({
            "type": "skill",
            "category": skill["category"],
            "tags": ["skill", skill["category"]],
        })

        # Link to parent config node mirroring .claude/ structure
        config_link = wikilink("claude-config--skills", "Projects")

        body = f"""{fm}
# Skill: {skill['name']}

[📂 Open in Sublime]({sublime_uri(skill['file_path'])})

**Parent:** {config_link}
**Category:** {skill['category']}
**Path:** `{skill['file_path']}`

## Description
{skill.get('description', '_No description extracted_')}

## Sections
{chr(10).join(f'- {h}' for h in skill.get('headers', [])) or '- _none_'}

## References Other Skills
{refs or '- _none_'}

## Files Mentioned
{files or '- _none_'}

## Preview
```
{skill.get('content_preview', '')[:500]}
```
"""
        self._write_note("Skills", name, body)
        return name

    def _write_rule(self, rule: dict) -> str:
        name = slugify(rule["name"])

        hook_links = "\n".join(
            f"- {wikilink(slugify(h.split(':')[0]), 'Hooks')}" for h in rule.get("hooks", [])
        )

        project_link = ""
        if rule.get("project"):
            project_link = f"**Project:** {wikilink(slugify(rule['project']), 'Projects')}"

        fm = yaml_frontmatter({
            "type": "rule",
            "scope": rule["scope"],
            "rule_type": rule["type"],
            "tags": ["rule", rule["scope"]],
        })

        config_link = wikilink("claude-config", "Projects")

        body = f"""{fm}
# Rule: {rule['name']}

[📂 Open in Sublime]({sublime_uri(rule['file_path'])})

**Parent:** {config_link}
**Scope:** {rule['scope']}
**Type:** {rule['type']}
**Path:** `{rule['file_path']}`
{project_link}

## Sections
{chr(10).join(f'- {h}' for h in rule.get('headers', [])) or '- _none_'}

## Hooks Defined
{hook_links or '- _none_'}

## Content Preview
```
{rule.get('content_preview', '')[:600]}
```
"""
        self._write_note("Rules", name, body)
        return name

    def _write_hook(self, hook_str: str, source_rule: dict) -> str | None:
        if not hook_str.strip():
            return None
        name = slugify(hook_str.split(':')[0])
        rule_link = wikilink(slugify(source_rule["name"]), "Rules")

        fm = yaml_frontmatter({
            "type": "hook",
            "scope": source_rule.get("scope", "unknown"),
            "tags": ["hook"],
        })

        config_link = wikilink("claude-config", "Projects")

        body = f"""{fm}
# Hook: {hook_str}

[📂 Open in Sublime]({sublime_uri(source_rule.get('file_path', ''))})

**Parent:** {config_link}
**Defined in:** {rule_link}
**Scope:** {source_rule.get('scope', 'unknown')}

## Details
`{hook_str}`
"""
        self._write_note("Hooks", name, body)
        return name

    def _write_mcp_server(self, server: dict) -> str:
        name = slugify(server["name"])

        fm = yaml_frontmatter({
            "type": "mcp-server",
            "scope": server.get("scope", "unknown"),
            "command": server.get("command", ""),
            "tags": ["mcp-server"],
        })

        args_str = " ".join(server.get("args", []))

        config_link = wikilink("claude-config", "Projects")

        body = f"""{fm}
# MCP Server: {server['name']}

[📂 Open in Sublime]({sublime_uri(server.get('source_file', ''))})

**Parent:** {config_link}
**Command:** `{server.get('command', '')} {args_str}`
**Scope:** {server.get('scope', 'unknown')}
**Config:** `{server.get('source_file', '')}`
"""
        self._write_note("MCPServers", name, body)
        return name

    def _write_index(self, generated: dict):
        """Write the main Map of Content."""
        sections = []
        for category, names in generated.items():
            if not names:
                continue
            # Plain text list — no wikilinks so Index doesn't clutter the graph
            items = "\n".join(f"- {n}" for n in sorted(set(names)))
            sections.append(f"## {category} ({len(set(names))})\n{items}")

        body = f"""---
type: index
tags:
  - MOC
---

# Claude Code Vault — Map of Content

_Auto-generated by `claude_vault.py` on {datetime.now().strftime('%Y-%m-%d %H:%M')}_

{chr(10).join(sections)}
"""
        self._write_note("", "Index", body)

    def _write_dashboard(self, sessions, skills, rules, mcp_servers, hooks):
        """Write a stats dashboard note."""
        now = datetime.now().strftime('%Y-%m-%d %H:%M')

        # Session timeline
        by_month = {}
        for s in sessions:
            month = s["modified"][:7]
            by_month[month] = by_month.get(month, 0) + 1
        timeline = "\n".join(f"| {m} | {c} |" for m, c in sorted(by_month.items()))

        body = f"""---
type: dashboard
tags:
  - dashboard
  - MOC
---

# Claude Code Dashboard

_Last updated: {now}_

## Summary

| Category | Count |
|----------|-------|
| Sessions | {len(sessions)} |
| Skills | {len(skills)} |
| Rules/Configs | {len(rules)} |
| Hooks | {len(hooks)} |
| MCP Servers | {len(mcp_servers)} |

## Session Timeline

| Month | Sessions |
|-------|----------|
{timeline}

## Quick Links
- Index — Full map of content

## Graph Tips
- **Color by tag** in Graph View settings to distinguish sessions/skills/rules/hooks
- **Filter by folder** to focus on one category
- Use the `type` frontmatter field in Dataview queries
"""
        self._write_note("", "Dashboard", body)

    def _write_note(self, folder: str, name: str, content: str):
        if folder:
            path = self.vault_dir / folder / f"{name}.md"
        else:
            path = self.vault_dir / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Generate an Obsidian vault from Claude Code session/config data"
    )
    parser.add_argument(
        "--claude-dir", type=str, default=os.path.expanduser("~/.claude"),
        help="Path to Claude Code config directory (default: ~/.claude)"
    )
    parser.add_argument(
        "--vault-dir", type=str, default=os.path.expanduser("~/ObsidianVaults/ClaudeCode"),
        help="Path to output Obsidian vault (default: ~/ObsidianVaults/ClaudeCode)"
    )
    parser.add_argument(
        "--scan-skills", type=str, nargs="*", default=[],
        help="Additional paths to scan for SKILL.md files"
    )
    parser.add_argument(
        "--scan-projects", type=str, nargs="*", default=[],
        help="Additional project directories to scan for CLAUDE.md / .claude/"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Scan and report but don't write vault"
    )
    args = parser.parse_args()

    claude_dir = Path(args.claude_dir)
    vault_dir = Path(args.vault_dir)
    extra_skill_paths = [Path(p) for p in args.scan_skills]
    extra_project_paths = [Path(p) for p in args.scan_projects]

    print(f"Claude Code Obsidian Vault Generator")
    print(f"  Claude dir:  {claude_dir}")
    print(f"  Vault dir:   {vault_dir}")
    print()

    # Default skill search paths (deduplicate resolved paths)
    raw_skill_paths = [
        claude_dir / "skills",
        Path.home() / ".claude" / "skills",
    ] + extra_skill_paths

    seen_paths = set()
    skill_paths = []
    for p in raw_skill_paths:
        resolved = p.resolve()
        if resolved not in seen_paths:
            seen_paths.add(resolved)
            skill_paths.append(p)

    # For systems with /mnt/skills (like this environment)
    for mnt_skills in [Path("/mnt/skills/public"), Path("/mnt/skills/examples"), Path("/mnt/skills/user")]:
        if mnt_skills.exists():
            skill_paths.append(mnt_skills)

    print("Scanning sessions...")
    session_scanner = SessionScanner(claude_dir, vault_dir)
    sessions = session_scanner.scan()

    print("Scanning rules & configs...")
    rules_scanner = RulesScanner(claude_dir, extra_project_paths)
    rules = rules_scanner.scan()

    print("Scanning skills...")
    skills_scanner = SkillsScanner(skill_paths)
    skills = skills_scanner.scan()

    print("Scanning MCP servers...")
    mcp_scanner = MCPScanner(claude_dir, extra_project_paths)
    mcp_servers = mcp_scanner.scan()

    if args.dry_run:
        print("\n[DRY RUN] Would generate vault with:")
        print(f"  {len(sessions)} session notes")
        print(f"  {len(skills)} skill notes")
        print(f"  {len(rules)} rule notes")
        print(f"  {len(mcp_servers)} MCP server notes")
        return

    print("\nGenerating vault...")
    generator = VaultGenerator(vault_dir)
    generator.generate(sessions, skills, rules, mcp_servers)

    print(f"\nDone! Open {vault_dir} as a vault in Obsidian.")
    print("Tip: Enable Graph View and color nodes by tag for best results.")


if __name__ == "__main__":
    main()
