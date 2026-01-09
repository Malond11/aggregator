#!/usr/bin/env python3
from __future__ import annotations

"""
Simple File-Based ATA Test Runner with Mapping Validation

This runner loads test data from JSON files (VTC entries and daily metrics)
and runs ATA analysis to catch errors, mapping issues, and validate functionality.

Features:
- Automatic mapping validation: Verifies device_reported counts from daily metrics
  match ATA results (base_affected_count and latest_affected_count)
- Detects version mapping failures, case sensitivity issues, and data loss
- Reports per-parameter mismatches with expected vs actual counts
- No artificial go/nogo scenarios - just real data validation

Usage:
    python tests/test_runner.py --feature all_issues_error_compare --date 2025-10-21
    python tests/test_runner.py --feature all --date 2025-10-21  # Run all features

See docs/testing/QUICK_START_MAPPING_VALIDATION.md for details.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# Disable PowerTools BEFORE any ATA imports to prevent LogRecord conflicts
# This forces the mock logger to be used in test mode
os.environ["POWERTOOLS_TRACE_DISABLED"] = "true"
os.environ["POWERTOOLS_METRICS_NAMESPACE"] = "test"
# Mock the aws_lambda_powertools module to force fallback to mock logger
sys.modules["aws_lambda_powertools"] = None
sys.modules["aws_lambda_powertools.logging"] = None
sys.modules["aws_lambda_powertools.metrics"] = None

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

DEFAULT_CONFIG_PATH = project_root / "tests" / "test_data" / "test_runner_config.json"


def load_runner_config(config_path: Path) -> Dict[str, Any]:
    """Load test runner configuration from JSON file."""
    config: Dict[str, Any] = {"defaults": {}, "features": {}}

    try:
        if config_path and config_path.exists():
            with open(config_path, "r") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                config.update(loaded)
    except Exception as exc:  # pragma: no cover - defensive logging only
        print(f"⚠ Warning: Failed to load config {config_path}: {exc}")

    config.setdefault("defaults", {})
    config.setdefault("features", {})

    defaults = config["defaults"]
    defaults.setdefault("options", {})
    defaults.setdefault("daily_metrics", {})
    defaults.setdefault("analysis_parameters", {})

    return config

from shared.ATA.ata_main_service import ATAMainService
from shared.ATA.ata_result_schema import ATAResultSchema
from shared.ATA.data_layer.connection_manager import ConnectionManager
from shared.ATA.data_layer.data_fetcher import DataFetcher
from shared.ATA.orchestration.service_registry import ServiceRegistry
from shared.ATA.orchestration.storage_manager import StorageManager


class FileBasedDataFetcher:
    """
    DataFetcher that loads data from JSON files instead of MongoDB.
    Replaces database queries with file reads for testing.
    """

    def __init__(self, test_data_dir: Path, config: Optional[Dict[str, Any]] = None):
        self.test_data_dir = test_data_dir
        self.config = config or {"defaults": {}, "features": {}}
        self.defaults: Dict[str, Any] = self.config.get("defaults", {}) or {}
        self.feature_configs: Dict[str, Any] = (
            self.config.get("features", {}) or {}
        )
        self._query_stats = {
            "total_queries_executed": 0,
            "total_queries": 0,
            "total_documents": 0,
            "total_duration_ms": 0.0,
            "total_duration_seconds": 0.0,
            "average_query_ms": 0.0,
            "queries_per_second": 0.0,
            "last_query": None,
        }

    def _get_feature_config(self, feature: str) -> Dict[str, Any]:
        return self.feature_configs.get(feature, {}) or {}

    # Compatibility with production DataFetcher API used by WorkflowCoordinator
    @staticmethod
    def _expand_penetration_query_values(penetrations: Optional[Any]) -> List[str]:
        """Return normalized penetration tokens suitable for query construction.
        Mirrors DataFetcher._expand_penetration_query_values behavior for tests.
        """
        from shared.ATA.orchestration.penetration_utils import (
            normalize_penetration_values,
        )

        if penetrations is None:
            return []

        if isinstance(penetrations, (list, tuple, set)):
            candidates = penetrations
        else:
            candidates = [penetrations]

        expanded: List[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            for token in normalize_penetration_values(candidate):
                if token in seen:
                    continue
                seen.add(token)
                expanded.append(token)
        return expanded

    def _get_config_value(self, feature: str, key: str, default: Any = None) -> Any:
        feature_cfg = self._get_feature_config(feature)
        if key in feature_cfg:
            return feature_cfg[key]
        return self.defaults.get(key, default)

    def _get_options(self, feature: str) -> Dict[str, Any]:
        options = (self.defaults.get("options", {}) or {}).copy()
        feature_options = self._get_feature_config(feature).get("options", {}) or {}
        options.update(feature_options)
        return options

    def get_feature_options(self, feature: str) -> Dict[str, Any]:
        """Public accessor for feature options."""
        return self._get_options(feature)

    def _get_daily_metrics_config(self, feature: str) -> Dict[str, Any]:
        merged = (self.defaults.get("daily_metrics", {}) or {}).copy()
        feature_daily = (
            self._get_feature_config(feature).get("daily_metrics", {}) or {}
        )
        merged.update(feature_daily)
        return merged

    def _build_placeholders(
        self, feature: str, compare_date: Optional[str]
    ) -> Dict[str, Any]:
        compare_date_str = compare_date or ""
        return {
            "feature": feature,
            "compare_date": compare_date_str,
            "compare_date_nodash": compare_date_str.replace("-", ""),
        }

    def _resolve_feature_path(
        self, feature: str, path_template: str, placeholders: Dict[str, Any]
    ) -> Path:
        formatted = path_template.format(**placeholders)
        candidate = Path(formatted)
        if candidate.is_absolute():
            return candidate
        feature_dir = self.test_data_dir / feature

        # Prefer direct resolution relative to provided test data directory
        direct_candidate = (feature_dir / candidate).resolve()
        if direct_candidate.exists():
            return direct_candidate

        fallback_candidate = (self.test_data_dir / candidate).resolve()
        if fallback_candidate.exists():
            return fallback_candidate

        project_candidate = (Path.cwd() / candidate).resolve()
        if project_candidate.exists():
            return project_candidate

        # Default to feature directory resolution even if it does not yet exist
        return direct_candidate

    def _resolve_paths(
        self, feature: str, path_config: Any, placeholders: Dict[str, Any]
    ) -> List[Path]:
        if path_config is None:
            return []
        if isinstance(path_config, list):
            return [
                self._resolve_feature_path(feature, p, placeholders) for p in path_config
            ]
        return [self._resolve_feature_path(feature, str(path_config), placeholders)]

    def _load_json_documents(self, path: Path) -> List[Dict[str, Any]]:
        if not path.exists():
            raise FileNotFoundError(str(path))

        with open(path, "r") as f:
            raw_content = f.read().strip()

        if not raw_content:
            return []

        try:
            parsed = json.loads(raw_content)
        except json.JSONDecodeError as primary_error:
            decoder = json.JSONDecoder()
            remaining = raw_content
            documents: List[Any] = []
            parsing_failed = False

            while remaining:
                stripped = remaining.lstrip()
                if not stripped:
                    break
                # Skip trailing collection terminators left over from exporters
                if stripped[0] in "]}":
                    remaining = stripped[1:]
                    continue
                try:
                    obj, offset = decoder.raw_decode(stripped)
                    documents.append(obj)
                    remaining = stripped[offset:]
                except json.JSONDecodeError:
                    parsing_failed = True
                    break

                remaining = remaining.lstrip()
                if remaining.startswith(","):
                    remaining = remaining[1:]
                # Continue parsing remaining content

            if parsing_failed or not documents:
                raise primary_error

            parsed = documents

        if isinstance(parsed, list):
            documents = parsed
        else:
            documents = [parsed]

        return [doc for doc in documents if isinstance(doc, dict)]

    def load_daily_metrics_documents(
        self, feature: str, compare_date: str, quiet: bool = False
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Load raw daily metrics documents for base and compare versions."""

        daily_cfg = self._get_daily_metrics_config(feature)
        placeholders = self._build_placeholders(feature, compare_date)

        base_paths = self._resolve_paths(
            feature, daily_cfg.get("base_path_template"), placeholders
        )
        compare_paths = self._resolve_paths(
            feature, daily_cfg.get("compare_path_template"), placeholders
        )

        if not base_paths and not compare_paths:
            raise FileNotFoundError(
                f"No daily metrics path configured for feature={feature}"
            )

        from datetime import datetime as _dt

        def _normalize_metrics_date(doc: Dict[str, Any]) -> None:
            metrics_date = doc.get("metrics_date")
            if isinstance(metrics_date, str):
                parsed_date = None
                try:
                    parsed_date = _dt.fromisoformat(metrics_date)
                except ValueError:
                    try:
                        parsed_date = _dt.strptime(metrics_date, "%Y-%m-%d")
                    except ValueError:
                        parsed_date = None
                if parsed_date is not None:
                    doc["metrics_date"] = parsed_date

        def _load_documents(paths: List[Path], label: str) -> List[Dict[str, Any]]:
            docs: List[Dict[str, Any]] = []
            missing: List[str] = []
            for path in paths:
                if not path.exists():
                    missing.append(str(path))
                    continue
                try:
                    items = self._load_json_documents(path)
                except json.JSONDecodeError as exc:
                    raise json.JSONDecodeError(
                        f"Failed to parse JSON in {path}: {exc.msg}",
                        exc.doc,
                        exc.pos,
                    ) from exc
                for item in items:
                    if isinstance(item, dict):
                        _normalize_metrics_date(item)
                docs.extend(items)
                if not quiet:
                    print(
                        f"✓ Loaded {len(items)} {label} daily metrics from {path.name}"
                    )
            if not docs and missing:
                raise FileNotFoundError(
                    f"Missing {label} daily metrics for feature={feature}: {', '.join(missing)}"
                )
            return docs

        base_docs = _load_documents(base_paths, "base")
        compare_docs = _load_documents(compare_paths, "compare")

        if not base_docs and not compare_docs:
            raise FileNotFoundError(
                f"No daily metrics loaded for feature={feature}, date={compare_date}"
            )

        return base_docs, compare_docs

    def fetch_vtc_entries(
        self,
        platform: str | None,
        partner: str | None,
        feature: str,
        compare_date: str | None,
        group: str | None = None,
    ) -> List[Dict[str, Any]]:
        """Load VTC entries from test data files."""
        self._query_stats["total_queries_executed"] += 1
        self._query_stats["total_queries"] += 1
        placeholders = self._build_placeholders(feature, compare_date)
        vtc_path_config = self._get_config_value(feature, "vtc_path", "vtc/vtc.json")
        vtc_paths = self._resolve_paths(feature, vtc_path_config, placeholders)

        if not vtc_paths:
            raise FileNotFoundError(
                f"No VTC path configured for feature={feature}"
            )

        vtc_entries: List[Dict[str, Any]] = []
        missing_paths: List[str] = []

        for vtc_path in vtc_paths:
            if not vtc_path.exists():
                missing_paths.append(str(vtc_path))
                continue
            try:
                entries = self._load_json_documents(vtc_path)
            except json.JSONDecodeError as exc:
                raise json.JSONDecodeError(
                    f"Failed to parse JSON in {vtc_path}: {exc.msg}",
                    exc.doc,
                    exc.pos,
                ) from exc
            vtc_entries.extend(entries)
            print(f"✓ Loaded {len(entries)} VTC entries from {vtc_path}")

        if not vtc_entries:
            if missing_paths:
                raise FileNotFoundError(
                    f"No VTC data found for feature={feature}. Missing: {', '.join(missing_paths)}"
                )
            raise FileNotFoundError(
                f"No VTC data loaded for feature={feature}"
            )

        options = self._get_options(feature)
        if options.get("normalize_vtc_sub_type", False):
            from shared.ATA.orchestration.penetration_utils import (
                normalize_with_sub_type,
                is_combined_penetration,
            )

            for entry in vtc_entries:
                if not isinstance(entry, dict):
                    continue

                sub_type = entry.get("sub_type_name")
                if not sub_type:
                    continue

                # Skip normalization for combined penetrations - let the production code handle it
                # Combined penetrations with sub-types are complex and should be processed
                # by the coordinator's aggregation logic, not modified in test setup
                base_penetration = entry.get("base_penetration")
                if base_penetration and not is_combined_penetration(base_penetration):
                    normalized_base = normalize_with_sub_type(base_penetration, sub_type)
                    if normalized_base and len(normalized_base) == 1:
                        entry.setdefault("_original_base_penetration", base_penetration)
                        entry["base_penetration"] = normalized_base[0]

                compare_penetration = (
                    entry.get("current_penetration")
                    or entry.get("compare_penetration")
                    or entry.get("group_name")
                )
                if compare_penetration and not is_combined_penetration(compare_penetration):
                    normalized_compare = normalize_with_sub_type(compare_penetration, sub_type)
                    if normalized_compare and len(normalized_compare) == 1:
                        entry.setdefault("_original_compare_penetration", compare_penetration)
                        entry["current_penetration"] = normalized_compare[0]
                        entry["compare_penetration"] = normalized_compare[0]

        self._query_stats["total_documents"] += len(vtc_entries)
        return vtc_entries

    def fetch_daily_metrics_bulk_enhanced(
        self,
        versions: List[str],
        start_date: datetime,
        end_date: datetime,
        feature: str,
        platform: str | None = None,
        partner: str | None = None,
        group: str | None = None,
        **_: Any,
    ) -> List[Dict[str, Any]]:
        """Load daily metrics from test data files."""
        self._query_stats["total_queries_executed"] += 1
        self._query_stats["total_queries"] += 1

        compare_date_str = end_date.strftime("%Y-%m-%d")
        base_metrics, compare_metrics = self.load_daily_metrics_documents(
            feature, compare_date_str
        )

        all_metrics = base_metrics + compare_metrics

        if not all_metrics:
            raise FileNotFoundError(
                f"No daily metrics found for feature={feature}, date={compare_date_str}"
            )

        # Filter by versions if specified (production database does this automatically)
        if versions:
            # Normalize versions for case-insensitive comparison
            versions_lower = [str(v).strip().lower() for v in versions if v]
            filtered_metrics = []
            for doc in all_metrics:
                attrs = doc.get("attributes", {}) or {}
                doc_version = str(attrs.get("imageName") or attrs.get("version") or "").strip().lower()
                if doc_version in versions_lower:
                    filtered_metrics.append(doc)
            all_metrics = filtered_metrics

        # Filter by penetration/group if specified (production database does this automatically)
        penetration = _.get("penetration") or group
        if penetration:
            target_tokens = self._expand_penetration_query_values(penetration)
            if not target_tokens:
                if isinstance(penetration, list):
                    target_tokens = [str(p).strip() for p in penetration if p]
                else:
                    target_tokens = [str(penetration).strip()]

            target_tokens_lower = {
                str(token).strip().lower()
                for token in target_tokens
                if isinstance(token, str) and token.strip()
            }

            if target_tokens_lower:
                from shared.ATA.orchestration.penetration_utils import (
                    normalize_penetration,
                )

                def _collect_candidate_tokens(doc: Dict[str, Any]) -> List[str]:
                    candidates: List[str] = []
                    raw_group = doc.get("xconf_group")
                    if raw_group:
                        candidates.append(str(raw_group))

                    normalized_group = doc.get("xconf_group_normalized")
                    if normalized_group:
                        candidates.append(str(normalized_group))

                    attributes = doc.get("attributes") or {}
                    attr_group = attributes.get("xconf_group")
                    if attr_group:
                        candidates.append(str(attr_group))

                    # Some fixtures may include pre-normalized variants
                    attr_normalized = attributes.get("xconf_group_normalized")
                    if attr_normalized:
                        candidates.append(str(attr_normalized))

                    return candidates

                def _matches_penetration(doc: Dict[str, Any]) -> bool:
                    for candidate in _collect_candidate_tokens(doc):
                        candidate_lower = candidate.strip().lower()
                        if not candidate_lower:
                            continue
                        if candidate_lower in target_tokens_lower:
                            return True

                        normalized = normalize_penetration(candidate)
                        if normalized:
                            normalized_lower = str(normalized).strip().lower()
                            if normalized_lower in target_tokens_lower:
                                return True

                    return False

                all_metrics = [doc for doc in all_metrics if _matches_penetration(doc)]

        self._query_stats["total_documents"] += len(all_metrics)

        options = self._get_options(feature)
        if not options.get("flatten_daily_metrics", False):
            return all_metrics

        from datetime import datetime as _dt

        normalize_xconf = options.get("normalize_xconf_group", False)
        if normalize_xconf:
            from shared.ATA.orchestration.penetration_utils import (
                normalize_penetration,
                normalize_xconf_value,
            )

        rows: List[Dict[str, Any]] = []

        for doc in all_metrics:
            attributes = doc.get("attributes", {}) or {}
            metrics_date_value = doc.get("metrics_date")

            if isinstance(metrics_date_value, str):
                parsed_date = None
                try:
                    parsed_date = _dt.fromisoformat(metrics_date_value)
                except ValueError:
                    try:
                        parsed_date = _dt.strptime(metrics_date_value, "%Y-%m-%d")
                    except ValueError:
                        parsed_date = None
                metrics_date = parsed_date or metrics_date_value
            else:
                metrics_date = metrics_date_value

            if isinstance(metrics_date, _dt):
                insert_day = pd.to_datetime(metrics_date.date())
            else:
                insert_day = pd.to_datetime(metrics_date)

            version_field = (
                attributes.get("imageName")
                or attributes.get("version")
                or doc.get("version")
                or ""
            )

            parameters = doc.get("parameters", {}) or {}

            for param_name, param_data in parameters.items():
                metrics = param_data.get("metrics", {}) or {}
                row: Dict[str, Any] = {
                    "created_date": doc.get("created_date"),
                    "timestamp": doc.get("timestamp"),
                    "rdk_type": doc.get("rdk_type"),
                    "xconf_group": doc.get("xconf_group"),
                    "tenant_id": doc.get("tenant_id"),
                    "feature": doc.get("feature"),
                    "metrics_date": metrics_date,
                    "model": attributes.get("model"),
                    "base_version": attributes.get("version"),
                    "image_name": attributes.get("imageName"),
                    "attributes.imageName": attributes.get("imageName"),
                    "attributes.version": attributes.get("version"),
                    "attributes.partner": attributes.get("partner"),
                    "cmts_type": attributes.get("cmts_type"),
                    "partner": (attributes.get("partner") or "").lower(),
                    "region": attributes.get("region"),
                    "division": attributes.get("division"),
                    "tenure": attributes.get("tenure"),
                    "insert_day": insert_day,
                    "all_fields": version_field,
                    "code": param_name,
                    "count": metrics.get("device_reported", 0),
                    "device_reported": metrics.get("device_reported", 0),
                    "total_reported": metrics.get("total_reported", 0),
                    "total_devices": metrics.get("total_reported", 0),
                    "total_count": metrics.get("total_reported", 0),
                    "metrics_average": metrics.get("metrics_average"),
                    "metrics_percentage": metrics.get("metrics_percentage"),
                    "platform": attributes.get("model"),
                    "version": version_field,
                }

                percentile_fields = [
                    "metrics_25_percentile",
                    "metrics_50_percentile",
                    "metrics_75_percentile",
                    "metrics_90_percentile",
                    "metrics_95_percentile",
                    "metrics_99_percentile",
                ]

                for field in percentile_fields:
                    if field in metrics:
                        row[field] = metrics.get(field)

                original_group = row.get("xconf_group")
                if normalize_xconf and original_group is not None:
                    normalized_base_group = normalize_penetration(original_group)
                    canonical_with_sub_type = normalize_xconf_value(original_group)

                    row["xconf_group_original"] = original_group

                    if canonical_with_sub_type:
                        row["xconf_group_with_sub_type"] = canonical_with_sub_type

                    if normalized_base_group:
                        row["xconf_group"] = normalized_base_group
                    elif canonical_with_sub_type:
                        row["xconf_group"] = canonical_with_sub_type
                    else:
                        row["xconf_group"] = (original_group or "").lower()
                elif original_group is not None:
                    row["xconf_group_original"] = original_group
                    row["xconf_group"] = original_group
                else:
                    row["xconf_group"] = (original_group or "").lower()

                if row.get("xconf_group") is not None and "xconf_group_normalized" not in row:
                    row["xconf_group_normalized"] = str(row["xconf_group"]).strip().lower()

                rows.append(row)

                # SUBPROCESS FIX: Also flatten child markers from marker arrays
                # This ensures hierarchical subprocess data (parent + children) is fully flattened
                marker_array = param_data.get("marker", [])
                if marker_array and isinstance(marker_array, list):
                    for marker_item in marker_array:
                        if not isinstance(marker_item, dict):
                            continue

                        marker_param = marker_item.get("parameter")
                        if not marker_param:
                            continue

                        marker_metrics = marker_item.get("metrics", {}) or {}

                        # Create child row inheriting document-level fields from parent
                        child_row = row.copy()

                        # Override with child-specific values
                        child_row["code"] = marker_param
                        child_row["metric_path"] = f"{param_name}/{marker_param}"
                        child_row["count"] = marker_metrics.get("device_reported", 0)
                        child_row["device_reported"] = marker_metrics.get("device_reported", 0)
                        child_row["total_reported"] = marker_metrics.get("total_reported", 0)
                        child_row["total_devices"] = marker_metrics.get("total_reported", 0)
                        child_row["total_count"] = marker_metrics.get("total_reported", 0)
                        child_row["metrics_average"] = marker_metrics.get("metrics_average")
                        child_row["metrics_percentage"] = marker_metrics.get("metrics_percentage")

                        # Copy percentile fields from child metrics
                        for field in percentile_fields:
                            if field in marker_metrics:
                                child_row[field] = marker_metrics.get(field)

                        rows.append(child_row)

        df = pd.DataFrame(rows)
        print(
            f"✓ Flattened {len(rows)} parameter rows into DataFrame for feature {feature}"
        )
        return df

    def get_query_statistics(self) -> Dict[str, Any]:
        """Return query statistics."""
        return self._query_stats


