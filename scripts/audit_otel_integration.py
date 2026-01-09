#!/usr/bin/env python3
"""
OTEL Integration Auditor for ATA Business Logic Features

Audits all features in shared/ATA/business_logic/ and coordinators in
shared/ATA/orchestration/coordinators/ for OTEL integration compliance:
- PowerTools logger import patterns
- Structured logging with extra={} attributes
- ES-mapped attribute coverage

Generates a compliance report comparing emitted attributes against the ES mapping file.

Usage:
    # Run with defaults
    python scripts/audit_otel_integration.py

    # Custom output paths
    python scripts/audit_otel_integration.py \
        --output reports/otel_audit.json \
        --summary reports/otel_audit.md

    # Dry run (print summary to stdout, no files)
    python scripts/audit_otel_integration.py --dry-run

    # Verbose mode
    python scripts/audit_otel_integration.py --verbose
"""

import argparse
import ast
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass
class FileAuditResult:
    """Audit results for a single Python file."""
    filepath: str
    powertools_import: bool = False
    wrong_fallback: bool = False
    structured_logging: bool = False
    emitted_attributes: Set[str] = field(default_factory=set)
    issues: List[str] = field(default_factory=list)
    log_operation_calls: int = 0
    logger_calls_with_extra: int = 0
    is_delegation: bool = False  # Minimal file that delegates to base class
    line_count: int = 0  # Number of non-empty code lines


@dataclass
class FeatureAuditResult:
    """Audit results for a feature directory."""
    feature_name: str
    score: int = 0
    status: str = "unknown"  # passing, warning, critical
    files: Dict[str, FileAuditResult] = field(default_factory=dict)
    all_emitted_attributes: Set[str] = field(default_factory=set)


class ESMappingParser:
    """Parse ES mapping JSON to extract Attributes.* fields."""

    def __init__(self, mapping_path: str):
        self.mapping_path = Path(mapping_path)
        self.attributes: Dict[str, str] = {}  # field_name -> type

    def parse(self) -> Dict[str, str]:
        """Parse the ES mapping file and extract Attributes.* fields."""
        if not self.mapping_path.exists():
            raise FileNotFoundError(f"ES mapping file not found: {self.mapping_path}")

        with open(self.mapping_path, 'r') as f:
            mapping = json.load(f)

        properties = mapping.get("template", {}).get("mappings", {}).get("properties", {})

        for field_name, field_def in properties.items():
            if field_name.startswith("Attributes."):
                # Extract the attribute name without "Attributes." prefix
                attr_name = field_name[len("Attributes."):]
                field_type = field_def.get("type", "unknown")
                self.attributes[attr_name] = field_type

        return self.attributes

    def get_attribute_names(self) -> Set[str]:
        """Get set of attribute names (without Attributes. prefix)."""
        return set(self.attributes.keys())


