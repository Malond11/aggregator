#!/usr/bin/env python3
"""
Test Output Inspector

Quick utility to inspect ATA test output files.
Shows latest results, validates JSON, and displays key metrics.

Usage:
    python tests/inspect_output.py                    # Show latest test summary
    python tests/inspect_output.py --feature crashes  # Show latest crashes result
    python tests/inspect_output.py --all              # Show all recent outputs
    python tests/inspect_output.py --errors           # Show recent errors
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any


# Colors for terminal output
class Colors:
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BLUE = "\033[94m"
    BOLD = "\033[1m"
    END = "\033[0m"


def print_header(text: str):
    """Print colored header."""
    print(f"\n{Colors.BOLD}{Colors.BLUE}{'=' * 80}{Colors.END}")
    print(f"{Colors.BOLD}{Colors.BLUE}{text}{Colors.END}")
    print(f"{Colors.BOLD}{Colors.BLUE}{'=' * 80}{Colors.END}\n")


def print_success(text: str):
    """Print success message."""
    print(f"{Colors.GREEN}✓ {text}{Colors.END}")


def print_warning(text: str):
    """Print warning message."""
    print(f"{Colors.YELLOW}⚠ {text}{Colors.END}")


def print_error(text: str):
    """Print error message."""
    print(f"{Colors.RED}✗ {text}{Colors.END}")


def get_output_dir() -> Path:
    """Get the output directory path."""
    return Path(__file__).parent / "output"


def get_latest_files(pattern: str = "*.json", limit: int = 10) -> List[Path]:
    """Get latest files matching pattern."""
    output_dir = get_output_dir()
    if not output_dir.exists():
        return []

    files = sorted(
        output_dir.glob(pattern), key=lambda f: f.stat().st_mtime, reverse=True
    )
    return files[:limit]


def format_timestamp(filepath: Path) -> str:
    """Format file modification time."""
    mtime = filepath.stat().st_mtime
    dt = datetime.fromtimestamp(mtime)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def inspect_test_summary(filepath: Path):
    """Inspect test summary file."""
    print_header(f"Test Summary: {filepath.name}")

    try:
        with open(filepath) as f:
            data = json.load(f)

        if not isinstance(data, list):
            print_error("Invalid summary format - expected list of test results")
            return

        # Count statuses
        statuses = {}
        for result in data:
            status = result.get("status", "UNKNOWN")
            statuses[status] = statuses.get(status, 0) + 1

        # Display summary
        print(f"File: {filepath}")
        print(f"Modified: {format_timestamp(filepath)}")
        print(f"Total Tests: {len(data)}\n")

        print("Status Breakdown:")
        for status, count in sorted(statuses.items()):
            icon = (
                "✓"
                if status in ["PASSED", "COMPLETED"]
                else "⊘"
                if status in ["EARLY_EXIT", "SKIPPED"]
                else "✗"
            )
            color = (
                Colors.GREEN
                if status in ["PASSED", "COMPLETED"]
                else Colors.YELLOW
                if status in ["EARLY_EXIT", "SKIPPED"]
                else Colors.RED
            )
            print(f"  {color}{icon} {status}: {count}{Colors.END}")

        # Show details for each test
        print("\nTest Details:")
        for result in data:
            feature = result.get("feature", "unknown")
            status = result.get("status", "UNKNOWN")

            if status == "PASSED":
                validation = result.get("validation", {})
                total = validation.get("total_parameters_checked", 0)
                mismatches = len(validation.get("mismatches", []))
                print_success(f"{feature}: {total} parameters, {mismatches} mismatches")
            elif status == "EARLY_EXIT":
                reason = result.get("early_exit_reason", "Unknown")
                print_warning(f"{feature}: {reason}")
            elif status in ["FAILED", "ERROR"]:
                errors = result.get("errors", [])
                error_msg = errors[0] if errors else "Unknown error"
                print_error(f"{feature}: {error_msg}")
            else:
                print(f"  • {feature}: {status}")

    except json.JSONDecodeError as e:
        print_error(f"Invalid JSON: {e}")
    except Exception as e:
        print_error(f"Error reading file: {e}")


def inspect_feature_result(filepath: Path):
    """Inspect feature result file."""
    print_header(f"Feature Result: {filepath.name}")

    try:
        with open(filepath) as f:
            data = json.load(f)

        if not isinstance(data, list):
            data = [data]

        print(f"File: {filepath}")
        print(f"Modified: {format_timestamp(filepath)}")
        print(f"Results: {len(data)}\n")

        if not data:
            print_warning("No results in file")
            return

        # Inspect first result
        result = data[0]

        print("Result Structure:")
        print(f"  • Run ID: {result.get('run_id', 'N/A')}")
        print(f"  • Feature: {result.get('feature', 'N/A')}")
        print(f"  • Decision: {result.get('decision', 'N/A')}")

        attributes = result.get("attributes", {})
        print(f"\n  Attributes:")
        for key, value in attributes.items():
            print(f"    - {key}: {value}")

        parameters = result.get("parameters", {})
        if isinstance(parameters, dict):
            param_count = len(parameters)
            print(f"\n  Parameters: {param_count}")
            if param_count > 0:
                # Show first few parameters
                for i, (key, value) in enumerate(list(parameters.items())[:3]):
                    print(f"    - {key}: {type(value).__name__}")
                if param_count > 3:
                    print(f"    ... and {param_count - 3} more")

        metadata = result.get("metadata", {})
        if metadata:
            print(f"\n  Metadata:")
            for key, value in list(metadata.items())[:5]:
                if isinstance(value, (int, float, str, bool)):
                    print(f"    - {key}: {value}")

        print_success(f"\nResult validated and loaded successfully")

    except json.JSONDecodeError as e:
        print_error(f"Invalid JSON: {e}")
    except Exception as e:
        print_error(f"Error reading file: {e}")


def inspect_error_file(filepath: Path):
    """Inspect error file."""
    print_header(f"Error File: {filepath.name}")

    try:
        with open(filepath) as f:
            data = json.load(f)

        print(f"File: {filepath}")
        print(f"Modified: {format_timestamp(filepath)}\n")

        print(f"Feature: {data.get('feature', 'N/A')}")
        print(f"Compare Date: {data.get('compare_date', 'N/A')}")
        print(f"Status Code: {data.get('status_code', 'N/A')}")

        if "exception_type" in data:
            print(f"\nException Type: {data['exception_type']}")
            print(f"Exception Message: {data.get('exception_message', 'N/A')}")

            traceback = data.get("traceback", "")
            if traceback:
                lines = traceback.split("\n")
                print(f"\nLast 5 Traceback Lines:")
                for line in lines[-5:]:
                    if line.strip():
                        print(f"  {line}")
        else:
            error = data.get("error", "Unknown error")
            print(f"\nError: {error}")

    except json.JSONDecodeError as e:
        print_error(f"Invalid JSON: {e}")
    except Exception as e:
        print_error(f"Error reading file: {e}")


def list_all_outputs():
    """List all output files."""
    print_header("All Output Files")

    output_dir = get_output_dir()
    if not output_dir.exists():
        print_warning("Output directory does not exist")
        return

    files = get_latest_files(limit=20)
    if not files:
        print_warning("No output files found")
        return

    print(f"Showing latest {len(files)} files:\n")

    for filepath in files:
        size = filepath.stat().st_size
        timestamp = format_timestamp(filepath)

        # Determine file type
        if filepath.name.startswith("ERROR_"):
            icon = "✗"
            color = Colors.RED
        elif filepath.name.startswith("EXCEPTION_"):
            icon = "⚠"
            color = Colors.YELLOW
        elif filepath.name.startswith("test_summary_"):
            icon = "📊"
            color = Colors.BLUE
        else:
            icon = "✓"
            color = Colors.GREEN

        print(f"{color}{icon} {filepath.name}{Colors.END}")
        print(f"   {timestamp} | {size:,} bytes\n")


def show_latest_summary():
    """Show latest test summary."""
    files = get_latest_files("test_summary_*.json", limit=1)
    if not files:
        print_warning("No test summary files found")
        return

    inspect_test_summary(files[0])


def show_latest_feature(feature: str):
    """Show latest result for specific feature."""
    files = get_latest_files(f"{feature}_*.json", limit=1)
    if not files:
        print_warning(f"No output files found for feature: {feature}")
        return

    filepath = files[0]
    if filepath.name.startswith("ERROR_"):
        inspect_error_file(filepath)
    elif filepath.name.startswith("EXCEPTION_"):
        inspect_error_file(filepath)
    else:
        inspect_feature_result(filepath)


def show_errors():
    """Show recent error and exception files."""
    print_header("Recent Errors and Exceptions")

    error_files = get_latest_files("ERROR_*.json", limit=5)
    exception_files = get_latest_files("EXCEPTION_*.json", limit=5)

    all_errors = sorted(
        error_files + exception_files, key=lambda f: f.stat().st_mtime, reverse=True
    )[:10]

    if not all_errors:
        print_success("No recent errors found!")
        return

    for filepath in all_errors:
        inspect_error_file(filepath)


def main():
    """Main entry point."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Inspect ATA test output files",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--feature", help="Show latest result for specific feature")
    parser.add_argument("--all", action="store_true", help="List all output files")
    parser.add_argument(
        "--errors", action="store_true", help="Show recent errors and exceptions"
    )
    parser.add_argument(
        "--summary", action="store_true", help="Show latest test summary (default)"
    )

    args = parser.parse_args()

    # Check if output directory exists
    output_dir = get_output_dir()
    if not output_dir.exists():
        print_error(f"Output directory does not exist: {output_dir}")
        print(f"\nRun tests first:")
        print(f"  python tests/test_runner.py --feature <feature> --date <date>")
        sys.exit(1)

    # Route to appropriate function
    if args.all:
        list_all_outputs()
    elif args.errors:
        show_errors()
    elif args.feature:
        show_latest_feature(args.feature)
    else:
        # Default: show latest summary
        show_latest_summary()


if __name__ == "__main__":
    main()