class FileBasedConnectionManager:
    """Stub connection manager for file-based testing."""

    def __init__(self):
        self.is_connected = True

    def get_database(self):
        return None

    def get_collection(self, collection_name: str):
        return None


class FileBasedStorageManager:
    """Storage manager that saves results to local files instead of DB."""

    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.schema = ATAResultSchema()

    def store_results(self, results: List[Dict[str, Any]], feature: str) -> int:
        """Save results to JSON file using ATAResultSchema for proper formatting."""
        if not results:
            return 0

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = self.output_dir / f"results_{feature}_{timestamp}.json"

        # Process each result through the schema validator to ensure proper formatting
        processed_results = []
        for result in results:
            try:
                # Validate and clean the result document
                validated_result = self.schema.validate_result_document(result)
                processed_results.append(validated_result)
            except Exception as e:
                print(f"⚠ Warning: Result validation failed for one document: {e}")
                # Include the original result even if validation fails
                processed_results.append(result)

        with open(output_file, "w") as f:
            json.dump(processed_results, f, indent=2, default=str)

        print(f"✓ Saved {len(processed_results)} results to {output_file}")
        return len(processed_results)

    def export_results_to_s3(self, *args, **kwargs):
        """Skip S3 export in tests."""
        pass

    def store_and_export(
        self,
        results: List[Dict[str, Any]],
        parameters: Dict[str, Any] | None = None,
        export_to_s3: bool = False,
    ) -> Dict[str, Any]:
        """Mock storage pipeline to match production interface."""
        params = parameters or {}
        feature = params.get("feature", "unknown")

        stored_count = self.store_results(results, feature)

        summary = {
            "status": "success",
            "total_results": len(results),
            "documentdb": {
                "status": "success",
                "stored": stored_count,
                "failed": 0,
                "stored_ids": [],
                "inserted": stored_count,
                "updated": 0,
                "unchanged": 0,
            },
            "s3_export": {
                "status": "skipped",
                "reason": "File-based test runner",
            },
        }

        if export_to_s3:
            summary["s3_export"] = {
                "status": "skipped",
                "reason": "File-based runner does not export to S3",
            }

        return summary


