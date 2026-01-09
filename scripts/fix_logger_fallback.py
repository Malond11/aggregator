#!/usr/bin/env python3
"""
Fix logger fallback pattern across all ATA business logic files.

Transforms:
    self.logger = logger or logging.getLogger(__name__)
To:
    self.logger = logger or powertools_logger

And ensures proper import:
    from src.utils.logger import logger as powertools_logger
"""

import re
import sys
from pathlib import Path


def fix_file(filepath: Path, dry_run: bool = False) -> bool:
    """Fix logger fallback pattern in a single file."""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    original_content = content
    changes_made = []

    # Check if file uses logging.getLogger(__name__)
    if 'logging.getLogger(__name__)' not in content:
        return False

    # Step 1: Ensure PowerTools import exists
    powertools_import = 'from src.utils.logger import logger as powertools_logger'
    has_powertools_import = 'from src.utils.logger import' in content

    if not has_powertools_import:
        # Find where to insert import (after other imports)
        # Look for last 'import' or 'from' line before class definition
        lines = content.split('\n')
        insert_idx = 0
        for i, line in enumerate(lines):
            if line.startswith('import ') or line.startswith('from '):
                insert_idx = i + 1
            if line.startswith('class '):
                break

        # Insert the import
        lines.insert(insert_idx, powertools_import)
        content = '\n'.join(lines)
        changes_made.append(f"Added import: {powertools_import}")
    else:
        # Check if 'logger as powertools_logger' is in the import
        if 'logger as powertools_logger' not in content:
            # Update existing import to include alias
            content = re.sub(
                r'from src\.utils\.logger import ([^;\n]+)',
                lambda m: f'from src.utils.logger import logger as powertools_logger, {m.group(1).replace("logger,", "").replace("logger", "").strip(", ")}'
                    if 'log_operation' in m.group(1)
                    else f'from src.utils.logger import logger as powertools_logger',
                content
            )
            changes_made.append("Updated import to include 'logger as powertools_logger'")

    # Step 2: Replace logging.getLogger(__name__) with powertools_logger
    content = re.sub(
        r'logging\.getLogger\(__name__\)',
        'powertools_logger',
        content
    )
    changes_made.append("Replaced logging.getLogger(__name__) with powertools_logger")

    # Step 3: Remove 'import logging' if no longer needed
    if 'logging.' not in content.replace('powertools_logger', ''):
        content = re.sub(r'^import logging\n', '', content, flags=re.MULTILINE)
        changes_made.append("Removed unused 'import logging'")

    # Check if changes were made
    if content == original_content:
        return False

    if dry_run:
        print(f"\n{'='*60}")
        print(f"File: {filepath}")
        print(f"Changes: {', '.join(changes_made)}")
    else:
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)
        print(f"Fixed: {filepath} ({', '.join(changes_made)})")

    return True


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Fix logger fallback pattern')
    parser.add_argument('--dry-run', action='store_true', help='Show changes without applying')
    parser.add_argument('--path', default='shared/ATA/business_logic', help='Path to scan')
    args = parser.parse_args()

    base_path = Path(args.path)
    if not base_path.exists():
        print(f"Error: Path {base_path} does not exist")
        sys.exit(1)

    # Find all Python files with the wrong pattern
    files_to_fix = []
    for py_file in base_path.rglob('*.py'):
        if '__pycache__' in str(py_file):
            continue
        with open(py_file, 'r', encoding='utf-8') as f:
            if 'logging.getLogger(__name__)' in f.read():
                files_to_fix.append(py_file)

    print(f"Found {len(files_to_fix)} files with logging.getLogger(__name__)")

    fixed_count = 0
    for filepath in sorted(files_to_fix):
        if fix_file(filepath, dry_run=args.dry_run):
            fixed_count += 1

    print(f"\n{'Would fix' if args.dry_run else 'Fixed'} {fixed_count} files")


if __name__ == '__main__':
    main()
