#!/usr/bin/env python3
"""
Elasticsearch Mapping Generator - Auto-generate ES mapping from OTEL attribute registry.

This script reads the YAML attribute registry and generates an Elasticsearch
index mapping template compatible with Logz.io.

Usage:
    # Run as module
    python -m shared.ATA.observability.es_mapping_generator

    # With custom output path
    python -m shared.ATA.observability.es_mapping_generator --output /path/to/mapping.json

    # With specific target (log, marker, or both)
    python -m shared.ATA.observability.es_mapping_generator --target marker

    # Show statistics only (don't write file)
    python -m shared.ATA.observability.es_mapping_generator --dry-run

When the YAML registry changes, this script should be re-run to sync the ES mapping.
GitHub Actions workflow sync_otel_config.yml automates this on push to main.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict


def generate_mapping(target: str = "both") -> Dict[str, Any]:
    """
    Generate Elasticsearch mapping from the attribute registry.

    Args:
        target: Which target to generate ("log", "marker", or "both")

    Returns:
        Dictionary with Elasticsearch mapping template
    """
    try:
        from shared.ATA.observability.otel_attribute_registry import get_attribute_registry
    except ImportError as e:
        print(f"Error: Could not import attribute registry: {e}")
        sys.exit(1)

    registry = get_attribute_registry()
    return registry.generate_es_mapping(target=target)


def load_existing_mapping(path: Path) -> Dict[str, Any]:
    """Load existing mapping file for comparison."""
    if not path.exists():
        return {}

    try:
        with open(path, 'r') as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def compare_mappings(existing: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """
    Compare existing and new mappings to identify changes.

    Returns:
        Dictionary with added, removed, and changed fields
    """
    if not existing:
        return {"added": list(new.get("template", {}).get("mappings", {}).get("properties", {}).keys()),
                "removed": [],
                "changed": []}

    existing_props = existing.get("template", {}).get("mappings", {}).get("properties", {})
    new_props = new.get("template", {}).get("mappings", {}).get("properties", {})

    existing_keys = set(existing_props.keys())
    new_keys = set(new_props.keys())

    added = new_keys - existing_keys
    removed = existing_keys - new_keys
    changed = []

    for key in existing_keys & new_keys:
        if existing_props[key] != new_props[key]:
            changed.append({
                "field": key,
                "old": existing_props[key],
                "new": new_props[key]
            })

    return {"added": sorted(added), "removed": sorted(removed), "changed": changed}


def print_statistics(mapping: Dict[str, Any], target: str) -> None:
    """Print statistics about the generated mapping."""
    properties = mapping.get("template", {}).get("mappings", {}).get("properties", {})

    # Count by field type
    type_counts = {}
    for field_def in properties.values():
        field_type = field_def.get("type", "unknown")
        type_counts[field_type] = type_counts.get(field_type, 0) + 1

    # Count Attributes.* fields
    attr_fields = [k for k in properties.keys() if k.startswith("Attributes.")]
    standard_fields = [k for k in properties.keys() if not k.startswith("Attributes.")]

    print("\n" + "=" * 70)
    print("ELASTICSEARCH MAPPING GENERATOR")
    print("=" * 70)
    print(f"\nTarget: {target.upper()}")
    print(f"Total fields: {len(properties)}")
    print(f"  - Attributes.* fields: {len(attr_fields)}")
    print(f"  - Standard fields: {len(standard_fields)}")
    print("\nField types:")
    for field_type, count in sorted(type_counts.items()):
        print(f"  - {field_type}: {count}")
    print()


def write_mapping(mapping: Dict[str, Any], output_path: Path) -> bool:
    """
    Write mapping to file with proper formatting.

    Args:
        mapping: Mapping dictionary
        output_path: Output file path

    Returns:
        True if successful, False otherwise
    """
    try:
        # Ensure parent directory exists
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, 'w') as f:
            json.dump(mapping, f, indent=2)

        print(f"✅ Mapping written to: {output_path}")
        return True

    except IOError as e:
        print(f"❌ Error writing file: {e}")
        return False


def main():
    """Main entry point for CLI."""
    parser = argparse.ArgumentParser(
        description="Generate Elasticsearch mapping from OTEL attribute registry"
    )
    parser.add_argument(
        "--output", "-o",
        type=str,
        default="observability/logz-oaas-release-hound-app-mappings.component",
        help="Output file path (default: observability/logz-oaas-release-hound-app-mappings.component)"
    )
    parser.add_argument(
        "--target", "-t",
        type=str,
        choices=["log", "marker", "both"],
        default="both",
        help="Which target to generate mapping for (default: both)"
    )
    parser.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="Show statistics without writing file"
    )
    parser.add_argument(
        "--compare", "-c",
        action="store_true",
        help="Compare with existing mapping and show changes"
    )
    parser.add_argument(
        "--quiet", "-q",
        action="store_true",
        help="Only print errors and final output path"
    )

    args = parser.parse_args()

    # Generate mapping
    try:
        mapping = generate_mapping(target=args.target)
    except Exception as e:
        print(f"Error generating mapping: {e}", file=sys.stderr)
        sys.exit(1)

    if not args.quiet:
        print_statistics(mapping, args.target)

    # Compare with existing if requested
    if args.compare:
        output_path = Path(args.output)
        existing = load_existing_mapping(output_path)
        if existing:
            diff = compare_mappings(existing, mapping)
            if not args.quiet:
                print("Changes detected:")
                if diff["added"]:
                    print(f"  Added fields: {len(diff['added'])}")
                    for field in diff["added"][:10]:
                        print(f"    + {field}")
                    if len(diff["added"]) > 10:
                        print(f"    ... and {len(diff['added']) - 10} more")
                if diff["removed"]:
                    print(f"  Removed fields: {len(diff['removed'])}")
                    for field in diff["removed"]:
                        print(f"    - {field}")
                if diff["changed"]:
                    print(f"  Changed fields: {len(diff['changed'])}")
                    for change in diff["changed"][:5]:
                        print(f"    ~ {change['field']}")
                    if len(diff["changed"]) > 5:
                        print(f"    ... and {len(diff['changed']) - 5} more")
                if not any([diff["added"], diff["removed"], diff["changed"]]):
                    print("  No changes - mapping is up to date")
                print()

    # Write file unless dry-run
    if not args.dry_run:
        output_path = Path(args.output)
        success = write_mapping(mapping, output_path)
        if not success:
            sys.exit(1)
    elif args.quiet:
        # Dry run with quiet - just output JSON to stdout
        print(json.dumps(mapping, indent=2))


def _run_with_output_path(output_path: str) -> Dict[str, Any]:
    """
    Helper function for programmatic usage.

    Args:
        output_path: Path to write the mapping file

    Returns:
        The generated mapping dictionary
    """
    mapping = generate_mapping(target="both")
    write_mapping(mapping, Path(output_path))
    return mapping


if __name__ == "__main__":
    main()