def validate_affected_counts(
    feature: str,
    compare_date: str,
    test_data_dir: Path,
    ata_results: List[Dict[str, Any]],
    data_fetcher: "FileBasedDataFetcher" | None = None,
) -> Dict[str, Any]:
    """
    Validate that device_reported counts from daily_metrics match ATA results.

    This ensures proper version mapping between base/compare data and results.
    """
    validation_result = {
        "total_parameters_checked": 0,
        "mismatches": [],
        "base_validation": {"checked": 0, "matched": 0, "missing": 0},
        "compare_validation": {"checked": 0, "matched": 0, "missing": 0},
    }

    base_metrics: List[Dict[str, Any]] = []
    compare_metrics: List[Dict[str, Any]] = []
    vtc_base_version: Optional[str] = None
    vtc_compare_version: Optional[str] = None

    if data_fetcher is not None:
        try:
            base_metrics, compare_metrics = data_fetcher.load_daily_metrics_documents(
                feature, compare_date, quiet=True
            )
            # Try to resolve VTC versions to correctly align expected counts by version
            try:
                vtc_entries = data_fetcher.fetch_vtc_entries(
                    platform=None,
                    partner=None,
                    feature=feature,
                    compare_date=compare_date,
                    group=None,
                )
                if vtc_entries:
                    vtc = vtc_entries[0] if isinstance(vtc_entries, list) else vtc_entries
                    vtc_base_version = (
                        vtc.get("base_version")
                        or vtc.get("baseline_version")
                        or vtc.get("baseline")
                    )
                    vtc_compare_version = (
                        vtc.get("compare_version")
                        or vtc.get("current_version")
                        or vtc.get("latest_version")
                    )
            except Exception:
                # Non-fatal; fall back to file label-based expectations
                pass
        except FileNotFoundError as exc:
            validation_result["error"] = str(exc)
            return validation_result
    else:
        # Fallback to default file naming convention when no fetcher provided
        base_path = (
            test_data_dir
            / feature
            / "daily_metrics"
            / f"daily_metrics_base_{compare_date}.json"
        )
        compare_path = (
            test_data_dir
            / feature
            / "daily_metrics"
            / f"daily_metrics_compare_{compare_date}.json"
        )

        if not base_path.exists() or not compare_path.exists():
            validation_result["error"] = "Daily metrics files not found"
            return validation_result

        with open(base_path, "r") as f:
            base_data = json.load(f)
            base_metrics = base_data if isinstance(base_data, list) else [base_data]

        with open(compare_path, "r") as f:
            compare_data = json.load(f)
            compare_metrics = (
                compare_data if isinstance(compare_data, list) else [compare_data]
            )

    # Build expected counts from daily metrics
    base_expected: Dict[str, int] = {}
    compare_expected: Dict[str, int] = {}

    def _doc_version(doc: Dict[str, Any]) -> str:
        attrs = doc.get("attributes", {}) or {}
        return str(attrs.get("imageName") or attrs.get("version") or "").strip()

    def _is_base_doc(doc: Dict[str, Any]) -> bool:
        if vtc_base_version:
            return _doc_version(doc) == vtc_base_version
        # Fallback to file grouping when VTC not available
        return doc in base_metrics

    def _is_compare_doc(doc: Dict[str, Any]) -> bool:
        if vtc_compare_version:
            return _doc_version(doc) == vtc_compare_version
        # Fallback to file grouping when VTC not available
        return doc in compare_metrics

    def _merge_counts(target: Dict[str, int], counts: Dict[str, int]) -> None:
        for key, value in counts.items():
            target[key] = target.get(key, 0) + int(value or 0)

    def _collect_speed_test_counts(parameters: Dict[str, Any]) -> Dict[str, int]:
        collected: Dict[str, int] = {}

        def _walk(node: Dict[str, Any], path: str) -> int:
            metrics = node.get("metrics", {}) or {}
            direct_count = int(metrics.get("device_reported", 0) or 0)
            child_total = 0

            for levelone in node.get("levelone", []) or []:
                if not isinstance(levelone, dict):
                    continue
                tier_name = levelone.get("parameter")
                if not tier_name:
                    continue
                child_total += _walk(levelone, f"{path}/{tier_name}")

            for levelthree in node.get("levelthree", []) or []:
                if not isinstance(levelthree, dict):
                    continue
                range_name = levelthree.get("parameter")
                if not range_name:
                    continue
                child_total += _walk(levelthree, f"{path}/{range_name}")

            for leveltwo in node.get("leveltwo", []) or []:
                if not isinstance(leveltwo, dict):
                    continue
                proto_name = leveltwo.get("parameter")
                if not proto_name:
                    continue
                metrics_leaf = leveltwo.get("metrics", {}) or {}
                leaf_count = int(metrics_leaf.get("device_reported", 0) or 0)
                key = f"{path}/{proto_name}"
                collected[key] = collected.get(key, 0) + leaf_count
                child_total += leaf_count

            total = child_total if child_total else direct_count
            collected[path] = collected.get(path, 0) + total
            return total

        for root_name, root_entry in (parameters or {}).items():
            if not isinstance(root_entry, dict):
                continue
            _walk(root_entry, root_name)

        return collected

    if feature == "speed_test":
        for doc in base_metrics + compare_metrics:
            counts = _collect_speed_test_counts(doc.get("parameters", {}))
            if _is_base_doc(doc):
                _merge_counts(base_expected, counts)
            if _is_compare_doc(doc):
                _merge_counts(compare_expected, counts)
    else:
        for doc in base_metrics + compare_metrics:
            parameters = doc.get("parameters", {})
            for param_name, param_data in parameters.items():
                metrics = param_data.get("metrics", {})
                device_reported = metrics.get("device_reported", 0)
                # Sum counts only to the correct side by document version
                if _is_base_doc(doc):
                    base_expected[param_name] = base_expected.get(param_name, 0) + device_reported
                if _is_compare_doc(doc):
                    compare_expected[param_name] = compare_expected.get(param_name, 0) + device_reported

                # Also collect child marker counts for hierarchical features
                marker_array = param_data.get("marker", [])
                for marker_item in marker_array:
                    if isinstance(marker_item, dict):
                        marker_param = marker_item.get("parameter")
                        if marker_param:
                            marker_metrics = marker_item.get("metrics", {})
                            marker_device_reported = marker_metrics.get("device_reported", 0)
                            # Use full path as key for child markers
                            child_key = f"{param_name}/{marker_param}"
                            if _is_base_doc(doc):
                                base_expected[child_key] = base_expected.get(child_key, 0) + marker_device_reported
                            if _is_compare_doc(doc):
                                compare_expected[child_key] = compare_expected.get(child_key, 0) + marker_device_reported

    # Validate against ATA results
    for result in ata_results:
        parameters = result.get("parameters", {})

        if feature == "speed_test":
            actual_counts: Dict[str, Tuple[int, int]] = {}

            def _collect_result_counts(node: Dict[str, Any], path: str) -> None:
                base_count = node.get("base_affected_count")
                compare_count = node.get("compare_affected_count")

                metrics = node.get("metrics", {}) or {}
                if base_count is None:
                    base_count = (
                        node.get("base_device_count")
                        or metrics.get("base_device_count")
                        or metrics.get("device_reported")
                        or 0
                    )
                if compare_count is None:
                    compare_count = (
                        node.get("compare_device_count")
                        or metrics.get("compare_device_count")
                        or metrics.get("latest_device_count")
                        or 0
                    )

                actual_counts[path] = (
                    int(base_count or 0),
                    int(compare_count or 0),
                )

                for levelone in node.get("levelone", []) or []:
                    if not isinstance(levelone, dict):
                        continue
                    tier_name = levelone.get("parameter")
                    if not tier_name:
                        continue
                    _collect_result_counts(levelone, f"{path}/{tier_name}")

                for levelthree in node.get("levelthree", []) or []:
                    if not isinstance(levelthree, dict):
                        continue
                    range_name = levelthree.get("parameter")
                    if not range_name:
                        continue
                    _collect_result_counts(levelthree, f"{path}/{range_name}")

                for leveltwo in node.get("leveltwo", []) or []:
                    if not isinstance(leveltwo, dict):
                        continue
                    proto_name = leveltwo.get("parameter")
                    if not proto_name:
                        continue
                    _collect_result_counts(leveltwo, f"{path}/{proto_name}")

            for root_name, root_value in parameters.items():
                if isinstance(root_value, dict):
                    _collect_result_counts(root_value, root_name)

            all_paths = (
                set(base_expected.keys())
                | set(compare_expected.keys())
                | set(actual_counts.keys())
            )

            for path in sorted(all_paths):
                expected_base = base_expected.get(path, 0)
                expected_compare = compare_expected.get(path, 0)
                actual_base, actual_compare = actual_counts.get(path, (0, 0))

                validation_result["total_parameters_checked"] += 1

                validation_result["base_validation"]["checked"] += 1
                if actual_base == expected_base:
                    validation_result["base_validation"]["matched"] += 1
                else:
                    validation_result["base_validation"]["missing"] += 1
                    validation_result["mismatches"].append(
                        {
                            "parameter": path,
                            "version_type": "base",
                            "expected": expected_base,
                            "actual": actual_base,
                            "difference": actual_base - expected_base,
                        }
                    )

                validation_result["compare_validation"]["checked"] += 1
                if actual_compare == expected_compare:
                    validation_result["compare_validation"]["matched"] += 1
                else:
                    validation_result["compare_validation"]["missing"] += 1
                    validation_result["mismatches"].append(
                        {
                            "parameter": path,
                            "version_type": "compare",
                            "expected": expected_compare,
                            "actual": actual_compare,
                            "difference": actual_compare - expected_compare,
                        }
                    )

            # Skip default validation logic for speed_test
            continue

        for param_name, param_result in parameters.items():
            validation_result["total_parameters_checked"] += 1

            metrics = {}
            if isinstance(param_result, dict):
                metrics = param_result.get("metrics", {}) or {}

            # Get base and compare counts from ATA result
            ata_base_count = param_result.get("base_affected_count") if isinstance(param_result, dict) else None
            ata_compare_count = (
                param_result.get("latest_affected_count")
                if isinstance(param_result, dict)
                else None
            )

            if ata_base_count is None:
                ata_base_count = (
                    metrics.get("base_device_count")
                    or metrics.get("base_count")
                    or param_result.get("base_device_count")
                    if isinstance(param_result, dict)
                    else None
                )

            if ata_compare_count is None:
                ata_compare_count = (
                    metrics.get("compare_device_count")
                    or metrics.get("latest_device_count")
                    or param_result.get("compare_device_count")
                    if isinstance(param_result, dict)
                    else None
                )

            # Validate base count
            if param_name in base_expected:
                validation_result["base_validation"]["checked"] += 1
                expected_base = base_expected[param_name]

                if ata_base_count == expected_base:
                    validation_result["base_validation"]["matched"] += 1
                else:
                    validation_result["base_validation"]["missing"] += 1
                    validation_result["mismatches"].append(
                        {
                            "parameter": param_name,
                            "version_type": "base",
                            "expected": expected_base,
                            "actual": ata_base_count,
                            "difference": (ata_base_count or 0) - expected_base,
                        }
                    )

            # Validate compare count
            if param_name in compare_expected:
                validation_result["compare_validation"]["checked"] += 1
                expected_compare = compare_expected[param_name]

                if ata_compare_count == expected_compare:
                    validation_result["compare_validation"]["matched"] += 1
                else:
                    validation_result["compare_validation"]["missing"] += 1
                    validation_result["mismatches"].append(
                        {
                            "parameter": param_name,
                            "version_type": "compare",
                            "expected": expected_compare,
                            "actual": ata_compare_count,
                            "difference": (ata_compare_count or 0) - expected_compare,
                        }
                    )

            # HIERARCHICAL VALIDATION: Also validate child markers in levelone arrays
            if isinstance(param_result, dict) and "levelone" in param_result:
                levelone = param_result.get("levelone", [])
                for child_marker in levelone:
                    if not isinstance(child_marker, dict):
                        continue

                    child_param = child_marker.get("parameter")
                    if not child_param:
                        continue

                    validation_result["total_parameters_checked"] += 1
                    child_key = f"{param_name}/{child_param}"

                    # Get child metrics
                    child_metrics = child_marker.get("metrics", {}) or {}
                    child_base_count = child_metrics.get("base_device_count", 0)
                    child_compare_count = child_metrics.get("compare_device_count", 0)

                    # Validate base count for child
                    if child_key in base_expected:
                        validation_result["base_validation"]["checked"] += 1
                        expected_base = base_expected[child_key]

                        if child_base_count == expected_base:
                            validation_result["base_validation"]["matched"] += 1
                        else:
                            validation_result["base_validation"]["missing"] += 1
                            validation_result["mismatches"].append(
                                {
                                    "parameter": child_key,
                                    "version_type": "base",
                                    "expected": expected_base,
                                    "actual": child_base_count,
                                    "difference": child_base_count - expected_base,
                                }
                            )

                    # Validate compare count for child
                    if child_key in compare_expected:
                        validation_result["compare_validation"]["checked"] += 1
                        expected_compare = compare_expected[child_key]

                        if child_compare_count == expected_compare:
                            validation_result["compare_validation"]["matched"] += 1
                        else:
                            validation_result["compare_validation"]["missing"] += 1
                            validation_result["mismatches"].append(
                                {
                                    "parameter": child_key,
                                    "version_type": "compare",
                                    "expected": expected_compare,
                                    "actual": child_compare_count,
                                    "difference": child_compare_count - expected_compare,
                                }
                            )

    return validation_result