class LoggingPatternVisitor(ast.NodeVisitor):
    """AST visitor to detect logging patterns in Python code."""

    def __init__(self):
        self.powertools_import = False
        self.wrong_fallback = False
        self.structured_logging = False
        self.emitted_attributes: Set[str] = set()
        self.issues: List[str] = []
        self.log_operation_calls = 0
        self.logger_calls_with_extra = 0

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Check for import statements."""
        if node.module == "src.utils.logger":
            # Check if logger or log_operation is imported
            for alias in node.names:
                if alias.name in ("logger", "log_operation"):
                    self.powertools_import = True
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        """Check for 'import logging' statements."""
        for alias in node.names:
            if alias.name == "logging":
                # Note: This alone isn't wrong, need to check usage
                pass
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        """Check for logging calls and patterns."""
        # Check for logging.getLogger(__name__) pattern
        if self._is_getlogger_call(node):
            self.wrong_fallback = True
            self.issues.append(f"Uses logging.getLogger(__name__) at line {node.lineno}")

        # Check for log_operation() calls
        if self._is_log_operation_call(node):
            self.log_operation_calls += 1
            self.structured_logging = True
            self._extract_log_operation_attributes(node)

        # Check for logger.info/warning/error/debug calls with extra={}
        if self._is_logger_call_with_extra(node):
            self.logger_calls_with_extra += 1
            self.structured_logging = True
            self._extract_extra_attributes(node)

        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        """Check for self.logger = logger or logging.getLogger(__name__)."""
        for target in node.targets:
            if isinstance(target, ast.Attribute) and target.attr == "logger":
                # Check if it's self.logger = logger or ... or logging.getLogger(__name__)
                if isinstance(node.value, ast.BoolOp) and isinstance(node.value.op, ast.Or):
                    for value in node.value.values:
                        if self._is_getlogger_call(value):
                            self.wrong_fallback = True
                            self.issues.append(
                                f"Logger fallback uses logging.getLogger(__name__) at line {node.lineno}"
                            )
        self.generic_visit(node)

    def _is_getlogger_call(self, node: ast.AST) -> bool:
        """Check if node is logging.getLogger(__name__) call."""
        if not isinstance(node, ast.Call):
            return False

        # Check for logging.getLogger
        if isinstance(node.func, ast.Attribute):
            if (isinstance(node.func.value, ast.Name) and
                node.func.value.id == "logging" and
                node.func.attr == "getLogger"):
                return True

        return False

    def _is_log_operation_call(self, node: ast.Call) -> bool:
        """Check if node is a log_operation() call."""
        if isinstance(node.func, ast.Name) and node.func.id == "log_operation":
            return True
        return False

    def _is_logger_call_with_extra(self, node: ast.Call) -> bool:
        """Check if node is a logger.info/error/etc call with extra={}."""
        if not isinstance(node.func, ast.Attribute):
            return False

        if node.func.attr not in ("info", "warning", "error", "debug", "critical"):
            return False

        # Check if there's an extra= keyword argument
        for keyword in node.keywords:
            if keyword.arg == "extra":
                return True

        return False

    def _extract_extra_attributes(self, node: ast.Call) -> None:
        """Extract attribute names from extra={} dict."""
        for keyword in node.keywords:
            if keyword.arg == "extra" and isinstance(keyword.value, ast.Dict):
                for key in keyword.value.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        self.emitted_attributes.add(key.value)

    def _extract_log_operation_attributes(self, node: ast.Call) -> None:
        """Extract attribute names from log_operation() details parameter."""
        for keyword in node.keywords:
            if keyword.arg == "details" and isinstance(keyword.value, ast.Dict):
                for key in keyword.value.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        self.emitted_attributes.add(key.value)
            # Also capture other keyword args as potential attributes
            elif keyword.arg and keyword.arg not in ("details", "status", "level"):
                self.emitted_attributes.add(keyword.arg)


class FeatureFileScanner:
    """Scan Python files in a feature directory for logging patterns."""

    # Core business logic files that need OTEL compliance
    # Note: hierarchical_reconstructor.py is excluded - it's a data transformation
    # utility that doesn't need OTEL metrics injection
    BUSINESS_LOGIC_FILES = [
        "metrics_calculator.py",
        "decision_engine.py",
        "data_processor.py",
    ]

    def __init__(self, feature_path: Path, verbose: bool = False):
        self.feature_path = feature_path
        self.feature_name = feature_path.name
        self.verbose = verbose

    def scan(self) -> FeatureAuditResult:
        """Scan all business logic files in the feature directory."""
        result = FeatureAuditResult(feature_name=self.feature_name)

        for filename in self.BUSINESS_LOGIC_FILES:
            filepath = self.feature_path / filename
            if filepath.exists():
                file_result = self._scan_file(filepath)
                result.files[filename] = file_result
                result.all_emitted_attributes.update(file_result.emitted_attributes)

        return result

    def _scan_file(self, filepath: Path) -> FileAuditResult:
        """Scan a single Python file for logging patterns."""
        result = FileAuditResult(filepath=str(filepath))

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                source = f.read()

            tree = ast.parse(source)
            visitor = LoggingPatternVisitor()
            visitor.visit(tree)

            result.powertools_import = visitor.powertools_import
            result.wrong_fallback = visitor.wrong_fallback
            result.structured_logging = visitor.structured_logging
            result.emitted_attributes = visitor.emitted_attributes
            result.issues = visitor.issues
            result.log_operation_calls = visitor.log_operation_calls
            result.logger_calls_with_extra = visitor.logger_calls_with_extra

        except SyntaxError as e:
            result.issues.append(f"Syntax error: {e}")
        except Exception as e:
            result.issues.append(f"Error scanning file: {e}")

        return result


class CoordinatorScanner:
    """Scan coordinator Python files for logging patterns."""

    def __init__(self, coordinators_path: Path, verbose: bool = False):
        self.coordinators_path = coordinators_path
        self.verbose = verbose

    def scan_all(self) -> Dict[str, FeatureAuditResult]:
        """Scan all coordinator files and return results keyed by coordinator name."""
        results = {}

        if not self.coordinators_path.exists():
            return results

        # Scan all *_workflow_coordinator.py files
        for filepath in sorted(self.coordinators_path.glob("*_workflow_coordinator.py")):
            if filepath.name.startswith("__"):
                continue

            # Extract feature name from filename (e.g., crashes_workflow_coordinator.py -> crashes_coordinator)
            coordinator_name = filepath.stem.replace("_workflow_coordinator", "_coordinator")

            if self.verbose:
                print(f"Scanning coordinator: {filepath.name}")

            file_result = self._scan_file(filepath)

            # Create a FeatureAuditResult for the coordinator
            result = FeatureAuditResult(feature_name=coordinator_name)
            result.files[filepath.name] = file_result
            result.all_emitted_attributes = file_result.emitted_attributes

            results[coordinator_name] = result

        return results

    def _scan_file(self, filepath: Path) -> FileAuditResult:
        """Scan a single Python file for logging patterns."""
        result = FileAuditResult(filepath=str(filepath))

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                source = f.read()
                lines = source.splitlines()

            # Count non-empty, non-comment lines
            code_lines = [l for l in lines if l.strip() and not l.strip().startswith('#')]
            result.line_count = len(code_lines)

            tree = ast.parse(source)
            visitor = LoggingPatternVisitor()
            visitor.visit(tree)

            result.powertools_import = visitor.powertools_import
            result.wrong_fallback = visitor.wrong_fallback
            result.structured_logging = visitor.structured_logging
            result.emitted_attributes = visitor.emitted_attributes
            result.issues = visitor.issues
            result.log_operation_calls = visitor.log_operation_calls
            result.logger_calls_with_extra = visitor.logger_calls_with_extra

            # Detect minimal delegation files: <50 code lines with NO logger calls
            # These are config-only classes that delegate to base classes
            # Even if they have the PowerTools import, if they have no logger calls,
            # they're delegation classes that don't need structured logging
            if result.line_count < 50:
                has_no_logger_calls = (
                    result.log_operation_calls == 0 and
                    result.logger_calls_with_extra == 0 and
                    not result.wrong_fallback  # Only fail if they have wrong fallback
                )
                if has_no_logger_calls:
                    result.is_delegation = True

        except SyntaxError as e:
            result.issues.append(f"Syntax error: {e}")
        except Exception as e:
            result.issues.append(f"Error scanning file: {e}")

        return result


class ComplianceChecker:
    """Calculate compliance scores for features."""

    # Scoring weights
    POWERTOOLS_IMPORT_POINTS = 40
    NO_WRONG_FALLBACK_POINTS = 30
    STRUCTURED_LOGGING_POINTS = 30

    # Status thresholds
    PASSING_THRESHOLD = 90
    WARNING_THRESHOLD = 70

    def calculate_score(self, feature_result: FeatureAuditResult) -> Tuple[int, str]:
        """Calculate compliance score and status for a feature."""
        if not feature_result.files:
            return 0, "critical"

        # Check if ALL files are delegation files (minimal config-only classes)
        # These delegate to base WorkflowCoordinator which has set_vtc_context()
        # So they inherit proper VTC context injection and should be counted as passing
        all_delegation = all(
            getattr(file_result, 'is_delegation', False)
            for file_result in feature_result.files.values()
        )
        if all_delegation:
            return 100, "passing"  # Delegation modules inherit context from base coordinator

        total_score = 0
        file_count = 0

        for filename, file_result in feature_result.files.items():
            # Skip delegation files from scoring (they don't do logging)
            if getattr(file_result, 'is_delegation', False):
                continue
            file_score = self._calculate_file_score(file_result)
            total_score += file_score
            file_count += 1

        if file_count == 0:
            return 100, "passing"  # All files were delegation files (inherit from base)

        avg_score = total_score // file_count

        # Determine status
        if avg_score >= self.PASSING_THRESHOLD:
            status = "passing"
        elif avg_score >= self.WARNING_THRESHOLD:
            status = "warning"
        else:
            status = "critical"

        return avg_score, status

    def _calculate_file_score(self, file_result: FileAuditResult) -> int:
        """Calculate score for a single file."""
        score = 0

        # PowerTools import (40 points)
        if file_result.powertools_import:
            score += self.POWERTOOLS_IMPORT_POINTS

        # No wrong fallback (30 points)
        if not file_result.wrong_fallback:
            score += self.NO_WRONG_FALLBACK_POINTS

        # Structured logging (30 points)
        if file_result.structured_logging:
            score += self.STRUCTURED_LOGGING_POINTS

        return score


class ReportGenerator:
    """Generate audit reports in JSON and Markdown formats."""

    # ES field categorization - defines which fields belong to which category
    MARKER_RESULT_FIELDS = {
        "run_id", "feature", "partner", "platform", "compare_date",
        "base_version", "compare_version", "base_image_name", "compare_image_name",
        "release_type", "comparison_type", "penetration", "algorithm",
        "marker_name", "decision", "reasoning",
        "base_percentage", "compare_percentage", "percentage_diff",
        "base_count", "compare_count", "base_device_count", "compare_device_count",
        "base_device_count_total", "compare_device_count_total",
        "threshold", "std_dev", "impact_score", "moving_average", "frequency_diff",
        "overall_decision", "log_type"
    }

    # Critical components and their required fields
    CRITICAL_PATHS = {
        "shared/ATA/data_layer/data_fetcher.py": {
            "name": "DataFetcher",
            "required_fields": ["db_query_result_count", "db_query_duration_seconds", "operation"]
        },
        "shared/ATA/orchestration/pipeline_engine.py": {
            "name": "PipelineEngine",
            "required_fields": ["step_name", "step_duration_seconds", "step_status"]
        },
        "shared/ATA/orchestration/storage_manager.py": {
            "name": "StorageManager",
            "required_fields": ["ata_stored_results", "ata_total_results"]
        },
        "shared/ATA/orchestration/workflow_coordinator.py": {
            "name": "WorkflowCoordinator",
            "required_fields": ["total_vtc_entries", "run_id"]
        },
        "shared/ATA/orchestration/vtc_processor.py": {
            "name": "VTCProcessor",
            "required_fields": ["filtered_entries", "remaining_vtc_entries", "filtered_percentage"]
        },
        "shared/ATA/ata_main_service.py": {
            "name": "ATAMainService",
            "required_fields": ["total_daily_metrics", "event_type"]
        },
        "shared/ATA/orchestration/universal_data_orchestrator.py": {
            "name": "UniversalDataOrchestrator",
            "required_fields": ["entries_found"]
        },
        "shared/ATA/orchestration/hierarchical_processor.py": {
            "name": "HierarchicalProcessor",
            "required_fields": ["level_count"]
        },
    }

    def __init__(
        self,
        es_attributes: Dict[str, str],
        feature_results: Dict[str, FeatureAuditResult],
        commit_sha: Optional[str] = None
    ):
        self.es_attributes = es_attributes
        self.feature_results = feature_results
        self.commit_sha = commit_sha or os.environ.get("GITHUB_SHA", "local")
        self.timestamp = datetime.now(timezone.utc).isoformat()
        self._critical_path_results: Optional[Dict[str, Dict]] = None
        self._dead_fields: Optional[List[Dict]] = None

    def generate_json_report(self) -> Dict[str, Any]:
        """Generate JSON audit report."""
        # Calculate summary stats (exclude delegation modules from scoring)
        total_features = len(self.feature_results)
        passing = sum(1 for r in self.feature_results.values() if r.status == "passing")
        warning = sum(1 for r in self.feature_results.values() if r.status == "warning")
        critical = sum(1 for r in self.feature_results.values() if r.status == "critical")
        delegation = sum(1 for r in self.feature_results.values() if r.status == "delegation")

        # Calculate compliance only from scored modules (exclude delegation)
        scored_results = [r for r in self.feature_results.values() if r.status != "delegation"]
        if scored_results:
            overall_compliance = sum(r.score for r in scored_results) / len(scored_results)
        else:
            overall_compliance = 0

        # Calculate ES mapping coverage
        coverage_matrix = self._calculate_coverage_matrix()

        # Generate recommendations
        recommendations = self._generate_recommendations()

        # Calculate new audit data
        categories = self._categorize_es_fields()
        critical_paths = self._check_critical_paths()
        context_flow = self._check_context_flow()
        dead_fields = self._detect_dead_fields()

        return {
            "audit_metadata": {
                "timestamp": self.timestamp,
                "commit_sha": self.commit_sha,
                "total_features": total_features,
                "es_mapping_attributes_count": len(self.es_attributes)
            },
            "summary": {
                "overall_compliance_percentage": round(overall_compliance, 1),
                "features_passing": passing,
                "features_warning": warning,
                "features_critical": critical,
                "features_delegation": delegation
            },
            "features": {
                name: self._feature_to_dict(result)
                for name, result in sorted(self.feature_results.items())
            },
            "es_mapping_coverage": coverage_matrix,
            "es_field_categories": {
                cat: len(fields) for cat, fields in categories.items()
            },
            "critical_path_logging": critical_paths,
            "context_flow": context_flow,
            "dead_fields": dead_fields,
            "recommendations": recommendations
        }

    def generate_markdown_summary(self) -> str:
        """Generate Markdown summary for GitHub Step Summary."""
        total_features = len(self.feature_results)
        passing = sum(1 for r in self.feature_results.values() if r.status == "passing")
        warning = sum(1 for r in self.feature_results.values() if r.status == "warning")
        critical = sum(1 for r in self.feature_results.values() if r.status == "critical")
        delegation = sum(1 for r in self.feature_results.values() if r.status == "delegation")

        # Calculate compliance only from scored modules (exclude delegation)
        scored_results = [r for r in self.feature_results.values() if r.status != "delegation"]
        if scored_results:
            overall_compliance = sum(r.score for r in scored_results) / len(scored_results)
        else:
            overall_compliance = 0

        lines = [
            "## OTEL Integration Audit Report",
            "",
            f"**Audit Date:** {self.timestamp[:10]}",
            f"**Commit:** `{self.commit_sha[:8] if len(self.commit_sha) >= 8 else self.commit_sha}`",
            "",
            "### Executive Summary",
            "",
            "| Metric | Value |",
            "|--------|-------|",
            f"| Total Modules | {total_features} |",
            f"| Passing (90-100) | {passing} |",
            f"| Warning (70-89) | {warning} |",
            f"| Critical (<70) | {critical} |",
            f"| Overall Compliance | {overall_compliance:.1f}% |",
            "",
        ]

        # Critical issues section
        critical_features = [
            (name, result) for name, result in self.feature_results.items()
            if result.status == "critical"
        ]

        if critical_features:
            lines.extend([
                "### Critical Issues (Score < 70)",
                "",
                "| Feature | Score | Issues |",
                "|---------|-------|--------|",
            ])
            for name, result in sorted(critical_features, key=lambda x: x[1].score):
                issues = self._get_top_issues(result)
                lines.append(f"| `{name}` | {result.score} | {issues} |")
            lines.append("")

        # Warning issues section
        warning_features = [
            (name, result) for name, result in self.feature_results.items()
            if result.status == "warning"
        ]

        if warning_features:
            lines.extend([
                "### Warnings (Score 70-89)",
                "",
                "| Feature | Score | Issues |",
                "|---------|-------|--------|",
            ])
            for name, result in sorted(warning_features, key=lambda x: x[1].score):
                issues = self._get_top_issues(result)
                lines.append(f"| `{name}` | {result.score} | {issues} |")
            lines.append("")

        # Delegation section (exempt from scoring)
        delegation_features = [
            (name, result) for name, result in self.feature_results.items()
            if result.status == "delegation"
        ]

        if delegation_features:
            lines.extend([
                "### Delegation Modules (Exempt)",
                "",
                "*These minimal coordinator files delegate logging to their base classes.*",
                "",
                "| Module | Files | Reason |",
                "|--------|-------|--------|",
            ])
            for name, result in sorted(delegation_features, key=lambda x: x[0]):
                files = ", ".join(result.files.keys())
                lines.append(f"| `{name}` | {files} | Config-only class (<50 lines, no direct logging) |")
            lines.append("")

        # ES Mapping Coverage by Category
        categories = self._categorize_es_fields()
        lines.extend([
            "### ES Mapping Coverage by Category",
            "",
            "| Category | Fields | Description |",
            "|----------|--------|-------------|",
            f"| Auto (OTEL Layer) | {len(categories['auto_otel'])} | service.*, deployment.*, log.*, etc. |",
            f"| Marker Results | {len(categories['marker_results'])} | run_id, feature, decision, marker_name, etc. |",
            f"| Lambda Platform | {len(categories['lambda_platform'])} | lambda.*, lambda_*, aws_* |",
            f"| Operational | {len(categories['operational'])} | db_query_*, step_*, ata_*, etc. |",
            "",
        ])

        # Context Flow Status
        context_flow = self._check_context_flow()
        lines.extend([
            "### Context Flow Status",
            "",
        ])
        if context_flow:
            all_passing = all(r.get("status") == "passing" for r in context_flow.values())
            if all_passing:
                lines.append("✅ Base WorkflowCoordinator properly sets VTC context via `set_vtc_context()`")
            else:
                lines.append("⚠️ Context flow issues detected:")
                for name, result in context_flow.items():
                    status_icon = "✅" if result.get("status") == "passing" else "❌"
                    lines.append(f"- {status_icon} `{name}`: {result.get('status')}")
        else:
            lines.append("⚠️ Could not check context flow")
        lines.append("")

        # Critical Path Logging
        critical_paths = self._check_critical_paths()
        lines.extend([
            "### Critical Path Logging",
            "",
            "| Component | Required Fields | Status |",
            "|-----------|-----------------|--------|",
        ])
        for name, result in critical_paths.items():
            status = result.get("status", "unknown")
            status_icon = "✅" if status == "passing" else ("⚠️" if status == "partial" else "❌")
            required = ", ".join(result.get("required_fields", []))
            lines.append(f"| {name} | {required} | {status_icon} {status} |")
        lines.append("")

        # Unused ES Fields (Dead Fields)
        dead_fields = self._detect_dead_fields()
        if dead_fields:
            lines.extend([
                f"### Unused ES Mapping Fields ({len(dead_fields)})",
                "",
                "| Field | Type | Possible Reason |",
                "|-------|------|-----------------|",
            ])
            for field_info in dead_fields[:10]:  # Limit to top 10
                lines.append(f"| `{field_info['field']}` | {field_info['type']} | {field_info['reason']} |")
            if len(dead_fields) > 10:
                lines.append(f"| ... | ... | *{len(dead_fields) - 10} more fields* |")
            lines.append("")
        else:
            lines.extend([
                "### Unused ES Mapping Fields",
                "",
                "✅ All operational ES fields are being emitted somewhere in the codebase.",
                "",
            ])

        lines.extend([
            "",
            "### Scoring Criteria",
            "",
            "- **40 points**: PowerTools logger import present",
            "- **30 points**: No wrong fallback (logging.getLogger)",
            "- **30 points**: Uses structured logging (extra={} or log_operation)",
            "",
            "---",
            "*Generated by OTEL Integration Auditor*"
        ])

        return "\n".join(lines)

    def _feature_to_dict(self, result: FeatureAuditResult) -> Dict[str, Any]:
        """Convert FeatureAuditResult to dictionary."""
        return {
            "score": result.score,
            "status": result.status,
            "emitted_attributes": sorted(result.all_emitted_attributes),
            "files": {
                filename: {
                    "powertools_import": file_result.powertools_import,
                    "wrong_fallback": file_result.wrong_fallback,
                    "structured_logging": file_result.structured_logging,
                    "emitted_attributes": sorted(file_result.emitted_attributes),
                    "issues": file_result.issues,
                    "log_operation_calls": file_result.log_operation_calls,
                    "logger_calls_with_extra": file_result.logger_calls_with_extra,
                    "is_delegation": file_result.is_delegation,
                    "line_count": file_result.line_count
                }
                for filename, file_result in result.files.items()
            }
        }

    def _calculate_coverage_matrix(self) -> Dict[str, Dict[str, Any]]:
        """Calculate which ES attributes are emitted by which features."""
        coverage = {}
        total_features = len(self.feature_results)

        for attr_name in self.es_attributes.keys():
            features_emitting = sum(
                1 for result in self.feature_results.values()
                if attr_name in result.all_emitted_attributes
            )
            percentage = (features_emitting / total_features * 100) if total_features > 0 else 0
            coverage[attr_name] = {
                "features_emitting": features_emitting,
                "percentage": round(percentage, 1)
            }

        return coverage

    def _generate_recommendations(self) -> List[Dict[str, str]]:
        """Generate recommendations for fixing issues."""
        recommendations = []

        for name, result in self.feature_results.items():
            if result.status == "critical":
                for filename, file_result in result.files.items():
                    if not file_result.powertools_import:
                        recommendations.append({
                            "severity": "critical",
                            "feature": name,
                            "file": filename,
                            "issue": "Missing PowerTools logger import",
                            "fix": "Add 'from src.utils.logger import logger, log_operation' at top of file"
                        })
                    if file_result.wrong_fallback:
                        recommendations.append({
                            "severity": "critical",
                            "feature": name,
                            "file": filename,
                            "issue": "Uses logging.getLogger(__name__) fallback",
                            "fix": "Change to 'self.logger = logger or powertools_logger'"
                        })
                    if not file_result.structured_logging:
                        recommendations.append({
                            "severity": "warning",
                            "feature": name,
                            "file": filename,
                            "issue": "No structured logging with extra={} attributes",
                            "fix": "Add extra={} dict to key logger calls with ES-mapped attributes"
                        })

        return recommendations

    def _get_top_issues(self, result: FeatureAuditResult) -> str:
        """Get top issues for a feature as a string."""
        issues = []
        for filename, file_result in result.files.items():
            if not file_result.powertools_import:
                issues.append("Missing PowerTools import")
            if file_result.wrong_fallback:
                issues.append("Wrong fallback")
            if not file_result.structured_logging:
                issues.append("No structured logging")
        return "; ".join(issues[:3]) or "Score below threshold"

    def _categorize_es_fields(self) -> Dict[str, List[str]]:
        """Categorize ES mapping fields by their source/purpose."""
        categories = {
            "auto_otel": [],       # Auto-set by OTEL layer
            "marker_results": [],  # Handled by marker_otel_exporter.py
            "lambda_platform": [], # Handled by Lambda platform extension
            "operational": []      # Should be emitted by coordinators/services
        }

        for field in self.es_attributes.keys():
            # Auto-set by OTEL layer (service info, trace context, etc.)
            if field.startswith(("service.", "deployment.", "log.", "event.", "code.")):
                categories["auto_otel"].append(field)
            # Lambda platform metrics
            elif field.startswith("lambda") or field.startswith("aws_"):
                categories["lambda_platform"].append(field)
            # Marker result fields (handled centrally by marker_otel_exporter)
            elif field in self.MARKER_RESULT_FIELDS:
                categories["marker_results"].append(field)
            # Everything else is operational
            else:
                categories["operational"].append(field)

        return categories

    def _check_critical_paths(self) -> Dict[str, Dict]:
        """Check if critical components have required logging fields."""
        if self._critical_path_results is not None:
            return self._critical_path_results

        results = {}

        for filepath, config in self.CRITICAL_PATHS.items():
            path = Path(filepath)
            component_name = config["name"]
            required_fields = config["required_fields"]

            result = {
                "name": component_name,
                "filepath": filepath,
                "required_fields": required_fields,
                "found_fields": [],
                "missing_fields": [],
                "all_emitted_fields": [],  # All fields found, not just required
                "status": "unknown"
            }

            if not path.exists():
                result["status"] = "file_not_found"
                results[component_name] = result
                continue

            try:
                with open(path, 'r', encoding='utf-8') as f:
                    source = f.read()

                tree = ast.parse(source)
                visitor = LoggingPatternVisitor()
                visitor.visit(tree)

                # Store ALL emitted attributes (for dead field detection)
                result["all_emitted_fields"] = list(visitor.emitted_attributes)

                # Check which required fields are emitted
                for field in required_fields:
                    if field in visitor.emitted_attributes:
                        result["found_fields"].append(field)
                    else:
                        result["missing_fields"].append(field)

                # Determine status
                if len(result["missing_fields"]) == 0:
                    result["status"] = "passing"
                elif len(result["found_fields"]) > 0:
                    result["status"] = "partial"
                else:
                    result["status"] = "failing"

            except Exception as e:
                result["status"] = "error"
                result["error"] = str(e)

            results[component_name] = result

        self._critical_path_results = results
        return results

    def _detect_dead_fields(self) -> List[Dict]:
        """Find ES mapping fields that are never emitted anywhere in the codebase."""
        if self._dead_fields is not None:
            return self._dead_fields

        dead_fields = []
        coverage = self._calculate_coverage_matrix()
        categories = self._categorize_es_fields()

        # Get ALL emitted attributes from critical path scanning (not just required fields)
        critical_emitted = set()
        for result in self._check_critical_paths().values():
            critical_emitted.update(result.get("all_emitted_fields", []))

        for field, data in coverage.items():
            # Skip fields handled by auto/marker/lambda categories
            if field in categories["auto_otel"]:
                continue
            if field in categories["marker_results"]:
                continue
            if field in categories["lambda_platform"]:
                continue

            # Check if field is emitted by features OR critical paths
            features_emitting = data["features_emitting"]
            in_critical_path = field in critical_emitted

            if features_emitting == 0 and not in_critical_path:
                dead_fields.append({
                    "field": field,
                    "type": self.es_attributes.get(field, "unknown"),
                    "reason": self._infer_dead_field_reason(field)
                })

        self._dead_fields = dead_fields
        return dead_fields

    def _infer_dead_field_reason(self, field: str) -> str:
        """Infer why a field might be unused."""
        # Common patterns
        if "deprecated" in field.lower():
            return "Deprecated field"
        if field.startswith("custom_"):
            return "Custom field - may be optional"
        if "legacy" in field.lower():
            return "Legacy field"
        if field in {"correlation_id", "sessionId"}:
            return "Session tracking - may be optional"
        if field in {"frequency_diff", "impact_score"}:
            return "Optional metric - not all features use it"
        if field.startswith("schema_"):
            return "Schema validation - emitted conditionally"
        if field.startswith("filtered_"):
            return "Filtering stats - emitted conditionally"
        return "May be optional or conditionally emitted"

    def _check_context_flow(self) -> Dict[str, Dict]:
        """Check if coordinators properly set VTC context."""
        results = {}

        # Check base workflow coordinator
        base_coordinator = Path("shared/ATA/orchestration/workflow_coordinator.py")
        if base_coordinator.exists():
            try:
                with open(base_coordinator, 'r', encoding='utf-8') as f:
                    source = f.read()

                has_set_vtc_context = "set_vtc_context" in source
                has_clear_vtc_context = "clear_vtc_context" in source

                results["workflow_coordinator.py"] = {
                    "has_set_vtc_context": has_set_vtc_context,
                    "has_clear_vtc_context": has_clear_vtc_context,
                    "status": "passing" if has_set_vtc_context else "failing"
                }
            except Exception as e:
                results["workflow_coordinator.py"] = {
                    "status": "error",
                    "error": str(e)
                }

        return results


class OTELIntegrationAuditor:
    """Main auditor class that orchestrates the audit process."""

    def __init__(
        self,
        business_logic_path: str = "shared/ATA/business_logic",
        coordinators_path: str = "shared/ATA/orchestration/coordinators",
        es_mapping_path: str = "observability/logz-oaas-release-hound-app-mappings.component",
        include_coordinators: bool = True,
        verbose: bool = False
    ):
        self.business_logic_path = Path(business_logic_path)
        self.coordinators_path = Path(coordinators_path)
        self.es_mapping_path = es_mapping_path
        self.include_coordinators = include_coordinators
        self.verbose = verbose
        self.es_attributes: Dict[str, str] = {}
        self.feature_results: Dict[str, FeatureAuditResult] = {}

    def run(self) -> Tuple[Dict[str, Any], str]:
        """Run the full audit and return JSON report and Markdown summary."""
        # Parse ES mapping
        if self.verbose:
            print(f"Parsing ES mapping from: {self.es_mapping_path}")
        mapping_parser = ESMappingParser(self.es_mapping_path)
        self.es_attributes = mapping_parser.parse()
        if self.verbose:
            print(f"Found {len(self.es_attributes)} Attributes.* fields")

        # Scan all features (business logic)
        self._scan_features()

        # Scan coordinators if enabled
        if self.include_coordinators:
            self._scan_coordinators()

        # Calculate scores
        checker = ComplianceChecker()
        for name, result in self.feature_results.items():
            result.score, result.status = checker.calculate_score(result)

        # Generate reports
        generator = ReportGenerator(
            self.es_attributes,
            self.feature_results
        )

        json_report = generator.generate_json_report()
        markdown_summary = generator.generate_markdown_summary()

        return json_report, markdown_summary

    def _scan_features(self) -> None:
        """Scan all feature directories in business_logic."""
        if not self.business_logic_path.exists():
            raise FileNotFoundError(f"Business logic path not found: {self.business_logic_path}")

        # Find all feature directories (exclude __pycache__, common, legacy)
        exclude_dirs = {"__pycache__", "common", "legacy", "__init__.py"}

        for item in sorted(self.business_logic_path.iterdir()):
            if item.is_dir() and item.name not in exclude_dirs:
                if self.verbose:
                    print(f"Scanning feature: {item.name}")
                scanner = FeatureFileScanner(item, verbose=self.verbose)
                result = scanner.scan()
                if result.files:  # Only include features with business logic files
                    self.feature_results[item.name] = result

    def _scan_coordinators(self) -> None:
        """Scan all coordinator files."""
        if not self.coordinators_path.exists():
            if self.verbose:
                print(f"Coordinators path not found: {self.coordinators_path}")
            return

        if self.verbose:
            print(f"\nScanning coordinators in: {self.coordinators_path}")

        coordinator_scanner = CoordinatorScanner(self.coordinators_path, verbose=self.verbose)
        coordinator_results = coordinator_scanner.scan_all()

        # Add coordinator results to feature_results
        self.feature_results.update(coordinator_results)

        if self.verbose:
            print(f"Found {len(coordinator_results)} coordinators")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Audit OTEL integration compliance for ATA features"
    )
    parser.add_argument(
        "--output", "-o",
        type=str,
        default="reports/otel_audit.json",
        help="Output path for JSON report (default: reports/otel_audit.json)"
    )
    parser.add_argument(
        "--summary", "-s",
        type=str,
        default="reports/otel_audit.md",
        help="Output path for Markdown summary (default: reports/otel_audit.md)"
    )
    parser.add_argument(
        "--es-mapping",
        type=str,
        default="observability/logz-oaas-release-hound-app-mappings.component",
        help="Path to ES mapping file"
    )
    parser.add_argument(
        "--business-logic",
        type=str,
        default="shared/ATA/business_logic",
        help="Path to business logic directory"
    )
    parser.add_argument(
        "--coordinators",
        type=str,
        default="shared/ATA/orchestration/coordinators",
        help="Path to coordinators directory"
    )
    parser.add_argument(
        "--skip-coordinators",
        action="store_true",
        help="Skip scanning coordinators (only scan business logic)"
    )
    parser.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="Print summary to stdout without writing files"
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable verbose output"
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Only output JSON report to stdout"
    )

    args = parser.parse_args()

    try:
        auditor = OTELIntegrationAuditor(
            business_logic_path=args.business_logic,
            coordinators_path=args.coordinators,
            es_mapping_path=args.es_mapping,
            include_coordinators=not args.skip_coordinators,
            verbose=args.verbose
        )

        json_report, markdown_summary = auditor.run()

        if args.json_only:
            print(json.dumps(json_report, indent=2))
            return

        if args.dry_run:
            print(markdown_summary)
            print("\n" + "=" * 70)
            print("JSON Report Preview:")
            print("=" * 70)
            print(json.dumps(json_report["summary"], indent=2))
        else:
            # Write files
            output_path = Path(args.output)
            output_path.parent.mkdir(parents=True, exist_ok=True)

            with open(output_path, 'w') as f:
                json.dump(json_report, f, indent=2)
            print(f"JSON report written to: {output_path}")

            summary_path = Path(args.summary)
            summary_path.parent.mkdir(parents=True, exist_ok=True)

            with open(summary_path, 'w') as f:
                f.write(markdown_summary)
            print(f"Markdown summary written to: {summary_path}")

            # Also print summary for GitHub Step Summary integration
            print("\n" + markdown_summary)

    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error running audit: {e}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
