#!/usr/bin/env python3
"""
vault_clean.py — Clean up research sessions and their vault artifacts.

Usage:
    # List all research sessions
    python vault_clean.py --list

    # Remove a research session by name fragment
    python vault_clean.py --remove "Cislunar"

    # Remove orphaned vault notes (Sources/Authors/Content with no Research parent)
    python vault_clean.py --orphans

    # Full clean rebuild: wipe all research notes and regenerate
    python vault_clean.py --rebuild
"""

import argparse
import os
import re
import sys
from pathlib import Path

VAULT_DIR = Path(os.environ.get(
    "CLAUDE_VAULT_DIR",
    os.path.expanduser("~/ObsidianVaults/ClaudeCode")
))

RESEARCH_FOLDERS = ["Research", "Sources", "Authors", "Content"]
VAULT_GEN_DIR = Path(__file__).resolve().parent


def list_sessions():
    """List all research sessions in the vault and on disk."""
    print("=== Research Sessions in Vault ===")
    research_dir = VAULT_DIR / "Research"
    if research_dir.exists():
        for f in sorted(research_dir.glob("*.md")):
            if f.name.startswith("_"):
                continue
            print(f"  {f.stem}")
    else:
        print("  (none)")

    print("\n=== Research Sessions on Disk ===")
    # Scan default work roots
    work_root = os.environ.get("CLAUDE_WORK_ROOT")
    for root in [Path(work_root)] if work_root else []:
        if not root.exists():
            continue
        for research_dir_path in sorted(root.rglob(".research")):
            if not research_dir_path.is_dir():
                continue
            for session_dir in sorted(research_dir_path.iterdir()):
                if session_dir.is_dir() and session_dir.name.startswith("session-"):
                    report = session_dir / "report.md"
                    status = "has report" if report.exists() else "no report"
                    print(f"  {session_dir}  ({status})")


def remove_session_interactive(dry_run: bool = False):
    """Show numbered list of research sessions and let user pick which to remove."""
    research_dir = VAULT_DIR / "Research"
    if not research_dir.exists():
        print("No Research/ folder found.")
        return

    sessions = sorted(
        [f for f in research_dir.glob("*.md") if not f.name.startswith("_")],
        key=lambda f: f.stem
    )
    if not sessions:
        print("No research sessions in vault.")
        return

    print("Research sessions:")
    for i, f in enumerate(sessions, 1):
        print(f"  {i:2d}. {f.stem}")

    print()
    choice = input("Enter number(s) to remove (comma-separated, or 'q' to quit): ").strip()
    if choice.lower() in ('q', ''):
        print("Cancelled.")
        return

    try:
        indices = [int(x.strip()) for x in choice.split(",")]
    except ValueError:
        print("Invalid input.")
        return

    matched_research = []
    for idx in indices:
        if 1 <= idx <= len(sessions):
            matched_research.append(sessions[idx - 1])
        else:
            print(f"  Skipping invalid index: {idx}")

    if not matched_research:
        print("No valid selections.")
        return

    print(f"\nSelected {len(matched_research)} session(s):")
    for f in matched_research:
        print(f"  {f.stem}")
    removed_files = []

    # 2. Collect all wikilinks from the matched research notes → find related Sources
    related_sources = set()
    for f in matched_research:
        content = f.read_text(errors='replace')
        # Find all [[Sources/slug]] links
        for m in re.finditer(r'\[\[Sources/([^\]|]+?)(?:\|[^\]]+)?\]\]', content):
            related_sources.add(m.group(1))

    # 3. Check which Sources are orphaned (only linked from the session being removed)
    all_research_notes = set()
    if research_dir.exists():
        all_research_notes = {f for f in research_dir.glob("*.md") if f not in matched_research}

    # For each related source, check if any OTHER research note links to it
    orphaned_sources = set()
    for src_slug in related_sources:
        linked_elsewhere = False
        for other_research in all_research_notes:
            content = other_research.read_text(errors='replace')
            if f"Sources/{src_slug}" in content:
                linked_elsewhere = True
                break
        if not linked_elsewhere:
            orphaned_sources.add(src_slug)

    # 4. Collect authors that will be orphaned
    orphaned_authors = set()
    sources_dir = VAULT_DIR / "Sources"
    for src_slug in orphaned_sources:
        src_path = sources_dir / f"{src_slug}.md"
        if src_path.exists():
            content = src_path.read_text(errors='replace')
            for m in re.finditer(r'\[\[Authors/([^\]|]+?)(?:\|[^\]]+)?\]\]', content):
                orphaned_authors.add(m.group(1))

    # Check if authors are referenced by non-orphaned sources
    surviving_sources = related_sources - orphaned_sources
    all_source_files = set()
    if sources_dir.exists():
        all_source_files = {f for f in sources_dir.glob("*.md")
                           if f.stem not in orphaned_sources}

    truly_orphaned_authors = set()
    for author_slug in orphaned_authors:
        linked_elsewhere = False
        for src_file in all_source_files:
            content = src_file.read_text(errors='replace')
            if f"Authors/{author_slug}" in content:
                linked_elsewhere = True
                break
        if not linked_elsewhere:
            truly_orphaned_authors.add(author_slug)

    # 5. Find on-disk .research/session-* directories referenced by the matched notes
    disk_sessions = []
    session_dir_refs = set()
    for f in matched_research:
        content = f.read_text(errors='replace')
        # Look for session dir path in note content
        for m in re.finditer(r'`([^`]*\.research/session-[^`]+)`', content):
            session_dir_refs.add(m.group(1))

    for ref in session_dir_refs:
        p = Path(ref)
        if p.exists() and p.is_dir():
            disk_sessions.append(p)

    # Summary
    print(f"\nWill remove:")
    print(f"  {len(matched_research)} research note(s)")
    print(f"  {len(orphaned_sources)} orphaned source(s)")
    print(f"  {len(truly_orphaned_authors)} orphaned author(s)")
    print(f"  {len(disk_sessions)} on-disk session dir(s)")

    if dry_run:
        print("\n[DRY RUN] No files deleted.")
        if orphaned_sources:
            print("\nOrphaned sources:")
            for s in sorted(orphaned_sources):
                print(f"    Sources/{s}.md")
        if truly_orphaned_authors:
            print("\nOrphaned authors:")
            for a in sorted(truly_orphaned_authors):
                print(f"    Authors/{a}.md")
        if disk_sessions:
            print("\nOn-disk sessions:")
            for d in disk_sessions:
                print(f"    {d}")
        return

    # Execute removal
    for f in matched_research:
        f.unlink()
        removed_files.append(str(f))
        print(f"  Deleted: {f.relative_to(VAULT_DIR)}")

    for src_slug in orphaned_sources:
        src_path = sources_dir / f"{src_slug}.md"
        if src_path.exists():
            src_path.unlink()
            removed_files.append(str(src_path))
            print(f"  Deleted: Sources/{src_slug}.md")

    authors_dir = VAULT_DIR / "Authors"
    for author_slug in truly_orphaned_authors:
        author_path = authors_dir / f"{author_slug}.md"
        if author_path.exists():
            author_path.unlink()
            removed_files.append(str(author_path))
            print(f"  Deleted: Authors/{author_slug}.md")

    # Remove on-disk session directories
    import shutil
    for session_dir in disk_sessions:
        shutil.rmtree(session_dir)
        removed_files.append(str(session_dir))
        print(f"  Deleted: {session_dir}")

    print(f"\nRemoved {len(removed_files)} items total.")