def run_test(
    feature: str,
    compare_date: str,
    test_data_dir: Path,
    output_dir: Path,
    runner_config: Dict[str, Any],
):
    """
    Run ATA analysis for a feature using file-based test data.

    Args:
        feature: Feature name (e.g., 'unscheduled_reboots')
        compare_date: Comparison date (e.g., '2025-10-23')
        test_data_dir: Directory containing test data files
        output_dir: Directory to save test results

    Returns:
        Dict with test results and any errors
    """
    print(f"\n{'=' * 80}")
    print(f"Testing Feature: {feature}")
    print(f"Compare Date: {compare_date}")
    print(f"{'=' * 80}\n")

    # Ensure output directory exists
    output_dir.mkdir(parents=True, exist_ok=True)

    config_defaults = runner_config.get("defaults", {}) or {}
    feature_config = (
        runner_config.get("features", {}).get(feature, {})
        if runner_config.get("features")
        else {}
    ) or {}

    # Set required environment variables for test mode
    os.environ.setdefault("ATA_COLLECTION_NAME", "automated_threshold_analysis")
    os.environ.setdefault("ENVIRONMENT", "test")
    os.environ.setdefault("AWS_REGION", "us-east-1")
    os.environ.setdefault("LOG_LEVEL", "WARNING")
    # Disable powertools features that can cause issues in testing
    os.environ.setdefault("POWERTOOLS_LOG_DEDUPLICATION_DISABLED", "true")
    os.environ.setdefault("POWERTOOLS_LOGGER_LOG_EVENT", "false")
    os.environ.setdefault("POWERTOOLS_METRICS_NAMESPACE", "test")
    # Disable service name injection to prevent LogRecord conflicts
    os.environ.setdefault("POWERTOOLS_SERVICE_NAME", "ata-test")
    # Force simple logging in test mode
    os.environ["_LAMBDA_TELEMETRY_LOG_FD"] = "1"

    try:
        # Create file-based dependencies
        file_data_fetcher = FileBasedDataFetcher(
            test_data_dir, config=runner_config
        )
        file_connection_manager = FileBasedConnectionManager()
        file_storage_manager = FileBasedStorageManager(output_dir)
        feature_options = file_data_fetcher.get_feature_options(feature)

        # Create service registry and register file-based services
        service_registry = ServiceRegistry()
        service_registry.register_service("connection_manager", file_connection_manager)
        service_registry.register_service("data_fetcher", file_data_fetcher)
        service_registry.register_service("storage_manager", file_storage_manager)

        # Create main service with service registry
        service = ATAMainService(
            connection_manager=file_connection_manager,
            service_registry=service_registry,
        )

        # Override storage_manager to use file-based one
        service.storage_manager = file_storage_manager

        # Run analysis with individual parameters (not event dict)
        print(f"Running ATA analysis for feature={feature}, date={compare_date}\n")
        analysis_params: Dict[str, Any] = {}
        analysis_params.update(config_defaults.get("analysis_parameters", {}) or {})
        analysis_params.update(feature_config.get("analysis_parameters", {}) or {})
        for reserved_key in ("feature", "compare_date", "store_results", "export_to_s3"):
            analysis_params.pop(reserved_key, None)

        result = service.run_production_ata_analysis(
            feature=feature,
            compare_date=compare_date,
            store_results=True,
            export_to_s3=False,  # Don't export to S3 in tests
            **analysis_params,
        )

        # Check result
        status_code = result.get("statusCode")
        result_status = result.get("status")
        print(f"Result status code: {status_code}")
        print(f"Result status: {result_status}\n")

        # Handle success responses (either with data or early exit)
        if status_code == 200 or result_status == "success":
            # Parse body if it's a string, otherwise use directly
            body = result.get("body")
            if isinstance(body, str):
                body = json.loads(body)
            if not body:
                body = {
                    key: value
                    for key, value in result.items()
                    if key != "statusCode"
                }

            # Check if this is an early exit response
            is_early_exit = body.get("early_exit", False)
            early_exit_reason = body.get("early_exit_reason", "")

            # Persist full ATA response envelope for inspection
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            ata_response_file = (
                output_dir
                / f"ata_response_{feature}_{compare_date.replace('-', '')}_{timestamp}.json"
            )

            with open(ata_response_file, "w") as f:
                json.dump(body, f, indent=2, default=str)

            print(f"✓ Saved ATA response envelope to {ata_response_file}\n")

            # Save individual feature output with proper schema validation
            ata_results = body.get("results", [])
            if ata_results:
                schema = ATAResultSchema()
                validated_results = []

                for ata_result in ata_results:
                    try:
                        is_valid, errors = schema.validate_result_document(ata_result)
                        if not is_valid:
                            print(
                                f"⚠ Warning: Result validation issues: {errors[:5]}"
                            )
                        validated_results.append(ata_result)
                    except Exception as e:
                        print(f"⚠ Warning: Result validation failed: {e}")
                        validated_results.append(ata_result)

                # Save to individual feature file
                feature_output_file = (
                    output_dir
                    / f"{feature}_{compare_date.replace('-', '')}_{timestamp}.json"
                )

                with open(feature_output_file, "w") as f:
                    json.dump(validated_results, f, indent=2, default=str)

                print(
                    f"✓ Saved {len(validated_results)} ATA results to {feature_output_file}\n"
                )

            # Handle early exit cases
            if is_early_exit:
                skip_reason = body.get("skip_reason") or early_exit_reason or "Unknown early exit"
                print(f"{'=' * 80}")
                print(f"✗ TEST FAILED (Early Exit)")
                print(f"{'=' * 80}")
                print(f"Reason: {skip_reason}")
                print(f"Summary: {body.get('summary', {})}")
                print(f"Query Stats: {body.get('query_statistics', {})}")

                hint = None
                if "compare_date" in skip_reason.lower():
                    hint = "Hint: Ensure daily_metrics entries use datetime metrics_date matching the requested compare date."

                error_messages = [f"Pipeline early-exited: {skip_reason}"]
                if hint:
                    error_messages.append(hint)

                return {
                    "feature": feature,
                    "status": "FAILED",
                    "result": body,
                    "validation": None,
                    "errors": error_messages,
                }

            # Perform affected count validation for normal results
            print(f"{'=' * 80}")
            print(f"VALIDATING AFFECTED COUNTS (Mapping Test)")
            print(f"{'=' * 80}")
            validation = None
            if feature_options.get("skip_mapping_validation"):
                print("Mapping validation skipped via configuration\n")
            else:
                validation = validate_affected_counts(
                    feature,
                    compare_date,
                    test_data_dir,
                    ata_results,
                    data_fetcher=file_data_fetcher,
                )

            mismatches: List[Dict[str, Any]] = []
            if validation is None:
                validation_passed = True
                total_checked = base_matched = base_checked = 0
                compare_matched = compare_checked = 0
                print("Parameters Checked: 0")
                print("Base Version Mapping:")
                print("  ✓ Matched: 0/0")
                print("Compare Version Mapping:")
                print("  ✓ Matched: 0/0")
            else:
                total_checked = validation.get("total_parameters_checked", 0)
                base_matched = validation["base_validation"]["matched"]
                base_checked = validation["base_validation"]["checked"]
                compare_matched = validation["compare_validation"]["matched"]
                compare_checked = validation["compare_validation"]["checked"]
                mismatches = validation.get("mismatches", [])

                print(f"Parameters Checked: {total_checked}")
                print(f"Base Version Mapping:")
                print(f"  ✓ Matched: {base_matched}/{base_checked}")
                if base_matched < base_checked:
                    print(f"  ✗ Mismatched: {base_checked - base_matched}")

                print(f"Compare Version Mapping:")
                print(f"  ✓ Matched: {compare_matched}/{compare_checked}")
                if compare_matched < compare_checked:
                    print(f"  ✗ Mismatched: {compare_checked - compare_matched}")

                if mismatches:
                    print(f"\n⚠ MAPPING MISMATCHES FOUND ({len(mismatches)}):")
                    for mismatch in mismatches[:10]:
                        param = mismatch["parameter"]
                        vtype = mismatch["version_type"]
                        expected = mismatch["expected"]
                        actual = mismatch["actual"]
                        diff = mismatch["difference"]
                        print(
                            f"  - {param} ({vtype}): expected={expected}, actual={actual}, diff={diff}"
                        )

                    if len(mismatches) > 10:
                        print(f"  ... and {len(mismatches) - 10} more mismatches")

                validation_passed = len(mismatches) == 0
            test_status = "PASSED" if validation_passed else "FAILED"

            print(f"\n{'=' * 80}")
            print(f"✓ TEST {test_status}: {feature}")
            print(f"{'=' * 80}")
            print(f"Summary: {body.get('summary', {})}")
            print(f"Query Stats: {body.get('query_statistics', {})}")

            return {
                "feature": feature,
                "status": test_status,
                "result": body,
                "validation": validation,
                "errors": []
                if validation_passed
                else [f"Mapping validation failed: {len(mismatches)} mismatches"],
            }
        elif result_status == "success":
            # Handle success status without status code (direct success response)
            print(f"\n{'=' * 80}")
            print(f"✓ TEST COMPLETED: {feature}")
            print(f"{'=' * 80}")
            print(f"Status: {result_status}")
            print(f"Results: {result.get('results', [])}")

            # Save result to output
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            feature_output_file = (
                output_dir
                / f"{feature}_{compare_date.replace('-', '')}_{timestamp}.json"
            )

            with open(feature_output_file, "w") as f:
                json.dump(result, f, indent=2, default=str)

            print(f"\n✓ Saved result to {feature_output_file}")

            return {
                "feature": feature,
                "status": "COMPLETED",
                "result": result,
                "validation": None,
                "errors": [],
            }
        else:
            error_body = result.get("body", "Unknown error")
            print(f"\n{'=' * 80}")
            print(f"✗ TEST FAILED: {feature}")
            print(f"{'=' * 80}")
            print(f"Status Code: {status_code}")
            print(f"Error Body: {error_body}")

            # Try to parse error details if it's JSON
            try:
                import json as json_module

                if isinstance(error_body, str):
                    error_details = json_module.loads(error_body)
                    print(
                        f"Error Details: {json_module.dumps(error_details, indent=2)}"
                    )
            except:
                pass

            # Save error result to output
            error_output_file = (
                output_dir
                / f"ERROR_{feature}_{compare_date.replace('-', '')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            )
            with open(error_output_file, "w") as f:
                json.dump(
                    {
                        "feature": feature,
                        "compare_date": compare_date,
                        "status_code": status_code,
                        "error": error_body,
                        "full_result": result,
                    },
                    f,
                    indent=2,
                    default=str,
                )

            print(f"\n✓ Saved error details to {error_output_file}")

            return {
                "feature": feature,
                "status": "FAILED",
                "result": result,
                "errors": [error_body],
            }

    except FileNotFoundError as e:
        print(f"\n{'=' * 80}")
        print(f"✗ TEST SKIPPED: {feature}")
        print(f"{'=' * 80}")
        print(f"Reason: Missing test data - {e}")

        return {
            "feature": feature,
            "status": "SKIPPED",
            "result": None,
            "errors": [f"Missing test data: {e}"],
        }

    except Exception as e:
        import traceback

        error_trace = traceback.format_exc()

        print(f"\n{'=' * 80}")
        print(f"✗ TEST ERROR: {feature}")
        print(f"{'=' * 80}")
        print(f"Exception: {type(e).__name__}: {e}")
        print(f"\nFull Traceback:")
        print(f"{'-' * 80}")
        print(error_trace)
        print(f"{'-' * 80}")

        # Save exception details to output
        error_output_file = (
            output_dir
            / f"EXCEPTION_{feature}_{compare_date.replace('-', '')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        with open(error_output_file, "w") as f:
            json.dump(
                {
                    "feature": feature,
                    "compare_date": compare_date,
                    "exception_type": type(e).__name__,
                    "exception_message": str(e),
                    "traceback": error_trace,
                },
                f,
                indent=2,
                default=str,
            )

        print(f"\n✓ Saved exception details to {error_output_file}")

        return {
            "feature": feature,
            "status": "ERROR",
            "result": None,
            "errors": [f"{type(e).__name__}: {e}", error_trace],
        }


def discover_test_features(
    test_data_dir: Path, config: Optional[Dict[str, Any]] = None
) -> List[str]:
    """Find all features with test data."""
    features: set[str] = set()
    for item in test_data_dir.iterdir():
        if item.is_dir() and item.name != "common":
            # Check if it has daily_metrics directory
            if (item / "daily_metrics").exists():
                features.add(item.name)

    if config:
        config_features = config.get("features", {}) or {}
        features.update(config_features.keys())

    return sorted(features)


def main():
    """Main test runner entry point."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Run ATA tests using file-based test data"
    )
    parser.add_argument(
        "--feature",
        help="Feature to test (or 'all' for all features)",
        required=True,
    )
    parser.add_argument(
        "--date",
        help="Compare date (YYYY-MM-DD)",
        required=True,
    )
    parser.add_argument(
        "--test-data-dir",
        type=Path,
        default=project_root / "tests" / "test_data",
        help="Test data directory",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=project_root / "tests" / "output",
        help="Output directory for test results",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to test runner configuration file",
    )

    args = parser.parse_args()
    runner_config = load_runner_config(args.config)

    # Discover features
    if args.feature.lower() == "all":
        features = discover_test_features(args.test_data_dir, runner_config)
        if not features:
            print(f"No test features found in {args.test_data_dir}")
            sys.exit(1)
        print(f"Found {len(features)} features to test: {', '.join(features)}\n")
    else:
        features = [args.feature]

    # Run tests
    results = []
    for feature in features:
        result = run_test(
            feature,
            args.date,
            args.test_data_dir,
            args.output_dir,
            runner_config,
        )
        results.append(result)

    # Print summary
    print(f"\n\n{'=' * 80}")
    print("TEST SUMMARY")
    print(f"{'=' * 80}\n")

    passed = [r for r in results if r["status"] == "PASSED"]
    failed = [r for r in results if r["status"] == "FAILED"]
    errors = [r for r in results if r["status"] == "ERROR"]
    skipped = [r for r in results if r["status"] == "SKIPPED"]
    early_exit = [r for r in results if r["status"] == "EARLY_EXIT"]
    completed = [r for r in results if r["status"] == "COMPLETED"]

    print(f"Total: {len(results)}")
    print(f"✓ Passed: {len(passed)}")
    print(f"✓ Completed: {len(completed)}")
    print(f"⊘ Early Exit: {len(early_exit)}")
    print(f"✗ Failed: {len(failed)}")
    print(f"⚠ Errors: {len(errors)}")
    print(f"⊘ Skipped: {len(skipped)}")

    # Show validation statistics
    print(f"\n{'=' * 80}")
    print("MAPPING VALIDATION SUMMARY")
    print(f"{'=' * 80}")

    for r in results:
        if (
            r["status"] in ["PASSED", "FAILED"]
            and "validation" in r
            and r["validation"]
        ):
            val = r["validation"]
            feature = r["feature"]
            total = val.get("total_parameters_checked", 0)
            mismatches = len(val.get("mismatches", []))
            base_matched = val["base_validation"]["matched"]
            base_checked = val["base_validation"]["checked"]
            compare_matched = val["compare_validation"]["matched"]
            compare_checked = val["compare_validation"]["checked"]

            status_icon = "✓" if mismatches == 0 else "✗"
            print(f"\n{status_icon} {feature}:")
            print(f"    Parameters: {total}")
            print(f"    Base Mapping: {base_matched}/{base_checked} matched")
            print(f"    Compare Mapping: {compare_matched}/{compare_checked} matched")
            if mismatches > 0:
                print(f"    ⚠ Mismatches: {mismatches}")

    # Show early exit details
    if early_exit:
        print(f"\n⊘ Early Exit (No Data):")
        for r in early_exit:
            reason = r.get("early_exit_reason", "Unknown")
            print(f"  - {r['feature']}: {reason}")

    if failed:
        print(f"\n{'=' * 80}")
        print(f"Failed tests:")
        for r in failed:
            print(f"  - {r['feature']}: {r['errors'][0] if r['errors'] else 'Unknown'}")

    if errors:
        print(f"\nError tests:")
        for r in errors:
            print(f"  - {r['feature']}: {r['errors'][0] if r['errors'] else 'Unknown'}")

    # Save detailed results
    summary_file = (
        args.output_dir
        / f"test_summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)

    with open(summary_file, "w") as f:
        json.dump(results, f, indent=2, default=str)

    print(f"\nDetailed results saved to: {summary_file}")

    # Exit with appropriate code
    # Early exits and completed are not failures
    if errors or failed:
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
