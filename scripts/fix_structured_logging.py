#!/usr/bin/env python3
"""
Fix structured logging issues in ATA codebase.

This script:
1. Adds PowerTools import where missing
2. Adds powertools_logger fallback in __init__ methods
3. Converts simple logger calls to structured logging with extra={}
"""

import os
import re
import sys
from pathlib import Path


def fix_file(filepath: Path, dry_run: bool = False) -> dict:
    """Fix a single file for structured logging compliance."""

    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    original = content
    changes = []

    # 1. Check if PowerTools import is missing
    has_powertools = 'from src.utils.logger import' in content
    has_logging_import = 'import logging' in content

    if not has_powertools:
        # Find the right place to insert the import
        # Look for existing imports section
        import_patterns = [
            (r'(from typing import.*?\n)', r'\1from src.utils.logger import logger as powertools_logger\n'),
            (r'(import pandas.*?\n)', r'\1from src.utils.logger import logger as powertools_logger\n'),
            (r'(import numpy.*?\n)', r'\1from src.utils.logger import logger as powertools_logger\n'),
            (r'(from shared\.ATA\..*?\n)', r'from src.utils.logger import logger as powertools_logger\n\1'),
        ]

        inserted = False
        for pattern, replacement in import_patterns:
            if re.search(pattern, content):
                # Insert after the first matching import
                match = re.search(pattern, content)
                if match:
                    insert_pos = match.end()
                    content = content[:insert_pos] + 'from src.utils.logger import logger as powertools_logger\n' + content[insert_pos:]
                    changes.append('Added PowerTools import')
                    inserted = True
                    break

        if not inserted:
            # Insert at the top after docstring
            docstring_match = re.search(r'^("""[\s\S]*?"""\n+|\'\'\'[\s\S]*?\'\'\'\n+)', content)
            if docstring_match:
                insert_pos = docstring_match.end()
                content = content[:insert_pos] + '\nfrom src.utils.logger import logger as powertools_logger\n' + content[insert_pos:]
                changes.append('Added PowerTools import after docstring')
            else:
                # Insert at top
                content = 'from src.utils.logger import logger as powertools_logger\n' + content
                changes.append('Added PowerTools import at top')

    # 2. Fix logger fallback patterns
    # Pattern: self.logger = logger (without fallback)
    fallback_pattern = r'self\.logger\s*=\s*logger(?!\s+or)'
    if re.search(fallback_pattern, content):
        content = re.sub(
            fallback_pattern,
            'self.logger = logger or powertools_logger',
            content
        )
        changes.append('Added powertools_logger fallback')

    # Pattern: if logger: self.logger = logger
    if_logger_pattern = r'if\s+logger\s*:\s*\n\s+self\.logger\s*=\s*logger'
    if re.search(if_logger_pattern, content):
        content = re.sub(
            if_logger_pattern,
            'self.logger = logger or powertools_logger',
            content
        )
        changes.append('Simplified conditional logger assignment')

    # 3. Convert simple logger calls to structured logging
    # This adds extra={} to logger calls that don't have it
    # Pattern: self.logger.info("message") -> self.logger.info("message", extra={})
    # But skip if already has extra= or if it's a complex call

    simple_log_patterns = [
        # self.logger.info(f"message {var}")
        (r'self\.logger\.(info|debug|warning|error)\(([^,\)]+)\)(\s*$|\s*\n)',
         r'self.logger.\1(\2, extra={})\3'),
        # self.logger.info("message")
        (r'self\.logger\.(info|debug|warning|error)\(("[^"]+"|\'[^\']+\')\)(\s*$|\s*\n)',
         r'self.logger.\1(\2, extra={})\3'),
    ]

    for pattern, replacement in simple_log_patterns:
        if re.search(pattern, content, re.MULTILINE):
            # Count matches before
            matches_before = len(re.findall(pattern, content, re.MULTILINE))
            content = re.sub(pattern, replacement, content, flags=re.MULTILINE)
            if matches_before > 0:
                changes.append(f'Added extra={{}} to {matches_before} logger calls')

    # Don't double-add extra={}
    content = re.sub(r', extra=\{\}\s*, extra=\{\}', ', extra={}', content)

    if content != original:
        if not dry_run:
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)
        return {'file': str(filepath), 'changes': changes, 'modified': True}

    return {'file': str(filepath), 'changes': [], 'modified': False}


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Fix structured logging in ATA files')
    parser.add_argument('--path', required=True, help='Path to scan')
    parser.add_argument('--dry-run', action='store_true', help='Show what would change without modifying')
    args = parser.parse_args()

    path = Path(args.path)

    if path.is_file():
        files = [path]
    else:
        files = list(path.rglob('*.py'))

    modified_count = 0
    for filepath in files:
        # Skip __pycache__ and test files
        if '__pycache__' in str(filepath) or 'test_' in filepath.name:
            continue

        result = fix_file(filepath, dry_run=args.dry_run)
        if result['modified']:
            modified_count += 1
            action = "Would fix" if args.dry_run else "Fixed"
            print(f"{action}: {result['file']}")
            for change in result['changes']:
                print(f"  - {change}")

    print(f"\n{'Would modify' if args.dry_run else 'Modified'} {modified_count} files")


if __name__ == '__main__':
    main()