def clean_orphans(dry_run: bool = False):
    """Remove Sources/Authors/Content notes that aren't linked from any Research note."""
    research_dir = VAULT_DIR / "Research"

    # Collect all slugs referenced from Research notes
    referenced_sources = set()
    referenced_authors = set()
    referenced_papers = set()

    if research_dir.exists():
        for f in research_dir.glob("*.md"):
            content = f.read_text(errors='replace')
            for m in re.finditer(r'\[\[Sources/([^\]|]+?)(?:\|[^\]]+)?\]\]', content):
                referenced_sources.add(m.group(1))
            for m in re.finditer(r'\[\[Content/([^\]|]+?)(?:\|[^\]]+)?\]\]', content):
                referenced_papers.add(m.group(1))

    # Sources can also reference authors
    sources_dir = VAULT_DIR / "Sources"
    if sources_dir.exists():
        for f in sources_dir.glob("*.md"):
            if f.stem in referenced_sources:
                content = f.read_text(errors='replace')
                for m in re.finditer(r'\[\[Authors/([^\]|]+?)(?:\|[^\]]+)?\]\]', content):
                    referenced_authors.add(m.group(1))

    orphans = []

    for folder, referenced in [("Sources", referenced_sources),
                                ("Authors", referenced_authors),
                                ("Content", referenced_papers)]:
        folder_path = VAULT_DIR / folder
        if not folder_path.exists():
            continue
        for f in folder_path.glob("*.md"):
            if f.name.startswith("_"):
                continue
            if f.stem not in referenced:
                orphans.append(f)

    if not orphans:
        print("No orphaned notes found.")
        return

    print(f"Found {len(orphans)} orphaned note(s):")
    for f in orphans:
        print(f"  {f.relative_to(VAULT_DIR)}")

    if dry_run:
        print("\n[DRY RUN] No files deleted.")
        return

    for f in orphans:
        f.unlink()
        print(f"  Deleted: {f.relative_to(VAULT_DIR)}")

    print(f"\nRemoved {len(orphans)} orphaned notes.")


def rebuild():
    """Wipe all research vault notes and regenerate from disk."""
    print("Cleaning research vault folders...")
    for folder in RESEARCH_FOLDERS:
        folder_path = VAULT_DIR / folder
        if folder_path.exists():
            count = 0
            for f in folder_path.glob("*.md"):
                if f.name.startswith("_"):
                    continue
                f.unlink()
                count += 1
            print(f"  Deleted {count} notes from {folder}/")

    print("\nRegenerating...")
    os.system(f"python3 {VAULT_GEN_DIR / 'research_vault.py'}")


def main():
    parser = argparse.ArgumentParser(description="Clean up research vault artifacts")
    parser.add_argument("--list", action="store_true", help="List all research sessions")
    parser.add_argument("--remove", action="store_true", help="Pick research sessions to remove")
    parser.add_argument("--orphans", action="store_true", help="Remove orphaned Sources/Authors/Content")
    parser.add_argument("--rebuild", action="store_true", help="Wipe and regenerate all research notes")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be deleted without deleting")
    args = parser.parse_args()

    if args.list:
        list_sessions()
    elif args.remove:
        remove_session_interactive(dry_run=args.dry_run)
    elif args.orphans:
        clean_orphans(dry_run=args.dry_run)
    elif args.rebuild:
        rebuild()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
