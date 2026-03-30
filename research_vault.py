#!/usr/bin/env python3
"""
research_vault.py — Scan .research/ sessions and generate Obsidian vault notes
for research reports, sources, content categories, and authors.

Reads session-manifest.json (written by /research skill) as the primary data source.
Falls back to results/*.json scanning for sessions without a manifest.

Usage:
    python research_vault.py --research-dirs /path/to/project1 /path/to/project2
    python research_vault.py --vault-dir ~/ObsidianVaults/ClaudeCode
"""

import argparse
import json
import os
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from vault_utils import (
    slugify, short_hash, yaml_frontmatter, wikilink, sublime_uri,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

RESEARCH_FOLDERS = ["Research", "Sources", "Content", "Authors"]

CATEGORY_LABELS = {
    "pdfs": "PDFs",
    "blogs": "Blogs",
    "app-notes": "App Notes",
    "html": "HTML",
    "repos": "Repos",
    "fetched": "Fetched",
    "unfetched": "Unfetched",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def safe_read_json(path: Path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def source_slug(title: str) -> str:
    return slugify(title, max_len=60)


def _get_url(src: dict) -> str:
    """Get the best URL from a source, handling both old and new schema."""
    return src.get("url") or src.get("url_or_doi") or src.get("doi") or ""


def _get_doi(src: dict) -> str:
    """Get DOI from a source."""
    doi = src.get("doi", "")
    if doi:
        return doi
    # Try extracting from url_or_doi or url
    url = src.get("url_or_doi") or src.get("url") or ""
    m = re.search(r'10\.\d{4,}/\S+', url)
    return m.group(0).rstrip('.') if m else ""


def doi_to_key(url: str = "", doi: str = "") -> str:
    """Create a dedup key from url and/or doi. Prefers DOI as stable identifier."""
    if doi:
        d = doi.strip().lower()
        m = re.search(r'10\.\d{4,}/\S+', d)
        if m:
            return m.group(0).rstrip('.')
    if url:
        s = url.strip().lower()
        m = re.search(r'10\.\d{4,}/\S+', s)
        if m:
            return m.group(0).rstrip('.')
        m = re.search(r'github\.com/([\w-]+/[\w.-]+)', s)
        if m:
            return f"github:{m.group(1)}"
        return s
    return ""


def _session_title(text: str, max_len: int = 50) -> str:
    clean = re.sub(r'[^\w\s]', ' ', text[:max_len])
    clean = re.sub(r'[_]', ' ', clean)
    return re.sub(r'\s+', ' ', clean).strip() or "untitled"


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

class ResearchScanner:
    """Scan .research/ directories for research session data."""

    def __init__(self, research_dirs: list[Path]):
        self.research_dirs = research_dirs

    def scan(self) -> dict:
        sessions = []
        all_sources = []

        for base_dir in self.research_dirs:
            research_path = base_dir / ".research"
            if not research_path.exists():
                continue

            project_name = base_dir.name

            for session_dir in sorted(research_path.iterdir()):
                if not session_dir.is_dir() or not session_dir.name.startswith("session-"):
                    continue

                session = self._parse_session(session_dir, project_name, str(base_dir))
                if session:
                    sessions.append(session)
                    all_sources.extend(session.get("_raw_sources", []))

        sources = self._dedup_sources(all_sources)
        authors = self._extract_authors(all_sources)

        content_count = sum(
            sum(len(items) for items in s.get("_content", {}).values())
            for s in sessions
        )

        print(f"  Found {len(sessions)} research sessions, {len(sources)} unique sources, "
              f"{len(authors)} authors, {content_count} content items")
        return {
            "sessions": sessions,
            "sources": sources,
            "authors": authors,
        }

    def _parse_session(self, session_dir: Path, project_name: str, project_path: str) -> dict | None:
        """Parse a .research/session-*/ directory."""
        manifest = safe_read_json(session_dir / "session-manifest.json")
        plan = safe_read_json(session_dir / "plan.json")
        report_path = session_dir / "report.md"

        if not manifest and not plan and not report_path.exists():
            return None

        # Extract metadata from report frontmatter
        report_meta = {}
        if report_path.exists():
            content = report_path.read_text(errors='replace')
            fm_match = re.match(r'^---\n(.+?)\n---\n', content, re.DOTALL)
            if fm_match:
                for line in fm_match.group(1).splitlines():
                    m = re.match(r'^(\w[\w_]*)\s*:\s*(.+)', line)
                    if m:
                        report_meta[m.group(1)] = m.group(2).strip().strip('"')

        # Content categories and sources from manifest (preferred) or results/*.json (fallback)
        raw_sources = []
        content_categories = {}

        if manifest:
            # Manifest is source of truth — skip results/*.json
            if "content" in manifest:
                content_categories = manifest["content"]

            # Unfetched sources from manifest
            unfetched_urls = set()
            if "sources" in manifest:
                unfetched = []
                for src in manifest["sources"].get("items", []):
                    status = src.get("status", "not_attempted")
                    if status != "saved":
                        unfetched.append(src)
                        url = _get_url(src).lower()
                        doi = _get_doi(src).lower()
                        if url: unfetched_urls.add(url)
                        if doi: unfetched_urls.add(doi)
                        gh = src.get("github_url", "").lower()
                        if gh: unfetched_urls.add(gh)
                if unfetched:
                    content_categories["unfetched"] = unfetched

            # Filter ALL content categories to exclude items that are in unfetched
            if unfetched_urls:
                for cat in list(content_categories.keys()):
                    if cat == "unfetched":
                        continue
                    if cat == "repos":
                        # Repos: only keep cloned ones
                        content_categories[cat] = [
                            r for r in content_categories[cat]
                            if r.get("github_url", "").lower() not in unfetched_urls
                            and r.get("cloned", False)
                        ]
                    else:
                        # PDFs/blogs/html/app-notes: only keep items with a local file that exists
                        content_categories[cat] = [
                            item for item in content_categories[cat]
                            if item.get("url", "").lower() not in unfetched_urls
                        ]
                    if not content_categories[cat]:
                        del content_categories[cat]
        else:
            # No manifest — fall back to results/*.json for Sources
            results_dir = session_dir / "results"
            if results_dir.exists():
                for result_file in results_dir.glob("*.json"):
                    data = safe_read_json(result_file)
                    if data and isinstance(data, dict):
                        role = data.get("role", result_file.stem)
                        all_results = data.get("results", []) + data.get("merged_results", [])
                        for result in all_results:
                            result["_from_role"] = role
                            result["_session_id"] = session_dir.name
                            result["_project"] = project_name
                            raw_sources.append(result)

        # Session timestamp from directory name
        ts_match = re.search(r'session-(\d{8}-\d{6})', session_dir.name)
        timestamp = ts_match.group(1) if ts_match else session_dir.name

        # Prefer manifest for title/query, fall back to report/plan
        title = (manifest or {}).get("title", report_meta.get("title", "Untitled Research"))
        query = (manifest or {}).get("query",
                    plan.get("core_question", report_meta.get("query", "Unknown query")) if plan
                    else report_meta.get("query", "Unknown query"))

        return {
            "id": session_dir.name,
            "timestamp": timestamp,
            "project_name": project_name,
            "project_path": project_path,
            "session_dir": str(session_dir),
            "query": query,
            "domain": plan.get("domain", "") if plan else "",
            "effort_level": plan.get("effort_level", "") if plan else "",
            "status": (manifest or {}).get("status", report_meta.get("status", "unknown")),
            "title": title,
            "total_results": int(report_meta.get("total_results_evaluated", 0)),
            "tier1_count": int(report_meta.get("tier1_recommendations", 0)),
            "tier2_count": int(report_meta.get("tier2_recommendations", 0)),
            "gaps_count": int(report_meta.get("gaps_identified", 0)),
            "tags": report_meta.get("tags", "").split("\n") if isinstance(report_meta.get("tags"), str) else [],
            "sub_questions": [sq["question"] for sq in plan.get("sub_questions", [])] if plan else [],
            "roles_executed": plan.get("roles_to_execute", []) if plan else [],
            "source_count": len(raw_sources),
            "_raw_sources": raw_sources,
            "_content": content_categories,
        }

    def _dedup_sources(self, sources: list[dict]) -> list[dict]:
        by_key = {}
        for src in sources:
            url = _get_url(src)
            doi = _get_doi(src)
            key = doi_to_key(url=url, doi=doi)
            if not key:
                key = slugify(src.get("title", "untitled"))

            if key in by_key:
                existing = by_key[key]
                existing.setdefault("_found_in_sessions", set()).add(src.get("_session_id", ""))
                existing.setdefault("_found_by_roles", set()).add(src.get("_from_role", ""))
                if src.get("relevance") == "high" and existing.get("relevance") != "high":
                    existing["relevance"] = "high"
                    existing["relevance_rationale"] = src.get("relevance_rationale", "")
            else:
                src.setdefault("_found_in_sessions", set()).add(src.get("_session_id", ""))
                src.setdefault("_found_by_roles", set()).add(src.get("_from_role", ""))
                by_key[key] = src

        for src in by_key.values():
            src["_found_in_sessions"] = sorted(src.get("_found_in_sessions", set()))
            src["_found_by_roles"] = sorted(src.get("_found_by_roles", set()))

        return list(by_key.values())

    def _extract_authors(self, sources: list[dict]) -> list[dict]:
        author_map = defaultdict(lambda: {"papers": [], "tags": set(), "roles": set()})

        for src in sources:
            authors = src.get("authors", [])
            title = src.get("title", "")
            tags = src.get("tags", [])

            for author in authors:
                if not author or len(author) < 3:
                    continue
                name = author.strip()
                entry = author_map[name]
                entry["name"] = name
                entry["papers"].append(title)
                entry["tags"].update(tags)
                entry["roles"].update([src.get("_from_role", "")])

        result = []
        for name, data in author_map.items():
            data["papers"] = list(set(data["papers"]))
            data["tags"] = sorted(data["tags"])
            data["roles"] = sorted(data["roles"])
            result.append(data)

        return sorted(result, key=lambda x: len(x["papers"]), reverse=True)


# ---------------------------------------------------------------------------
# Vault Generator
# ---------------------------------------------------------------------------

class ResearchVaultGenerator:
    """Generate Obsidian vault notes from research data."""

    def __init__(self, vault_dir: Path):
        self.vault_dir = vault_dir

    def generate(self, data: dict):
        for folder in RESEARCH_FOLDERS:
            (self.vault_dir / folder).mkdir(parents=True, exist_ok=True)

        generated = {f: [] for f in RESEARCH_FOLDERS}

        # --- Research session notes + content categories ---
        session_name_map = {}
        for session in data["sessions"]:
            name = self._write_research_session(session)
            generated["Research"].append(name)
            session_name_map[session["id"]] = name

            # Write content category nodes and items
            for cat_name, items in session.get("_content", {}).items():
                if not items:
                    continue
                cat_note_name = self._write_category_node(session, name, cat_name, items)
                generated["Content"].append(cat_note_name)

                for item in items:
                    item_name = self._write_content_item(item, cat_name, cat_note_name)
                    generated["Content"].append(item_name)

        # --- Source notes ---
        for source in data["sources"]:
            name = self._write_source(source, session_name_map)
            generated["Sources"].append(name)

        # --- Author notes ---
        for author in data["authors"]:
            name = self._write_author(author)
            generated["Authors"].append(name)

        total = sum(len(v) for v in generated.values())
        print(f"  Research vault: {total} notes generated")
        return generated

    def _write_research_session(self, s: dict) -> str:
        date = s["timestamp"][:8]
        title = _session_title(s.get("title", s["query"]))
        name = f"{date[:4]}-{date[4:6]}-{date[6:8]} {title}"

        sub_q = "\n".join(f"1. {q}" for q in s.get("sub_questions", [])) or "- _none_"

        # Content categories section
        content_section = ""
        content_cats = s.get("_content", {})
        if content_cats:
            cat_links = []
            sid_short = s["id"][-6:]
            for cat_name, items in content_cats.items():
                if not items:
                    continue
                label = CATEGORY_LABELS.get(cat_name, cat_name.title())
                cat_slug = f"{cat_name}-{sid_short}"
                cat_links.append(f"- {wikilink(cat_slug, 'Content')} ({len(items)} items)")
            if cat_links:
                content_section = f"\n## Content\n{chr(10).join(cat_links)}\n"

        fm = yaml_frontmatter({
            "type": "research",
            "query": s["query"][:200],
            "domain": s["domain"],
            "status": s["status"],
            "effort": s["effort_level"],
            "project": s["project_name"],
            "sources_found": s["source_count"],
            "tier1": s["tier1_count"],
            "tier2": s["tier2_count"],
            "gaps": s["gaps_count"],
            "tags": ["research", s["domain"].replace("/", "-").replace(" ", "-").lower()] if s["domain"] else ["research"],
        })

        body = f"""{fm}
# {s.get('title', 'Research Session')}

[📂 Open in Sublime]({sublime_uri(s['session_dir'])})

**Query:** {s['query']}
**Project:** {wikilink(slugify(s['project_name'].replace('/', '--')), 'Projects')}
**Date:** {s['timestamp']}
**Status:** {s['status']}
**Effort:** {s['effort_level']}

## Sub-Questions
{sub_q}
{content_section}
## Sources
{s['source_count']} sources evaluated — {s['tier1_count']} Tier 1, {s['tier2_count']} Tier 2

## Session Data
`{s['session_dir']}`
"""
        self._write_note("Research", name, body)
        return name

    def _write_category_node(self, session: dict, session_note_name: str,
                              cat_name: str, items: list) -> str:
        label = CATEGORY_LABELS.get(cat_name, cat_name.title())
        # Use session ID suffix for uniqueness across sessions, but display just the label
        sid_short = session["id"][-6:]  # last 6 chars of session-YYYYMMDD-HHMMSS
        name = f"{cat_name}-{sid_short}"

        # Build item links
        item_links = []
        for item in items:
            if cat_name == "repos":
                item_name = item.get("name", "unknown")
                item_slug = slugify(f"repo {item_name}", max_len=60)
                extra = f" — {item.get('language', '')} {'⭐' + str(item['stars']) if item.get('stars') else ''}"
                item_links.append(f"- {wikilink(item_slug, 'Content')}{extra}")
            elif cat_name == "unfetched":
                item_title = item.get("title", "unknown")
                item_slug = slugify(f"unfetched {item_title}", max_len=60)
                status = item.get("status", "not_attempted")
                emoji = {"paywall": "🔒", "failed": "❌", "not_attempted": "⏳"}.get(status, "❓")
                item_links.append(f"- {emoji} {wikilink(item_slug, 'Content')} — {status}")
            else:
                item_slug = slugify(item.get("name", "unknown"), max_len=60)
                has_pdf = " (PDF)" if item.get("pdf") else ""
                item_links.append(f"- {wikilink(item_slug, 'Content')}{has_pdf}")

        session_link = wikilink(session_note_name, "Research")

        fm = yaml_frontmatter({
            "type": "content-category",
            "category": cat_name,
            "session": session["id"],
            "item_count": len(items),
            "aliases": [label],
            "tags": ["content-category", cat_name],
        })

        body = f"""{fm}
# {label}

**Session:** {session_link}
**Category:** {label}
**Items:** {len(items)}

## Items
{chr(10).join(item_links) or '- _none_'}
"""
        self._write_note("Content", name, body)
        return name

    def _write_content_item(self, item: dict, cat_name: str,
                             cat_note_name: str) -> str:
        if cat_name == "repos":
            return self._write_repo_item(item, cat_note_name)
        if cat_name == "unfetched":
            return self._write_unfetched_item(item, cat_note_name)

        item_name = item.get("name", "unknown")
        name = slugify(item_name, max_len=60)

        title = item.get("title", item_name)
        url = item.get("url", "")
        file_path = item.get("file", "")
        pdf = item.get("pdf", "")

        tags = ["content-item", cat_name]
        if pdf:
            tags.append("has-pdf")

        cat_link = wikilink(cat_note_name, "Content")

        fm = yaml_frontmatter({
            "type": "content-item",
            "category": cat_name,
            "tags": tags,
        })

        pdf_line = f"\n**PDF:** `{pdf}`" if pdf else ""
        url_line = f"\n**URL:** {url}" if url else ""

        body = f"""{fm}
# {title}

**Category:** {cat_link}
**File:** `{file_path}`{pdf_line}{url_line}
"""
        self._write_note("Content", name, body)
        return name

    def _write_repo_item(self, item: dict, cat_note_name: str) -> str:
        repo_name = item.get("name", "unknown")
        name = slugify(f"repo {repo_name}", max_len=60)

        github_url = item.get("github_url", "")
        description = item.get("description", "")
        language = item.get("language", "")
        stars = item.get("stars")
        license_info = item.get("license", "")
        cloned = item.get("cloned", False)
        cloned_to = item.get("cloned_to", "")

        cat_link = wikilink(cat_note_name, "Content")

        fm = yaml_frontmatter({
            "type": "content-item",
            "category": "repos",
            "language": language or None,
            "stars": stars,
            "tags": ["content-item", "repos", language.lower()] if language else ["content-item", "repos"],
        })

        clone_line = f"\n**Cloned to:** `{cloned_to}`" if cloned and cloned_to else ""

        body = f"""{fm}
# {repo_name}

**Category:** {cat_link}
**URL:** {github_url}
**Language:** {language or 'unknown'} | **Stars:** {stars if stars is not None else '?'} | **License:** {license_info or 'unknown'}
{description}{clone_line}
"""
        self._write_note("Content", name, body)
        return name

    def _write_unfetched_item(self, item: dict, cat_note_name: str) -> str:
        title = item.get("title", "Unknown")
        name = slugify(f"unfetched {title}", max_len=60)

        url = _get_url(item)
        doi = _get_doi(item)
        status = item.get("status", "not_attempted")
        src_type = item.get("type", "unknown")
        tier = item.get("tier")
        reason = item.get("reason", "")
        found_by = ", ".join(item.get("found_by", []))

        cat_link = wikilink(cat_note_name, "Content")

        status_emoji = {"paywall": "🔒", "failed": "❌", "not_attempted": "⏳"}.get(status, "❓")
        tier_str = f"Tier {tier}" if tier else ""

        fm = yaml_frontmatter({
            "type": "content-item",
            "category": "unfetched",
            "status": status,
            "tags": ["content-item", "unfetched", status],
        })

        reason_line = f"\n**Reason:** {reason}" if reason else ""
        doi_line = f"\n**DOI:** {doi}" if doi else ""
        tier_line = f"\n**Tier:** {tier_str}" if tier_str else ""

        body = f"""{fm}
# {status_emoji} {title}

**Category:** {cat_link}
**Status:** {status}
**Type:** {src_type}{tier_line}
**URL:** {url}{doi_line}
**Found by:** {found_by}{reason_line}
"""
        self._write_note("Content", name, body)
        return name

    def _write_source(self, src: dict, session_name_map: dict = None) -> str:
        session_name_map = session_name_map or {}
        title = src.get("title", "Untitled")
        name = source_slug(title)

        authors = ", ".join(src.get("authors", [])) or "_unknown_"
        year = src.get("year", "")
        venue = src.get("venue", "")
        relevance = src.get("relevance", "unknown")
        tier = "Tier 1" if relevance == "high" else "Tier 2" if relevance == "medium" else "Tier 3"
        rationale = src.get("relevance_rationale", "")
        abstract = src.get("abstract_summary", "")
        key_contrib = src.get("key_contribution", "")
        action = src.get("recommended_action", "")
        url = _get_url(src)
        doi = _get_doi(src)
        src_type = src.get("type", "")
        license_info = src.get("license", "")
        flags = src.get("flags", [])
        confidence = src.get("confidence", "")

        cross_refs_list = []
        for ref in src.get("cross_references", []):
            if not ref:
                continue
            cross_refs_list.append(f"- {wikilink(source_slug(ref), 'Sources')}")
        cross_refs = "\n".join(cross_refs_list) or "- _none_"

        # Plain text — no wikilink to avoid graph clutter
        found_in = "\n".join(
            f"- {session_name_map.get(sid, sid)}"
            for sid in src.get("_found_in_sessions", [])
        ) or "- _direct_"

        author_links = "\n".join(
            f"- {wikilink(slugify(a, max_len=40), 'Authors')}"
            for a in src.get("authors", []) if a and len(a) >= 3
        ) or f"- {authors}"

        tags = ["source", tier.lower().replace(" ", "")]
        tags.extend(src.get("tags", [])[:5])
        tags.extend(flags)

        fm = yaml_frontmatter({
            "type": "source",
            "tier": tier,
            "relevance": relevance,
            "year": year or None,
            "action": action,
            "tags": tags,
        })

        body = f"""{fm}
# {title}

**{tier}** | {action.replace('_', ' ').title() if action else ''}
{"| ".join(f"`{f}`" for f in flags) if flags else ""}

**Authors:** {authors}
**Year:** {year or 'unknown'}
**Venue:** {venue}
{"**Type:** " + src_type if src_type else ""}
**URL:** {url}
{"**DOI:** " + doi if doi else ""}
{"**License:** " + license_info if license_info else ""}
**Confidence:** {confidence}

## Summary
{abstract or '_No abstract available_'}

## Key Contribution
{key_contrib or '_Not specified_'}

## Why This Matters
{rationale}

## Authors
{author_links}

## Cross-References
{cross_refs}

## Found By
{found_in}
"""
        self._write_note("Sources", name, body)
        return name

    def _write_author(self, author: dict) -> str:
        name = slugify(author["name"], max_len=40)

        paper_links = "\n".join(
            f"- {wikilink(source_slug(p), 'Sources')}"
            for p in author.get("papers", [])
        ) or "- _none_"

        tags = ["author"] + author.get("tags", [])[:5]

        fm = yaml_frontmatter({
            "type": "author",
            "paper_count": len(author.get("papers", [])),
            "tags": tags,
        })

        body = f"""{fm}
# {author['name']}

**Papers in vault:** {len(author.get('papers', []))}

## Papers
{paper_links}
"""
        self._write_note("Authors", name, body)
        return name

    def _write_note(self, folder: str, name: str, content: str):
        path = self.vault_dir / folder / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Generate Obsidian vault notes from .research/ sessions"
    )
    parser.add_argument(
        "--vault-dir", type=str,
        default=os.path.expanduser("~/ObsidianVaults/ClaudeCode"),
        help="Path to the Obsidian vault"
    )
    parser.add_argument(
        "--research-dirs", type=str, nargs="+",
        default=[],
        help="Project directories containing .research/ folders"
    )
    parser.add_argument(
        "--scan-work-root", type=str, default=None,
        help="Scan all subdirectories of this path for .research/ folders"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Scan and report but don't write vault"
    )
    args = parser.parse_args()

    vault_dir = Path(args.vault_dir)
    research_dirs = [Path(p) for p in args.research_dirs]

    if args.scan_work_root:
        root = Path(args.scan_work_root)
        if root.exists():
            for p in sorted(root.rglob(".research")):
                if p.is_dir():
                    research_dirs.append(p.parent)

    if not research_dirs:
        work_root = os.environ.get("CLAUDE_WORK_ROOT")
        for default_root in [Path(work_root)] if work_root else []:
            if default_root.exists():
                for p in sorted(default_root.rglob(".research")):
                    if p.is_dir():
                        research_dirs.append(p.parent)

    if not research_dirs:
        print("No .research/ directories found. Use --research-dirs or --scan-work-root.")
        return

    print(f"Research Vault Generator")
    print(f"  Vault dir:      {vault_dir}")
    print(f"  Research dirs:  {len(research_dirs)}")
    for d in research_dirs:
        print(f"    - {d}")
    print()

    print("Scanning research sessions...")
    scanner = ResearchScanner(research_dirs)
    data = scanner.scan()

    if args.dry_run:
        print(f"\n[DRY RUN] Would generate:")
        print(f"  {len(data['sessions'])} research notes")
        print(f"  {len(data['sources'])} source notes")
        print(f"  {len(data['authors'])} author notes")
        for s in data["sessions"]:
            content = s.get("_content", {})
            if content:
                print(f"  Session '{_session_title(s.get('title', '?'))}':")
                for cat, items in content.items():
                    print(f"    {CATEGORY_LABELS.get(cat, cat)}: {len(items)} items")
        return

    print("\nGenerating vault notes...")
    generator = ResearchVaultGenerator(vault_dir)
    generated = generator.generate(data)

    print(f"\nDone! Research notes added to {vault_dir}")


if __name__ == "__main__":
    main()
